from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory
from django.urls import reverse
from pytest_django.asserts import assertRedirects, assertTemplateUsed

from webcaf.webcaf.forms.review import (
    CommentsForm,
    CompanyDetailsForm,
    PeerReviewCommentsForm,
    PeerReviewCommentsFormMax300Words,
    PeerReviewRecommendationForm,
    RecommendationForm,
)
from webcaf.webcaf.models import Assessment, Configuration, Organisation, Review, System, UserProfile
from webcaf.webcaf.views.assessor.review_assessment import (
    AddCompanyDetailsView,
    AddObjectiveAreasOfImprovementView,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_2050")]

SAMPLE_ASSESSMENT_DATA: dict[str, Any] = {
    "A1.a": {
        "confirmation": {
            "outcome_status": "Achieved",
            "confirm_outcome_confirm_comment": "Summary comment",
        },
        "indicators": {},
    }
}


@pytest.fixture
def review_org(default_config: Configuration, make_org: Callable[..., Organisation]) -> Organisation:
    return make_org(name="Review Assessment Org")


@pytest.fixture
def review_client(
    review_org: Organisation,
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> tuple[Client, UserProfile]:
    return login_as("cyber_advisor", review_org)


@pytest.fixture
def independent_review(
    review_org: Organisation,
    review_client: tuple[Client, UserProfile],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
) -> Review:
    _, profile = review_client
    system = make_system(organisation=review_org, name="Independent System")
    assessment = make_assessment(
        system=system,
        review_type="independent",
        assessments_data=SAMPLE_ASSESSMENT_DATA,
    )
    return make_review(assessment=assessment, last_updated_by=profile.user)


@pytest.fixture
def peer_review(
    review_org: Organisation,
    review_client: tuple[Client, UserProfile],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
) -> Review:
    _, profile = review_client
    system = make_system(organisation=review_org, name="Peer Review System")
    assessment = make_assessment(
        system=system,
        review_type="peer_review",
        assessments_data=SAMPLE_ASSESSMENT_DATA,
    )
    return make_review(assessment=assessment, last_updated_by=profile.user)


def _recommendation_url(review: Review) -> str:
    return reverse(
        "review-outcome-recommendation",
        kwargs={"pk": review.pk, "objective_code": "A", "outcome_code": "A1.a"},
    )


# ObjectiveSummaryView


def test_objective_summary_get_populates_context(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "A"})
    resp = client.get(url)

    assert resp.status_code == 200
    assert resp.context["objective_code"] == "A"
    assert resp.context["objective"]["code"] == "A"
    assert len(resp.context["breadcrumbs"]) == 3
    assert "Objective A -" in resp.context["breadcrumbs"][-1]["text"]


def test_objective_summary_post_yes_redirects_to_next_objective(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "A"})
    resp = client.post(url, data={"action": "yes", "next_objective": "B"})

    assertRedirects(
        resp,
        reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "B"}),
        fetch_redirect_response=False,
    )


def test_objective_summary_post_other_action_redirects_to_edit_review(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "A"})
    resp = client.post(url, data={"action": "no"})

    assertRedirects(
        resp,
        reverse("edit-review", kwargs={"pk": independent_review.pk}),
        fetch_redirect_response=False,
    )


# OutcomeView


def test_outcome_view_post_saves_review_and_repopulates_initial_on_get(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = reverse(
        "review-outcome",
        kwargs={"pk": independent_review.pk, "objective_code": "A", "outcome_code": "A1.a"},
    )
    get_resp = client.get(url)
    assert get_resp.status_code == 200
    form = get_resp.context["form"]

    post_data: dict[str, str] = {}
    for field_name, field in form.fields.items():
        if field_name == "review_decision":
            post_data[field_name] = "achieved"
        elif field_name == "review_comment":
            post_data[field_name] = "Thorough evidence provided."
        elif field.required:
            post_data[field_name] = "yes"
        else:
            post_data[field_name] = ""

    post_resp = client.post(url, data=post_data)
    assertRedirects(
        post_resp,
        reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "A"}),
        fetch_redirect_response=False,
    )

    independent_review.refresh_from_db()
    saved = independent_review.get_outcome_review("A", "A1.a")
    assert saved["review_decision"] == "achieved"
    assert saved["review_comment"] == "Thorough evidence provided."

    reloaded_resp = client.get(url)
    assert reloaded_resp.status_code == 200
    reloaded_form = reloaded_resp.context["form"]
    assert reloaded_form.fields["review_decision"].initial == "achieved"
    assert reloaded_form.fields["review_comment"].initial == "Thorough evidence provided."


# AddOutcomeRecommendationView / AddRecommendationView


def test_outcome_recommendation_get_independent_empty_and_populated(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = _recommendation_url(independent_review)
    resp = client.get(url)

    assert resp.status_code == 200
    assert resp.context["recommendation_type"] == "outcome"
    assert resp.context["form"].form is RecommendationForm
    assert resp.context["form"].extra == 1
    assert "Add risks and recommendations for A1.a" in resp.context["breadcrumbs"][-1]["text"]

    independent_review.set_outcome_recommendations("A", "A1.a", [{"title": "Risk 1", "text": "Fix it"}])
    independent_review.save()

    resp_populated = client.get(url)
    assert resp_populated.status_code == 200
    assert resp_populated.context["form"].extra == 0
    assert resp_populated.context["form"].initial == [{"title": "Risk 1", "text": "Fix it"}]


def test_outcome_recommendation_preview_validation_errors_independent(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = _recommendation_url(independent_review)

    resp_empty = client.post(
        url,
        data={
            "preview_status": "preview",
            "form-TOTAL_FORMS": "1",
            "form-INITIAL_FORMS": "0",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-title": "",
            "form-0-text": "",
        },
    )
    assert resp_empty.status_code == 200
    form0 = resp_empty.context["form"].forms[0]
    assert "text" in form0.errors
    assert "title" in form0.errors

    resp_partial = client.post(
        url,
        data={
            "preview_status": "preview",
            "form-TOTAL_FORMS": "2",
            "form-INITIAL_FORMS": "0",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-title": "Has title only",
            "form-0-text": "",
            "form-1-title": "",
            "form-1-text": "Has text only",
        },
    )
    assert resp_partial.status_code == 200
    forms = resp_partial.context["form"].forms
    assert "text" in forms[0].errors
    assert "title" not in forms[0].errors
    assert "text" not in forms[1].errors
    assert "title" in forms[1].errors


def test_outcome_recommendation_preview_change_and_confirm_flow(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, profile = review_client
    url = _recommendation_url(independent_review)
    formset_data = {
        "form-TOTAL_FORMS": "2",
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "0",
        "form-MAX_NUM_FORMS": "1000",
        "form-0-title": "Risk title",
        "form-0-text": "Detailed rationale",
        "form-1-title": "To delete",
        "form-1-text": "Should be ignored",
        "form-1-DELETE": "on",
    }

    resp_preview = client.post(url, data={"preview_status": "preview", **formset_data})
    assert resp_preview.status_code == 200
    assertTemplateUsed(resp_preview, "review/assessment/recommendation-confirmation.html")
    assert resp_preview.context["preview_form"].initial["preview_status"] == "confirm"
    assert resp_preview.context["breadcrumbs"][-1]["text"].startswith("Check your")

    resp_change = client.post(url, data={"preview_status": "change", **formset_data})
    assert resp_change.status_code == 200
    assertTemplateUsed(resp_change, "review/assessment/recommendation.html")
    assert resp_change.context["preview_form"].initial["preview_status"] == "preview"

    resp_confirm = client.post(url, data={"preview_status": "confirm", **formset_data})
    assertRedirects(
        resp_confirm,
        reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "A"}),
        fetch_redirect_response=False,
    )
    independent_review.refresh_from_db()
    assert independent_review.get_outcome_recommendations("A", "A1.a") == [
        {"title": "Risk title", "text": "Detailed rationale"}
    ]
    assert independent_review.last_updated_by == profile.user


def test_outcome_recommendation_peer_review_does_not_require_title(
    review_client: tuple[Client, UserProfile],
    peer_review: Review,
) -> None:
    client, _ = review_client
    url = _recommendation_url(peer_review)

    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert resp_get.context["form"].form is PeerReviewRecommendationForm
    assert "Add recommendations for A1.a" in resp_get.context["breadcrumbs"][-1]["text"]

    resp_empty = client.post(
        url,
        data={
            "preview_status": "preview",
            "form-TOTAL_FORMS": "1",
            "form-INITIAL_FORMS": "0",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-title": "",
            "form-0-text": "",
        },
    )
    assert resp_empty.status_code == 200
    form0 = resp_empty.context["form"].forms[0]
    assert "text" in form0.errors
    assert "title" not in form0.errors

    resp_preview = client.post(
        url,
        data={
            "preview_status": "preview",
            "form-TOTAL_FORMS": "1",
            "form-INITIAL_FORMS": "0",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-title": "",
            "form-0-text": "Peer review recommendation text",
        },
    )
    assert resp_preview.status_code == 200
    assertTemplateUsed(resp_preview, "review/assessment/recommendation-confirmation.html")


# Objective comments views


def test_objective_areas_of_improvement_get_invalid_and_valid_post(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
    peer_review: Review,
) -> None:
    client, _ = review_client
    url = reverse(
        "review-objective-areas-of-improvement",
        kwargs={"pk": independent_review.pk, "objective_code": "A"},
    )
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert isinstance(resp_get.context["form"], CommentsForm)
    assert resp_get.context["breadcrumbs"][-1]["text"] == "Areas for improvement"

    resp_invalid = client.post(url, data={"text": ""})
    assert resp_invalid.status_code == 200
    assert "Add comments to areas for improvement" in resp_invalid.context["form"].errors["text"]

    resp_post = client.post(url, data={"text": "Improve governance documentation."})
    assertRedirects(
        resp_post,
        reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "A"}),
        fetch_redirect_response=False,
    )
    independent_review.refresh_from_db()
    assert (
        independent_review.get_objective_comments("A", "objective-areas-of-improvement")
        == "Improve governance documentation."
    )

    peer_url = reverse(
        "review-objective-areas-of-improvement",
        kwargs={"pk": peer_review.pk, "objective_code": "A"},
    )
    peer_resp = client.get(peer_url)
    assert peer_resp.status_code == 200
    assert isinstance(peer_resp.context["form"], PeerReviewCommentsForm)


def test_objective_areas_of_good_practice_get_and_post(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = reverse(
        "review-objective-areas-of-good-practice",
        kwargs={"pk": independent_review.pk, "objective_code": "A"},
    )
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert resp_get.context["breadcrumbs"][-1]["text"] == "Areas of good practice"

    resp_post = client.post(url, data={"text": "Strong board engagement."})
    assertRedirects(
        resp_post,
        reverse("objective-summary", kwargs={"pk": independent_review.pk, "objective_code": "A"}),
        fetch_redirect_response=False,
    )
    independent_review.refresh_from_db()
    assert (
        independent_review.get_objective_comments("A", "objective-areas-of-good-practice") == "Strong board engagement."
    )


def test_objective_comments_set_comments_rejects_unauthenticated_user(
    rf: RequestFactory,
    independent_review: Review,
) -> None:
    view = AddObjectiveAreasOfImprovementView()
    request = rf.post("/")
    request.user = AnonymousUser()
    view.request = request
    view.kwargs = {"pk": independent_review.pk, "objective_code": "A"}

    with pytest.raises(PermissionDenied):
        view.set_comments("Should fail", independent_review)


# Review-level comments views


@pytest.mark.parametrize(
    ("url_name", "category", "expected_breadcrumb", "comment_text"),
    [
        (
            "quality-of-evidence",
            "quality_of_evidence",
            "Describe the quality of the self-assessment",
            "Evidence was comprehensive.",
        ),
        (
            "review-method",
            "review_method",
            "Describe your review method",
            "Interviews and document review.",
        ),
    ],
)
def test_quality_and_method_views_independent_and_peer_review(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
    peer_review: Review,
    url_name: str,
    category: str,
    expected_breadcrumb: str,
    comment_text: str,
) -> None:
    client, _ = review_client
    url = reverse(url_name, kwargs={"pk": independent_review.pk})
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert isinstance(resp_get.context["form"], CommentsForm)
    assert resp_get.context["breadcrumbs"][-1]["text"] == expected_breadcrumb

    resp_post = client.post(url, data={"text": comment_text})
    assertRedirects(
        resp_post,
        reverse("edit-review", kwargs={"pk": independent_review.pk}),
        fetch_redirect_response=False,
    )
    independent_review.refresh_from_db()
    assert independent_review.get_additional_detail(category) == comment_text

    peer_url = reverse(url_name, kwargs={"pk": peer_review.pk})
    peer_resp = client.get(peer_url)
    assert peer_resp.status_code == 200
    assert isinstance(peer_resp.context["form"], PeerReviewCommentsFormMax300Words)


def test_iar_period_get_and_post(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
) -> None:
    client, _ = review_client
    url = reverse("iar-period", kwargs={"pk": independent_review.pk})
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert resp_get.context["breadcrumbs"][-1]["text"] == "IAR period"

    resp_post = client.post(
        url,
        data={
            "start_date_0": "01",
            "start_date_1": "01",
            "start_date_2": "2050",
            "end_date_0": "10",
            "end_date_1": "01",
            "end_date_2": "2050",
        },
    )
    assertRedirects(
        resp_post,
        reverse("edit-review", kwargs={"pk": independent_review.pk}),
        fetch_redirect_response=False,
    )
    independent_review.refresh_from_db()
    assert independent_review.get_additional_detail("iar_period") == {
        "start_date": "01/01/2050",
        "end_date": "10/01/2050",
    }


def test_company_details_independent_and_peer_review(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
    peer_review: Review,
) -> None:
    assert AddCompanyDetailsView().get_form_class() is CompanyDetailsForm

    client, _ = review_client
    url = reverse("company-details", kwargs={"pk": independent_review.pk})
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert resp_get.context["breadcrumbs"][-1]["text"] == "Company details"
    assert resp_get.context["form"].fields["lead_assessor_email"].required

    resp_post = client.post(
        url,
        data={
            "company_name": "Acme Assurance Ltd",
            "lead_assessor_name": "Jane Smith",
            "lead_assessor_email": "jane@acme.example.com",
        },
    )
    assertRedirects(
        resp_post,
        reverse("edit-review", kwargs={"pk": independent_review.pk}),
        fetch_redirect_response=False,
    )
    independent_review.refresh_from_db()
    assert independent_review.get_additional_detail("company_details") == {
        "company_name": "Acme Assurance Ltd",
        "lead_assessor_name": "Jane Smith",
        "lead_assessor_email": "jane@acme.example.com",
    }

    peer_url = reverse("company-details", kwargs={"pk": peer_review.pk})
    peer_get = client.get(peer_url)
    assert peer_get.status_code == 200
    assert peer_get.context["breadcrumbs"][-1]["text"] == "Organisation details"
    peer_form = peer_get.context["form"]
    assert peer_form.fields["company_name"].label == "Organisation name"
    assert peer_form.fields["lead_assessor_name"].label == "Lead reviewer name"
    assert peer_form.fields["lead_assessor_email"].label == "Lead reviewer email"
    assert not peer_form.fields["lead_assessor_email"].required

    peer_post = client.post(
        peer_url,
        data={
            "company_name": "Partner Department",
            "lead_assessor_name": "John Doe",
            "lead_assessor_email": "",
        },
    )
    assertRedirects(
        peer_post,
        reverse("edit-review", kwargs={"pk": peer_review.pk}),
        fetch_redirect_response=False,
    )


@pytest.mark.parametrize(
    ("url_name", "category", "expected_breadcrumb", "comment_text"),
    [
        (
            "areas-of-good-practice",
            "areas_of_good_practice",
            "Areas of good practice",
            "Great incident response.",
        ),
        (
            "areas-of-improvement",
            "areas_for_improvement",
            "Areas for improvement",
            "Tighten access reviews.",
        ),
    ],
)
def test_areas_of_good_practice_and_improvement_get_and_post(
    review_client: tuple[Client, UserProfile],
    independent_review: Review,
    url_name: str,
    category: str,
    expected_breadcrumb: str,
    comment_text: str,
) -> None:
    client, _ = review_client
    url = reverse(url_name, kwargs={"pk": independent_review.pk})
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert resp_get.context["breadcrumbs"][-1]["text"] == expected_breadcrumb

    resp_post = client.post(url, data={"text": comment_text})
    assertRedirects(
        resp_post,
        reverse("edit-review", kwargs={"pk": independent_review.pk}),
        fetch_redirect_response=False,
    )
    independent_review.refresh_from_db()
    assert independent_review.get_additional_detail(category) == comment_text
