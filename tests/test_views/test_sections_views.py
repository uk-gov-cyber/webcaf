import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory
from django.urls import reverse
from pytest_django.asserts import assertRedirects

from webcaf.webcaf.models import (
    Assessment,
    Configuration,
    Organisation,
    Review,
    Settings,
    System,
    UserProfile,
)
from webcaf.webcaf.views.sections import ViewSubmittedAssessment, first_submitted_changes

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_2050")]


def _set_draft_assessment(client: Client, assessment_id: int) -> None:
    session = client.session
    session["draft_assessment"] = {"assessment_id": assessment_id}
    session.save()


# SectionConfirmationView


def test_section_confirmation_get_and_post_edge_cases(
    default_config: Configuration,
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Sections Org")
    system = make_system(organisation=org, name="Sections Sys")
    client, profile = login_as("organisation_lead", org)
    url = reverse("objective-confirmation")

    # GET without draft_assessment in session
    resp_no_asm = client.get(url)
    assert resp_no_asm.status_code == 200
    assert "objectives" not in resp_no_asm.context

    # POST without draft_assessment in session redirects to my-account
    resp_post_no_asm = client.post(url)
    assertRedirects(resp_post_no_asm, reverse("my-account"), fetch_redirect_response=False)

    # Create draft assessment and put in session
    asm = make_assessment(system=system, status="draft", review_type="self_assessment")
    _set_draft_assessment(client, asm.id)

    # GET with draft assessment populates objectives
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert len(resp_get.context["objectives"]) > 0

    # POST when assessment is incomplete redirects to my-account
    resp_incomplete = client.post(url)
    assertRedirects(resp_incomplete, reverse("my-account"), fetch_redirect_response=False)
    asm.refresh_from_db()
    assert asm.status == "draft"

    # POST when assessment is complete (self_assessment -> no Review created)
    with (
        patch.object(Assessment, "is_complete", return_value=True),
        patch("webcaf.webcaf.views.sections.send_notify_email"),
    ):
        resp_submit = client.post(url)
    assertRedirects(resp_submit, reverse("show-submission-confirmation"), fetch_redirect_response=False)
    asm.refresh_from_db()
    assert asm.status == "submitted"
    assert not Review.objects.filter(assessment=asm).exists()

    # POST again when already submitted -> still redirects to confirmation without error
    with (
        patch.object(Assessment, "is_complete", return_value=True),
        patch("webcaf.webcaf.views.sections.SessionUtil.get_current_assessment", return_value=asm),
    ):
        resp_resubmit = client.post(url)
    assertRedirects(resp_resubmit, reverse("show-submission-confirmation"), fetch_redirect_response=False)


def test_section_confirmation_send_email_handles_notify_exception(
    settings: Any,
    default_config: Configuration,
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    settings.NOTIFY_CONFIRMATION_TEMPLATE_ID = "tmpl-conf"
    settings.NOTIFY_ASSESSMENT_READY_TEMPLATE_ID = ""

    org = make_org(name="Notify Error Org")
    system = make_system(organisation=org, name="Notify Error Sys")
    client, _ = login_as("organisation_lead", org)
    asm = make_assessment(system=system, status="draft", review_type="self_assessment")
    _set_draft_assessment(client, asm.id)

    with (
        patch.object(Assessment, "is_complete", return_value=True),
        patch("webcaf.webcaf.views.sections.send_notify_email", side_effect=RuntimeError("notify down")),
    ):
        resp = client.post(reverse("objective-confirmation"))
    assertRedirects(resp, reverse("show-submission-confirmation"), fetch_redirect_response=False)


# ShowSubmissionConfirmationView


def test_show_submission_confirmation_view_with_and_without_assessment(
    default_config: Configuration,
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Sub Conf Org")
    system = make_system(organisation=org, name="Sub Conf Sys")
    client, _ = login_as("organisation_lead", org)
    url = reverse("show-submission-confirmation")

    # Without submitted assessment in session -> renders empty context cleanly
    resp_empty = client.get(url)
    assert resp_empty.status_code == 200
    assert "assessment_ref" not in resp_empty.context

    # With submitted assessment in session -> populates reference and cutoff info
    asm = make_assessment(system=system, status="submitted")
    _set_draft_assessment(client, asm.id)
    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.context["assessment_ref"] == asm.reference
    assert resp.context["current_assessment_period"] == "49/50"
    assert resp.context["cutoff_date"] == "31 March 2050"


# ViewSubmittedAssessmentsView, ViewSubmittedAssessment, PDF & Excel


def test_view_submitted_assessments_and_first_submitted_changes(
    default_config: Configuration,
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Submitted List Org")
    sys1 = make_system(organisation=org, name="Sys With History")
    sys2 = make_system(organisation=org, name="Sys Without Transition")
    sys3 = make_system(organisation=org, name="Sys Previous Period")
    client, profile = login_as("organisation_lead", org)

    # Transition draft -> submitted so history records the submission timestamp
    asm_with_history = make_assessment(system=sys1, status="draft", last_updated_by=profile.user)
    asm_with_history.status = "submitted"
    asm_with_history.last_updated_by = profile.user
    asm_with_history.save()

    # Created directly as submitted (no draft -> submitted transition)
    asm_direct = make_assessment(system=sys2, status="submitted", last_updated_by=profile.user)

    # Previous period assessment (filtered out by default)
    asm_prev = make_assessment(system=sys3, status="submitted", assessment_period="48/49")

    changes = first_submitted_changes([asm_with_history.id, asm_direct.id])
    assert asm_with_history.id in changes
    assert changes[asm_with_history.id].user == profile.user.email
    assert asm_direct.id not in changes

    url = reverse("view-submitted-assessments")
    resp = client.get(url)
    assert resp.status_code == 200
    rows = resp.context["submitted_assessments"]
    returned_ids = {row[0].id for row in rows}
    assert returned_ids == {asm_with_history.id, asm_direct.id}
    row_by_id = {row[0].id: row for row in rows}
    assert len(row_by_id[asm_with_history.id]) == 2
    assert len(row_by_id[asm_direct.id]) == 1

    # When filter_previous_assessments is disabled, previous period assessment appears too
    site_settings = Settings.get_instance()
    site_settings.filter_previous_assessments = False
    site_settings.save()

    resp_all = client.get(url)
    assert resp_all.status_code == 200
    all_ids = {row[0].id for row in resp_all.context["submitted_assessments"]}
    assert asm_prev.id in all_ids


def test_view_submitted_assessment_pdf_and_excel_downloads(
    default_config: Configuration,
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Download Org")
    system = make_system(organisation=org, name="Download Sys")
    other_system = make_system(organisation=org, name="Historical Sys")
    client, profile = login_as("organisation_lead", org)
    completed_data = json.loads(
        (Path(__file__).parent.parent / "fixtures" / "completed_assessment_base.json").read_text()
    )

    asm = make_assessment(system=system, status="draft", last_updated_by=profile.user, assessments_data=completed_data)
    asm.status = "submitted"
    asm.last_updated_by = profile.user
    asm.save()

    # Current-period breadcrumb points to view-submitted-assessments
    resp_detail = client.get(reverse("view-submitted-assessment", kwargs={"assessment_uid": asm.uid}))
    assert resp_detail.status_code == 200
    assert resp_detail.context["assessment"] == asm
    assert resp_detail.context["first_submitted"] is not None
    assert resp_detail.context["breadcrumbs"][0]["url"] == reverse("view-submitted-assessments")

    # Previous-period breadcrumb points to historical-assessments when filter_previous_assessments=True
    asm_old = make_assessment(
        system=other_system, status="submitted", assessment_period="48/49", assessments_data=completed_data
    )
    resp_old = client.get(reverse("view-submitted-assessment", kwargs={"assessment_uid": asm_old.uid}))
    assert resp_old.status_code == 200
    assert resp_old.context["breadcrumbs"][0]["url"] == reverse("historical-assessments")

    # PDF download view
    with patch("weasyprint.HTML") as mock_html:
        mock_html.return_value.write_pdf.return_value = b"%PDF-1.4 mock"
        resp_pdf = client.get(reverse("download-submitted-assessment", kwargs={"assessment_uid": asm.uid}))
    assert resp_pdf.status_code == 200
    assert resp_pdf["Content-Type"] == "application/pdf"
    assert f"UK-OFFICIAL-SENSITIVE-{asm.reference}.pdf" in resp_pdf["Content-Disposition"]
    assert resp_pdf.content == b"%PDF-1.4 mock"

    # Excel download view
    resp_xls = client.get(reverse("download-assessment", kwargs={"assessment_uid": asm.uid}))
    assert resp_xls.status_code == 200
    assert resp_xls["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert f"UK-OFFICIAL-SENSITIVE-Assessment_{asm.reference}.xlsx" in resp_xls["Content-Disposition"]


def test_view_submitted_assessment_raises_permission_denied_without_profile(rf: RequestFactory) -> None:
    view = ViewSubmittedAssessment()
    view.request = rf.get("/")
    with (
        patch("webcaf.webcaf.views.sections.SessionUtil.get_current_user_profile", return_value=None),
        pytest.raises(PermissionDenied),
    ):
        view.get_context_data(assessment_uid="00000000-0000-0000-0000-000000000000")
