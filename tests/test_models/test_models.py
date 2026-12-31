from collections.abc import Callable
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django_otp.plugins.otp_email.models import EmailDevice

from webcaf.webcaf.models import (
    Assessment,
    Configuration,
    GovNotifyEmailDevice,
    Organisation,
    RecommendationAction,
    Review,
    Settings,
    System,
    Tip,
    TipStatus,
    UserAssociation,
    UserProfile,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_2050")]


def _make_action(
    *,
    recommendation_id: str = "rec-1",
    action_type: Any = "action_planned",
    action_details: Any = None,
    actioned_time: str | None = "2050-01-15T10:00:00",
    actioned_by: int | None = 1,
    recommendation_category: Any = "priority",
    recommendation_reviewed: Any = "yes",
) -> RecommendationAction:
    return RecommendationAction(
        action_type=action_type,
        action_details={"action_owner": "Alice"} if action_details is None else action_details,
        actioned_time=actioned_time,
        actioned_by=actioned_by,
        recommendation_category=recommendation_category,
        recommendation_id=recommendation_id,
        recommendation_reviewed=recommendation_reviewed,
    )


def _rec_group(*rec_ids: str) -> list[Any]:
    return [SimpleNamespace(recommendations=[SimpleNamespace(id=rid) for rid in rec_ids])]


# Assessment


def test_assessment_missing_objective_and_outcome_helpers(
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
) -> None:
    org = make_org(name="Model Test Org")
    system = make_system(organisation=org, name="Model Test System")
    assessment = make_assessment(system=system, status="draft")

    assert assessment.get_caf_outcome_by_id("Z", "Z1.a") is None
    assert assessment.get_caf_objective_by_id("Z") is None
    assert str(assessment) == f"reference={assessment.reference}, status=draft org=Model Test Org"

    unsaved = Assessment(system=system, status="draft")
    assert str(unsaved) == "reference=-, status=draft org=Model Test Org"

    # Objective returned by router is None or missing "principles"
    with (
        patch.object(assessment, "get_sections_by_objective_id", return_value=[("Z1.a", {})]),
        patch.object(assessment, "get_router") as mock_router,
    ):
        mock_router.return_value.get_section.return_value = None
        assert not assessment.is_objective_complete("Z")

        mock_router.return_value.get_section.return_value = {"code": "Z"}
        assert not assessment.is_objective_complete("Z")


# UserProfile, Configuration, Settings, UserAssociation


def test_user_profile_role_helpers_and_str(
    make_org: Callable[..., Organisation],
    make_user: Callable[..., User],
) -> None:
    assert UserProfile.get_role_id("GovAssure lead") == "organisation_lead"
    assert UserProfile.get_role_id("Nonexistent role") is None
    assert UserProfile.get_role_label("organisation_lead") == "GovAssure lead"
    assert UserProfile.get_role_label("nonexistent_key") is None

    org = make_org(name="Profile Org")
    user = make_user(username="profile_user", email="profile_user@test.gov.uk")
    profile = UserProfile.objects.create(user=user, organisation=org, role="organisation_lead")
    assert str(profile) == "profile_user@test.gov.uk - Profile Org - (GovAssure lead)"


def test_configuration_settings_and_user_association_str(
    default_config: Configuration,
    make_user: Callable[..., User],
) -> None:
    assert str(default_config) == "2050 Assessment Period"
    assert str(Settings.get_instance()) == "Default site wide settings"

    backend = make_user(username="assoc_backend", is_staff=True)
    frontend = make_user(username="assoc_frontend")
    assoc = UserAssociation.objects.create(backend_user=backend, frontend_user=frontend)
    assert str(assoc) == f"{backend} → {frontend}"


def test_gov_notify_email_device_send_mail_local_external_and_error(
    settings: Any,
    make_user: Callable[..., User],
) -> None:
    user = make_user(username="otp_user", email="otp@test.gov.uk", first_name="Jane", last_name="Doe")
    device = GovNotifyEmailDevice.objects.create(user=user, name="default", email="otp@test.gov.uk")

    # Non-external SSO_MODE delegates to parent EmailDevice.send_mail
    settings.SSO_MODE = "dex"
    with patch.object(EmailDevice, "send_mail", return_value="sent-local") as mock_parent:
        assert device.send_mail("123456") == "sent-local"
    mock_parent.assert_called_once_with("123456")

    # External SSO_MODE sends via GOV.UK Notify
    settings.SSO_MODE = "external"
    settings.NOTIFY_OTP_TEMPLATE_ID = "otp-tmpl-123"
    with patch("webcaf.webcaf.models.send_notify_email") as mock_notify:
        device.send_mail("654321")
    mock_notify.assert_called_once_with(
        ["otp@test.gov.uk"],
        {"token": "654321", "first_name": "Jane", "last_name": "Doe"},
        "otp-tmpl-123",
    )

    # Notify errors are caught and logged without raising
    with patch("webcaf.webcaf.models.send_notify_email", side_effect=RuntimeError("notify down")):
        device.send_mail("999999")


# Review


def test_review_str_initial_data_completion_reopen_and_can_edit(
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
    make_user: Callable[..., User],
) -> None:
    org = make_org(name="Review Model Org")
    system = make_system(
        organisation=org,
        name="Review Model Sys",
        description="Core service",
        last_assessed="assessed_in_2425",
    )
    assessment = make_assessment(system=system)
    review = make_review(assessment=assessment, status="to_do")

    assert str(review) == f"review_id={review.id} assessment={assessment}"

    general, meta = review.get_initial_data()
    assert general["reference"] == assessment.reference
    assert general["organisation"] == "Review Model Org"
    assert general["system_name"] == "Review Model Sys"
    assert general["system_description"] == "Core service"
    assert meta == {"review_type": "independent", "framework": "caf32", "profile": "baseline"}

    user = make_user(username="rev_completer", first_name="Alex", last_name="Reviewer")
    profile = UserProfile.objects.create(user=user, organisation=org, role="assessor")

    # mark_review_complete fails when not in_progress
    with pytest.raises(ValidationError, match="Invalid state for report creation"):
        review.mark_review_complete(profile)

    # finalise_review fails when not completed
    with pytest.raises(ValidationError, match="Invalid state for report finalising"):
        review.finalise_review(profile)

    # reopen fails when not completed
    with pytest.raises(ValidationError, match="Invalid state for report reopening"):
        review.reopen()

    # completion_info returns None before review_completion key exists
    assert review.completion_info is None

    # finalised_date returns None when not finalised
    assert review.finalised_date() is None

    # completion_info branches: missing review_completed_at, str timestamp, datetime timestamp
    review.review_data["review_completion"] = {"review_completed": "yes"}
    assert review.completion_info == {"review_completed": "yes"}

    review.review_data["review_completion"]["review_completed_at"] = "2050-01-15T10:00:00.123456"
    info = review.completion_info
    assert info is not None
    assert isinstance(info["review_completed_at"], datetime)
    # Second call sees already-parsed datetime (not str)
    assert review.completion_info["review_completed_at"] == info["review_completed_at"]  # type: ignore[index]

    # Reset review_data to JSON-serialisable before saving
    review.review_data = {}
    review.status = "in_progress"
    review.can_edit = True  # type: ignore[attr-defined]
    review.save()

    review.can_edit = False  # type: ignore[attr-defined]
    with pytest.raises(ValidationError, match="do not have permission to edit"):
        review.save()
    review.can_edit = True  # type: ignore[attr-defined]

    # Complete, reopen, complete again, then finalise and verify finalised_date branches
    review.mark_review_complete(profile)
    review.save()
    review.reopen()
    assert review.status == "in_progress"
    review.save()

    review.mark_review_complete(profile)
    review.save()
    review.finalise_review(profile)
    review.save()

    assert isinstance(review.finalised_date(), datetime)

    # Finalised dict present without timestamp returns None
    review.review_data["review_finalised"].pop("review_finalised_at")
    assert review.finalised_date() is None

    # Cannot reopen a finalised review
    with pytest.raises(ValidationError, match="Invalid state for report reopening"):
        review.reopen()


# RecommendationAction


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"action_type": "invalid"}, "action_type must be"),
        ({"action_details": "not-a-dict"}, "action_details must be a dictionary"),
        ({"recommendation_category": "invalid"}, "recommendation_category must be"),
        ({"actioned_by": None}, "actioned_by must be provided"),
        ({"action_type": "action_planned", "actioned_time": None}, "actioned_time must be provided"),
    ],
)
def test_recommendation_action_validation_errors(overrides: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _make_action(**overrides)


def test_recommendation_action_repr_and_is_reviewed() -> None:
    planned = _make_action(recommendation_reviewed="yes")
    assert "action_planned" in repr(planned)
    assert "rec-1" in repr(planned)
    assert planned.is_reviewed is True

    not_planned = _make_action(
        action_type="action_not_planned",
        actioned_time=None,
        recommendation_category="other",
        recommendation_reviewed="no",
    )
    assert not_planned.is_reviewed is False


# --- Tip lifecycle, permissions, recommendations, and notifications -----------


def test_tip_save_can_edit_and_str(make_tip: Callable[..., Tip]) -> None:
    tip = make_tip()
    assert str(tip) == f"Tip ref {tip.reference} for system {tip.review.assessment.system.name}"

    tip.can_edit = True  # type: ignore[attr-defined]
    tip.save()

    tip.can_edit = False  # type: ignore[attr-defined]
    with pytest.raises(ValidationError, match="do not have permission to edit"):
        tip.save()


def test_tip_recommendation_completion_and_actions(make_tip: Callable[..., Tip]) -> None:
    tip = make_tip(status=TipStatus.TO_DO)
    assert not tip.is_reviewed("rec-1")

    # Priority & other completion: missing action -> False
    with patch("webcaf.webcaf.utils.review.get_review_recommendations", return_value=_rec_group("rec-1")):
        assert not tip.is_priority_recommendations_completed
        assert not tip.is_other_recommendations_completed

    # Unreviewed action -> False
    unreviewed = _make_action(recommendation_id="rec-1", recommendation_reviewed="no")
    tip.set_recommendation_action(unreviewed)
    assert not tip.is_reviewed("rec-1")
    with patch("webcaf.webcaf.utils.review.get_review_recommendations", return_value=_rec_group("rec-1")):
        assert not tip.is_priority_recommendations_completed
        assert not tip.is_other_recommendations_completed

    # Reviewed action -> True
    reviewed = _make_action(recommendation_id="rec-1", recommendation_reviewed="yes")
    tip.set_recommendation_action(reviewed)
    assert tip.is_reviewed("rec-1")
    with patch("webcaf.webcaf.utils.review.get_review_recommendations", return_value=_rec_group("rec-1")):
        assert tip.is_priority_recommendations_completed
        assert tip.is_other_recommendations_completed

    # reset_recommendation_action works in editable state
    tip.reset_recommendation_action("rec-1")
    assert tip.get_action("rec-1") is None
    assert tip.status == TipStatus.IN_PROGRESS

    # confirm_answers fails when _original_status is not IN_PROGRESS
    with pytest.raises(ValidationError, match="Only in-progress tips"):
        tip.confirm_answers({"confirmed_by": 1})

    # Reload as IN_PROGRESS, confirm answers, then modify action from ANSWERS_CONFIRMED (resets confirmation)
    tip.save()
    tip = Tip.objects.get(pk=tip.pk)
    tip.confirm_answers({"confirmed_by": 1})
    assert tip.status == TipStatus.ANSWERS_CONFIRMED
    assert tip.is_answers_confirmed
    tip.save()

    tip = Tip.objects.get(pk=tip.pk)
    tip.set_recommendation_action(reviewed)
    assert tip.status == TipStatus.IN_PROGRESS
    assert "recommendation_confirmation" not in tip.tip_data

    # Non-editable status rejects set_recommendation_action and reset_recommendation_action
    tip.status = TipStatus.REVIEW
    tip.save()
    tip = Tip.objects.get(pk=tip.pk)
    with pytest.raises(ValueError, match="Cannot action a recommendation"):
        tip.set_recommendation_action(reviewed)
    with pytest.raises(ValueError, match="Cannot reset recommendation action"):
        tip.reset_recommendation_action("rec-1")


def test_tip_submit_report_and_metadata_properties(
    settings: Any,
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
    make_tip: Callable[..., Tip],
    make_user: Callable[..., User],
) -> None:
    org = make_org(name="Tip Submit Org")
    system = make_system(organisation=org, name="Tip Submit Sys")
    assessment = make_assessment(system=system)
    review = make_review(assessment=assessment)
    tip = make_tip(review=review, status=TipStatus.IN_PROGRESS)
    lead = make_user(username="tip_lead", email="tip_lead@test.gov.uk")
    lead_profile = UserProfile.objects.create(user=lead, organisation=org, role="organisation_lead")

    assert tip.get_finalised_data() == {}
    assert tip.submitted_date_time is None
    assert tip.submitted_by is None
    assert not tip.is_rejected

    # Validation errors on submit_report
    with pytest.raises(ValueError, match="Current profile cannot be None"):
        tip.submit_report(None)  # type: ignore[arg-type]

    with (
        patch("webcaf.webcaf.utils.review.get_review_recommendations", return_value=[]),
        pytest.raises(ValueError, match="Report is not ready to be submitted"),
    ):
        tip.submit_report(lead_profile)

    # Confirm answers and submit with extra data
    tip.confirm_answers({"confirmed_by": lead.id})
    settings.NOTIFY_TIP_SUBMITTED_TEMPLATE_ID = ""
    with patch("webcaf.webcaf.utils.review.get_review_recommendations", return_value=[]):
        tip.submit_report(lead_profile, extra={"note": "ready"})

    assert tip.status == TipStatus.REVIEW
    assert tip.get_finalised_data()["note"] == "ready"
    assert tip.submitted_date_time is not None
    assert tip.submitted_date_time.tzinfo == timezone.utc
    assert tip.submitted_by == "tip_lead@test.gov.uk"

    # Submit without extra also works
    tip.status = TipStatus.IN_PROGRESS
    tip.save()
    tip = Tip.objects.get(pk=tip.pk)
    tip.confirm_answers({"confirmed_by": lead.id})
    with patch("webcaf.webcaf.utils.review.get_review_recommendations", return_value=[]):
        tip.submit_report(lead_profile)
    assert tip.status == TipStatus.REVIEW

    # submitted_by returns None if confirmed_by user does not exist
    tip.tip_data["recommendation_finalise"]["confirmed_by"] = 999999
    assert tip.submitted_by is None


def test_tip_send_email_all_modes_and_error_paths(
    settings: Any,
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
    make_tip: Callable[..., Tip],
    make_user: Callable[..., User],
) -> None:
    org = make_org(name="Email Tip Org")
    system = make_system(organisation=org, name="Email Tip Sys")
    assessment = make_assessment(system=system)
    review = make_review(assessment=assessment)
    tip = make_tip(review=review, status=TipStatus.REVIEW)

    settings.NOTIFY_TIP_APPROVED_TEMPLATE_ID = "tmpl-approved"
    settings.NOTIFY_TIP_REJECTED_TEMPLATE_ID = "tmpl-rejected"
    settings.NOTIFY_TIP_SUBMITTED_TEMPLATE_ID = "tmpl-submitted"

    with pytest.raises(ValueError, match="Invalid mode"):
        tip.send_email("invalid")  # type: ignore[arg-type]

    # No recipients -> send_notify_email is not called
    with patch("webcaf.webcaf.models.send_notify_email") as mock_send:
        tip.send_email("approved")
    mock_send.assert_not_called()

    # Add a recipient and test approved, rejected, submit modes
    lead = make_user(username="email_lead", email="email_lead@test.gov.uk")
    UserProfile.objects.create(user=lead, organisation=org, role="organisation_lead")

    with patch("webcaf.webcaf.models.send_notify_email") as mock_send:
        tip.send_email("approved")
        tip.send_email("rejected")
        tip.send_email("submit")
    assert mock_send.call_count == 3

    # Notify failure is caught and logged
    with patch("webcaf.webcaf.models.send_notify_email", side_effect=RuntimeError("notify failed")):
        tip.send_email("approved")

    # Missing template ID logs error and skips sending
    settings.NOTIFY_TIP_APPROVED_TEMPLATE_ID = ""
    with patch("webcaf.webcaf.models.send_notify_email") as mock_send:
        tip.send_email("approved")
    mock_send.assert_not_called()


def test_tip_approve_reject_and_reopen(
    settings: Any,
    make_tip: Callable[..., Tip],
    make_user: Callable[..., User],
    staff_user: User,
) -> None:
    non_staff = make_user(username="plain_user", is_staff=False)
    settings.NOTIFY_TIP_APPROVED_TEMPLATE_ID = ""
    settings.NOTIFY_TIP_REJECTED_TEMPLATE_ID = ""

    # Approve: permission check, status check, and success
    tip = make_tip(status=TipStatus.IN_PROGRESS)
    with pytest.raises(PermissionDenied):
        tip.approve(non_staff)
    with pytest.raises(ValueError, match="must be in review status"):
        tip.approve(staff_user)

    tip.status = TipStatus.REVIEW
    tip.save()
    tip = Tip.objects.get(pk=tip.pk)
    with patch.object(tip, "send_email") as mock_email:
        tip.approve(staff_user)
    assert tip.status == TipStatus.APPROVED
    mock_email.assert_called_once_with("approved")
    tip.save()

    # Reopen: permission check, status check, and success
    with pytest.raises(PermissionDenied):
        tip.reopen(non_staff)

    tip = Tip.objects.get(pk=tip.pk)
    tip.tip_data["recommendation_confirmation"] = {"confirmed_by": 1}
    tip.tip_data["recommendation_finalise"] = {"confirmed_by": 1}
    tip.reopen(staff_user)
    assert tip.status == TipStatus.IN_PROGRESS
    assert "recommendation_confirmation" not in tip.tip_data
    assert "recommendation_finalise" not in tip.tip_data
    tip.save()

    tip = Tip.objects.get(pk=tip.pk)
    with pytest.raises(ValueError, match="must be in completed status"):
        tip.reopen(staff_user)

    # Reject: permission check, status check, and success
    with pytest.raises(PermissionDenied):
        tip.reject(non_staff)
    with pytest.raises(ValueError, match="must be in review status"):
        tip.reject(staff_user)

    tip.status = TipStatus.REVIEW
    tip.tip_data["recommendation_confirmation"] = {"confirmed_by": 1}
    tip.save()
    tip = Tip.objects.get(pk=tip.pk)
    with patch.object(tip, "send_email") as mock_email:
        tip.reject(staff_user)
    assert tip.status == TipStatus.REJECTED
    assert tip.is_rejected
    assert "recommendation_confirmation" not in tip.tip_data
    mock_email.assert_called_once_with("rejected")
