from datetime import date
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory
from django.urls import reverse
from freezegun import freeze_time
from parameterized import parameterized

from tests.test_views.base_view_test import BaseViewTest
from webcaf.webcaf.models import (
    Assessment,
    Configuration,
    Organisation,
    Review,
    Settings,
    System,
    UserProfile,
)
from webcaf.webcaf.views.assessor.review import SystemAndScopeView


# Fixing the time in future so the configuration does not conflict with any existing data in the database.
@freeze_time("2050-01-15 10:00:00")
class TestReviewIndexVisibility(BaseViewTest):
    """
    View tests for ReviewIndexView and related access rules defined in
    webcaf.webcaf.views.assessor.review.BaseReviewMixin.get_reviews_for_user.

    Expectations:
    - cyber_advisor and organisation_lead can see/modify all submitted reviews for the
      current organisation and current assessment period.
    - assessor and reviewer can only see reviews that are assigned to the Assessor
      they belong to (i.e. the Assessor has them in members M2M).
    """

    def setUp(self):
        self.client = Client()
        self.org = Organisation.objects.get(name=self.organisation_name)
        self.system = System.objects.get(name=self.system_name, organisation=self.org)
        self.peer_review_system = System.objects.get(
            name=self.org_map[self.organisation_name]["systems"]["Large system"], organisation=self.org
        )
        Configuration.objects.create(
            name="2050 Assessment Period",
            config_data={
                "current_assessment_period": "49/50",
                "assessment_period_end": "31 March 2050 11:59pm",
                "default_framework": "caf32",
            },
        )
        self.config = Configuration.objects.get_default_config()
        self.period = self.config.get_current_assessment_period()

        # Reviews in current org and current period
        self.assessment_ok = Assessment.objects.create(
            system=self.system, status="submitted", assessment_period=self.period, review_type="independent"
        )
        self.review_ok = Review.objects.create(
            assessment=self.assessment_ok,
        )

        self.peer_assessment_ok = Assessment.objects.create(
            system=self.peer_review_system, status="submitted", assessment_period=self.period, review_type="peer_review"
        )
        self.peer_review_ok = Review.objects.create(
            assessment=self.peer_assessment_ok,
        )

        # Same org but different period (should be hidden)
        self.assessment_other_period = Assessment.objects.create(
            system=self.system,
            status="submitted",
            assessment_period="48/49",  # obviously not current
        )
        self.review_other_period = Review.objects.create(
            assessment=self.assessment_other_period,
        )

        # Different org (should be hidden)
        self.foreign_org, _ = Organisation.objects.get_or_create(name="Foreign Org For ReviewIndex")
        self.foreign_system, _ = System.objects.get_or_create(name="Foreign Sys", organisation=self.foreign_org)
        self.assessment_foreign = Assessment.objects.create(
            system=self.foreign_system,
            status="submitted",
            assessment_period=self.period,
        )
        self.review_foreign = Review.objects.create(
            assessment=self.assessment_foreign,
        )

    @parameterized.expand(
        [
            ("filter_previous_assessments_enabled",),
            ("filter_previous_assessments_disabled",),
        ],
        name_func=lambda func, num, param: func.__name__ + "_" + param.args[0],
    )
    def test_admin_roles_see_only_current_org_and_period(self, filter_setting):
        if filter_setting == "filter_previous_assessments_disabled":
            instance = Settings.get_instance()
            instance.filter_previous_assessments = False
            instance.save()

        for role in ("cyber_advisor", "organisation_lead"):
            client, _ = self._login_with_role(role, self.org)
            resp = client.get(reverse("review-list"))
            self.assertEqual(resp.status_code, 200)
            reviews = list(resp.context["reviews"])  # provided by ReviewIndexView
            # Current org and period reviews are always visible
            self.assertIn(self.review_ok, reviews)
            if filter_setting == "filter_previous_assessments_disabled":
                self.assertIn(self.review_other_period, reviews)
            else:
                self.assertNotIn(self.review_other_period, reviews)
            self.assertNotIn(self.review_foreign, reviews)

    def test_assessor_and_reviewer_only_see_reviews_for_their_organisation(self):
        # Create assessor and reviewer profiles
        from django.contrib.auth.models import User

        assessor_user, _ = User.objects.get_or_create(
            username=self.email_from_username_and_org("assessor", self.organisation_name)
        )
        assessor_profile, _ = UserProfile.objects.get_or_create(
            user=assessor_user, organisation=self.org, role="assessor"
        )
        reviewer_user, _ = User.objects.get_or_create(
            username=self.email_from_username_and_org("reviewer", self.organisation_name)
        )
        reviewer_profile, _ = UserProfile.objects.get_or_create(
            user=reviewer_user, organisation=self.org, role="reviewer"
        )

        # Create another review under assessor_b (should not be visible to above users)
        assessment_hidden = Assessment.objects.create(
            system=self.org_map["Large organisation"]["systems"]["Big system"],
            status="submitted",
            assessment_period=self.period,
            review_type="independent",
        )
        hidden_review = Review.objects.create(
            assessment=assessment_hidden,
        )

        # Check for assessor role
        client_a, _ = self._login_with_role("assessor", self.org)
        resp = client_a.get(reverse("review-list"))
        self.assertEqual(resp.status_code, 200)
        reviews = list(resp.context["reviews"])  # filtered by membership
        self.assertIn(self.review_ok, reviews)
        self.assertNotIn(hidden_review, reviews)

        # Check for reviewer role
        client_r, _ = self._login_with_role("reviewer", self.org)
        resp = client_r.get(reverse("review-list"))
        self.assertEqual(resp.status_code, 200)
        reviews = list(resp.context["reviews"])  # filtered by membership
        self.assertIn(self.peer_review_ok, reviews)
        self.assertNotIn(hidden_review, reviews)

    def test_review_list_hides_reviews_before_stage_4_start_date(self):
        self.config.config_data["stage_4_start_date"] = "01 February 2050"
        self.config.save()

        client, _ = self._login_with_role("assessor", self.org)
        resp = client.get(reverse("review-list"))

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context["is_stage_4_open"])
        self.assertEqual(resp.context["stage_4_start_date"], date(2050, 2, 1))
        self.assertContains(resp, "Stage 4 begins in February 2050")
        self.assertContains(resp, "Stage 4 of GovAssure will be available in WebCAF on 1 February 2050.")
        self.assertContains(resp, f'href="{reverse("index")}"')
        self.assertContains(resp, "Return to WebCAF")
        self.assertContains(resp, f'href="{reverse("logout")}"')
        self.assertContains(resp, "Sign out")
        self.assertNotContains(resp, self.review_ok.assessment.reference)

    def test_review_list_shows_reviews_on_stage_4_start_date(self):
        self.config.config_data["stage_4_start_date"] = "15 January 2050"
        self.config.save()

        client, _ = self._login_with_role("assessor", self.org)
        resp = client.get(reverse("review-list"))

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["is_stage_4_open"])
        self.assertEqual(resp.context["stage_4_start_date"], date(2050, 1, 15))
        self.assertContains(resp, self.review_ok.assessment.reference)
        self.assertNotContains(resp, "Stage 4 begins in")

    def test_review_list_shows_reviews_when_stage_4_start_date_not_configured(self):
        client, _ = self._login_with_role("assessor", self.org)
        resp = client.get(reverse("review-list"))

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["is_stage_4_open"])
        self.assertIsNone(resp.context["stage_4_start_date"])
        self.assertContains(resp, self.review_ok.assessment.reference)
        self.assertNotContains(resp, "Stage 4 begins in")


# Fixing the time in future so the configuration does not conflict with any existing data in the database.
@freeze_time("2050-01-15 10:00:00")
class TestReviewModifyLoggingAndAccess(BaseViewTest):
    """
    Cover modification flows in EditReviewSystemView and scope confirmation in SystemAndScopeView.
    - Admin roles should be able to modify allowed fields on the system via review endpoints.
    - All modifications are logged correctly in assessor_actions and completion is reset.
    - Non-member assessor/reviewer users must not be able to access reviews outside their membership.
    """

    def setUp(self):
        self.org = Organisation.objects.get(name=self.organisation_name)
        self.system = self.test_system

        Configuration.objects.create(
            name="2050 Assessment Period",
            config_data={
                "current_assessment_period": "49/50",
                "assessment_period_end": "31 March 2050 11:59pm",
                "default_framework": "caf32",
            },
        )
        self.config = Configuration.objects.get_default_config()
        self.period = self.config.get_current_assessment_period()

        self.assessment = Assessment.objects.create(
            system=self.system,
            status="submitted",
            assessment_period=self.period,
        )
        self.review = Review.objects.create(
            assessment=self.assessment,
        )

        # Prime completion so we can assert it resets on change
        assessor_response = self.review.get_assessor_response()
        assessor_response.setdefault("system_and_scope", {})["completed"] = "yes"
        self.review.save()

        # Login as cyber advisor (allowed to modify)
        self.client = Client()
        user = self.org_map[self.organisation_name]["users"]["cyber_advisor"]
        self.client.force_login(user)
        self.profile = UserProfile.objects.get(user=user, role="cyber_advisor")
        session = self.client.session
        session["current_profile_id"] = self.profile.id
        session.save()

    def _post_change(self, label: str, value):
        url = reverse("edit-review-system", kwargs={"pk": self.review.id, "field_to_change": label})
        resp = self.client.post(url, data={self._map_to_field(label): value}, follow=False)
        self.assertIn(resp.status_code, (302, 303))

    def _map_to_field(self, key: str) -> str:
        mapping = {
            "System description": "system_type",
            "Previous GovAssure self-assessments": "last_assessed",
            "System ownership": "system_owner",
            "Hosting and connectivity": "hosting_type",
            "Corporate services": "corporate_services",
        }
        return mapping[key]

    def test_modify_allowed_fields_logs_and_resets_completion(self):
        # Change each allowed field once to generate records
        self._post_change("System description", "is_critical_for_day_to_day_operations")
        self._post_change("Previous GovAssure self-assessments", "assessed_in_2425")
        self._post_change("System ownership", ["owned_by_organisation_being_assessed"])  # MultiSelect
        self._post_change("Hosting and connectivity", ["hosted_on_premises"])  # MultiSelect
        self._post_change("Corporate services", ["hr", "other"])  # MultiSelect

        # Reload review and verify logging
        self.review.refresh_from_db()
        assessor_response = self.review.get_assessor_response()
        records = assessor_response.get("assessor_actions", {}).get("records", [])
        # We expect at least 5 change records appended
        self.assertGreaterEqual(len(records), 5)
        last_record = records[-1]
        self.assertEqual(last_record.get("type"), "modify")
        self.assertEqual(last_record.get("details", {}).get("what"), "system")
        self.assertEqual(last_record.get("details", {}).get("id"), self.system.id)
        self.assertIn("Updated the field", last_record.get("details", {}).get("description", ""))

        # last_updated_by is set
        self.assertIsNotNone(self.review.last_updated_by)

        # completion reset
        self.assertFalse(self.review.is_system_and_scope_completed)

    def test_non_member_assessor_cannot_access_foreign_review(self):
        # Create a different assessor and attach review there
        other_assessment = Assessment.objects.create(
            # Chose a different system for this assessment
            system=self.org_map["Large organisation"]["systems"]["Big system"],
            status="submitted",
            assessment_period=self.period,
        )
        other_review = Review.objects.create(
            assessment=other_assessment,
        )

        # Create assessor-profile user and set as member of self.assessor (not other_assessor)
        from django.contrib.auth.models import User

        auser, _ = User.objects.get_or_create(
            username=self.email_from_username_and_org("assessor_view", self.organisation_name)
        )
        aprofile, _ = UserProfile.objects.get_or_create(user=auser, organisation=self.org, role="assessor")

        client = Client()
        client.force_login(auser)
        session = client.session
        session["current_profile_id"] = aprofile.id
        session.save()

        # Attempt to access details for other_review should 404 (queryset filter excludes it)
        resp = client.get(reverse("edit-review", kwargs={"pk": other_review.id}))
        self.assertEqual(resp.status_code, 404)

    def test_system_and_scope_confirm_marks_completed_and_moves_status(self):
        # Ensure initial status is to_do
        self.assertEqual(self.review.status, "to_do")

        # Post confirm action
        resp = self.client.post(
            reverse("system-and-scope", kwargs={"pk": self.review.id}), data={"action": "confirm"}, follow=False
        )
        self.assertIn(resp.status_code, (302, 303))

        # Reload and verify
        self.review.refresh_from_db()
        self.assertTrue(self.review.is_system_and_scope_completed)
        self.assertEqual(self.review.status, "in_progress")

        # Confirming again when already in_progress keeps status in_progress
        resp_again = self.client.post(
            reverse("system-and-scope", kwargs={"pk": self.review.id}), data={"action": "confirm"}, follow=False
        )
        self.assertIn(resp_again.status_code, (302, 303))

    def test_review_detail_system_and_scope_and_edit_system_get_views(self):
        # ReviewDetailView GET
        resp_detail = self.client.get(reverse("edit-review", kwargs={"pk": self.review.id}))
        self.assertEqual(resp_detail.status_code, 200)
        self.assertEqual(resp_detail.context["current_assessment_period"], self.period)
        self.assertTrue(len(resp_detail.context["objectives"]) > 0)

        # SystemAndScopeView GET
        resp_scope = self.client.get(reverse("system-and-scope", kwargs={"pk": self.review.id}))
        self.assertEqual(resp_scope.status_code, 200)
        self.assertIn("System details", resp_scope.context["summary"])
        self.assertIn("Review details", resp_scope.context["summary"])

        # SystemAndScopeView denies access when profile org does not match assessment org
        other_org = Organisation.objects.get(name="Large organisation")
        other_profile = UserProfile.objects.filter(organisation=other_org).first()
        view = SystemAndScopeView()
        view.object = self.review
        view.request = RequestFactory().get("/")
        with (
            patch(
                "webcaf.webcaf.views.assessor.review.SessionUtil.get_current_user_profile", return_value=other_profile
            ),
            self.assertRaises(PermissionDenied),
        ):
            view.get_context_data(object=self.review)

        # EditReviewSystemView GET
        resp_edit_get = self.client.get(
            reverse("edit-review-system", kwargs={"pk": self.review.id, "field_to_change": "Corporate services"})
        )
        self.assertEqual(resp_edit_get.status_code, 200)
        self.assertEqual(resp_edit_get.context["field_name"], "corporate_services")

        # EditReviewSystemView POST with "other" and empty corporate_services_other triggers validation error
        resp_other_err = self.client.post(
            reverse("edit-review-system", kwargs={"pk": self.review.id, "field_to_change": "Corporate services"}),
            data={"corporate_services": ["other"], "corporate_services_other": ""},
        )
        self.assertEqual(resp_other_err.status_code, 200)
        self.assertIn("corporate_services_other", resp_other_err.context["form"].errors)

        # EditReviewSystemView POST with unchanged value does not append a duplicate action record
        self.system.system_type = "is_critical_for_day_to_day_operations"
        self.system.save()
        before_count = len(self.review.get_assessor_response().get("assessor_actions", {}).get("records", []))
        self._post_change("System description", "is_critical_for_day_to_day_operations")
        self.review.refresh_from_db()
        after_count = len(self.review.get_assessor_response().get("assessor_actions", {}).get("records", []))
        self.assertEqual(before_count, after_count)

    def test_reopen_review_view_get_invalid_and_valid_post(self):
        reopen_url = reverse("reopen-review", kwargs={"pk": self.review.id})

        # GET renders reopen confirmation template with breadcrumbs
        resp_get = self.client.get(reopen_url)
        self.assertEqual(resp_get.status_code, 200)
        self.assertEqual(resp_get.context["breadcrumbs"][-1]["text"], "Open current review")

        # POST on incomplete review returns form error
        resp_invalid = self.client.post(reopen_url)
        self.assertEqual(resp_invalid.status_code, 200)
        self.assertIn(
            "You cannot edit a review that has not been completed.",
            resp_invalid.context["form"].non_field_errors(),
        )

        # Mark review complete (not finalised) -> POST reopens to in_progress
        self.review.status = "in_progress"
        self.review.mark_review_complete(self.profile)
        self.review.save()

        resp_reopen = self.client.post(reopen_url)
        self.assertRedirects(
            resp_reopen,
            reverse("edit-review", kwargs={"pk": self.review.id}),
            fetch_redirect_response=False,
        )
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, "in_progress")
