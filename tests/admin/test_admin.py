import csv
import json
from collections.abc import Callable
from io import BytesIO, StringIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django import forms
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import InMemoryUploadedFile, SimpleUploadedFile
from django.http import HttpRequest, HttpResponse

from webcaf.webcaf.admin import (
    AdminSystemForm,
    AssessmentAdmin,
    AssessmentAdminForm,
    CustomConfigForm,
    OrganisationAdmin,
    PrettyJSONWidget,
    ReviewAdmin,
    SettingsAdmin,
    SortedOrganisationFilter,
    SystemAdmin,
    TipAdmin,
    UserAssociationAdmin,
    UserProfileAdmin,
    _build_preview_rows,
    _question_lookup,
    get_organisations,
)
from webcaf.webcaf.models import (
    Assessment,
    Configuration,
    Organisation,
    Review,
    Settings,
    System,
    Tip,
    UserAssociation,
    UserProfile,
)
from webcaf.webcaf.utils.excel_importer import ExcelImportError

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_2050")]


# --- Helper functions, widgets, mixins, filters, and forms --------------------


def test_get_organisations_warns_when_cyber_advisor_has_no_association(
    make_user: Callable[..., User],
    admin_request: Callable[..., HttpRequest],
) -> None:
    cyber_user = make_user(username="cyber_unassoc", is_staff=True, groups=["cyber advisor"])
    request = admin_request(cyber_user)

    orgs = get_organisations(request)

    assert orgs.count() == 0
    msgs = [m.message for m in get_messages(request)]
    assert any("do not have a User association" in m for m in msgs)


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("", ""),
        (None, ""),
        ('{"a": 1}', '{\n    "a": 1\n}'),
        ({"a": 1}, '{\n    "a": 1\n}'),
        ("{not valid json", "{not valid json"),
    ],
)
def test_pretty_json_widget_format_value(raw_value: object, expected: str) -> None:
    assert PrettyJSONWidget().format_value(raw_value) == expected


def test_json_data_admin_form_init_and_clean(make_assessment: Callable[..., Assessment]) -> None:
    empty_instance = Assessment(assessments_data=None)
    form = AssessmentAdminForm(instance=empty_instance)
    assert form.fields["assessments_data"].widget.attrs.get("readonly")
    assert form.initial.get("assessments_data") is None

    assessment = make_assessment()
    form_valid = AssessmentAdminForm(instance=assessment)
    with patch.object(forms.ModelForm, "clean", return_value={"assessments_data": '{"A1.a": {"ok": true}}'}):
        cleaned = form_valid.clean()
    assert cleaned["assessments_data"] == {"A1.a": {"ok": True}}

    form_invalid = AssessmentAdminForm(instance=assessment)
    with patch.object(forms.ModelForm, "clean", return_value={"assessments_data": "{invalid"}):
        with pytest.raises(ValidationError):
            form_invalid.clean()

    with patch.object(forms.ModelForm, "clean", return_value={"assessments_data": {"already": "dict"}}):
        assert form_invalid.clean()["assessments_data"] == {"already": "dict"}

    with patch.object(forms.ModelForm, "clean", return_value={}):
        assert form_invalid.clean() == {}


def test_json_data_enable_edit_mixin_readonly_by_role(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_assessment: Callable[..., Assessment],
    make_user: Callable[..., User],
    superuser: User,
    staff_user: User,
) -> None:
    assessment = make_assessment()
    asm_admin = AssessmentAdmin(Assessment, admin_site)
    admin_group_user = make_user(username="admin_grp_cov", is_staff=True, groups=["admin"])

    for user, expected_readonly in [
        (superuser, False),
        (admin_group_user, False),
        (staff_user, True),
    ]:
        req = admin_request(user, resolver_kwargs={"object_id": str(assessment.pk)})
        form_cls = asm_admin.get_form(req, assessment)
        form = form_cls(instance=assessment)
        assert bool(form.fields["assessments_data"].widget.attrs.get("readonly")) is expected_readonly


def test_optional_fields_admin_mixin_makes_present_fields_optional(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
) -> None:
    class CustomOrgAdmin(OrganisationAdmin):
        readonly_fields = []
        optional_fields = ["reference", "nonexistent_field"]

    org_admin = CustomOrgAdmin(Organisation, admin_site)
    form_cls = org_admin.get_form(admin_request())
    assert not form_cls.base_fields["reference"].required


def test_sorted_organisation_filter_lookups_and_querysets(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
) -> None:
    org_b = make_org(name="Beta Org")
    org_a = make_org(name="Alpha Org")
    system_a = make_system(organisation=org_a, name="System A")
    system_b = make_system(organisation=org_b, name="System B")
    assessment_a = make_assessment(system=system_a)
    assessment_b = make_assessment(system=system_b)
    review_a = make_review(assessment=assessment_a)
    make_review(assessment=assessment_b)

    request = admin_request()
    sys_admin = SystemAdmin(System, admin_site)

    flt_none = SortedOrganisationFilter(request, {}, System, sys_admin)
    assert flt_none.lookups(request, sys_admin) == [(org_a.id, "Alpha Org"), (org_b.id, "Beta Org")]
    assert flt_none.queryset(request, System.objects.all()).count() == 2

    def _org_params() -> dict[str, Any]:
        return {"organisation": [str(org_a.id)]}

    flt_sys = SortedOrganisationFilter(request, _org_params(), System, sys_admin)
    assert list(flt_sys.queryset(request, System.objects.all())) == [system_a]

    asm_admin = AssessmentAdmin(Assessment, admin_site)
    flt_asm = SortedOrganisationFilter(request, _org_params(), Assessment, asm_admin)
    assert list(flt_asm.queryset(request, Assessment.objects.all())) == [assessment_a]

    rev_admin = ReviewAdmin(Review, admin_site)
    flt_rev = SortedOrganisationFilter(request, _org_params(), Review, rev_admin)
    assert list(flt_rev.queryset(request, Review.objects.all())) == [review_a]

    settings_admin = SettingsAdmin(Settings, admin_site)
    Settings.get_instance()
    flt_set = SortedOrganisationFilter(request, _org_params(), Settings, settings_admin)
    assert flt_set.queryset(request, Settings.objects.all()).count() == Settings.objects.count()


def test_settings_admin_initial_data(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
) -> None:
    settings_obj = Settings.get_instance()
    settings_obj.admin_verification_enabled = False
    settings_obj.save()

    settings_admin = SettingsAdmin(Settings, admin_site)
    assert settings_admin.get_changeform_initial_data(admin_request()) == {"admin_verification_enabled": False}


def test_user_profile_admin_queryset_and_display(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    staff_user: User,
) -> None:
    org = make_org(name="Alpha Org")
    profile = UserProfile.objects.create(user=staff_user, organisation=org, role="cyber_advisor")
    up_admin = UserProfileAdmin(UserProfile, admin_site)
    annotated = up_admin.get_queryset(admin_request()).get(pk=profile.pk)

    assert up_admin.user_email(annotated) == staff_user.email
    assert up_admin.organisation_name(annotated) == "Alpha Org"


def test_admin_system_form_and_system_admin_display(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
) -> None:
    form = AdminSystemForm()
    assert not form.fields["corporate_services_other"].required
    assert not form.fields["description"].required
    assert not form.fields["action"].required
    assert isinstance(form.fields["action"].widget, forms.HiddenInput)

    org = make_org(name="Alpha Org")
    system = make_system(organisation=org)
    sys_admin = SystemAdmin(System, admin_site)
    annotated = sys_admin.get_queryset(admin_request()).get(pk=system.pk)
    assert sys_admin.organisation_name(annotated) == "Alpha Org"


def test_organisation_admin_import_csv_template(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
) -> None:
    org_admin = OrganisationAdmin(Organisation, admin_site)
    response = org_admin.import_csv_template(admin_request())

    assert response.status_code == 200
    assert response["Content-Type"] == "text/csv"
    assert "organisation_import_template.csv" in response["Content-Disposition"]
    parsed = list(csv.reader(StringIO(response.content.decode("utf-8"))))
    assert parsed[0] == org_admin.csv_headers


def test_organisation_admin_import_csv_duplicate_profile_and_existing_user(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_user: Callable[..., User],
) -> None:
    org = make_org(name="Dup Org")
    existing_user = make_user(username="dup@test.gov.uk", email="dup@test.gov.uk")
    UserProfile.objects.create(user=existing_user, organisation=org, role="cyber_advisor")

    org_admin = OrganisationAdmin(Organisation, admin_site)
    csv_buffer = StringIO()
    writer = csv.DictWriter(csv_buffer, fieldnames=org_admin.csv_headers)
    writer.writeheader()
    writer.writerow(
        {
            "Organisation": org.name,
            "Lead Government Department": "",
            "Reference": org.reference or "",
            "Type": "",
            "Email1": "dup@test.gov.uk",
            "Email2": "",
            "Email3": "",
            "Email4": "",
            "Email5": "",
            "Email6": "",
        }
    )
    csv_bytes = BytesIO(csv_buffer.getvalue().encode("utf-8"))
    uploaded = InMemoryUploadedFile(csv_bytes, "file", "dup.csv", "text/csv", csv_bytes.getbuffer().nbytes, None)

    request = admin_request(
        method="post",
        path="/admin/webcaf/organisation/import-org-csv/",
        data={"csv_file": uploaded},
    )
    response = org_admin.import_csv(request)
    assert response.status_code == 302
    assert UserProfile.objects.filter(user=existing_user, organisation=org).count() == 1


def test_custom_config_form_without_banner_display_until() -> None:
    config = Configuration.objects.create(
        name="no_banner_config",
        config_data={
            "current_assessment_period": "26/27",
            "assessment_period_end": "31 August 2027 11:59pm",
            "default_framework": "caf32",
        },
    )
    form = CustomConfigForm(instance=config)
    assert form.fields["banner_display_until"].initial is None


def test_question_lookup_and_build_preview_rows() -> None:
    lookup = _question_lookup("caf32")
    assert ("A1.a", "outcome_status") in lookup
    assert ("A1.a", "confirm_outcome_confirm_comment") in lookup
    assert ("A1.a", "confirm_outcome") in lookup

    raw_rows: list[Any] = [
        ("/A1.a/confirmation/outcome_status", "string", True, "Achieved"),
        ("/A1.a/confirmation/confirm_outcome_confirm_comment", "string", True, ""),
        ("/A1.a/confirmation/confirm_outcome", "string", False, None),
        ("", "string", False, "val"),
    ]
    preview = _build_preview_rows(raw_rows, "caf32")
    assert preview[0][0] == "A1.a.confirmation.outcome_status"
    assert preview[0][2] == "Achieved"
    assert not preview[0][3]
    assert preview[1][2] == "Not answered"
    assert preview[1][3]
    assert preview[2][2] is None
    assert not preview[2][3]
    assert preview[3][0] == ""

    fake_router = SimpleNamespace(
        framework={
            "objectives": {
                "A": {
                    "principles": {
                        "A1": {
                            "outcomes": {
                                "A1.a": {
                                    "code": "A1.a",
                                    "title": "Board",
                                    "indicators": {
                                        "bad_group": "not-a-dict",
                                        "achieved": {"A1.a.1": "not-a-dict"},
                                    },
                                }
                            }
                        }
                    }
                }
            }
        }
    )
    with patch.dict("webcaf.webcaf.frameworks.routers", {"fake": fake_router}):
        fake_lookup = _question_lookup("fake")
    assert ("A1.a", "outcome_status") in fake_lookup
    assert ("A1.a", "achieved_A1.a.1") not in fake_lookup


# --- AssessmentAdmin ----------------------------------------------------------


def test_assessment_admin_display_methods_and_completed_percentage(
    default_config: Configuration,
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
) -> None:
    org1 = make_org(name="Assessment Org 1")
    org2 = make_org(name="Assessment Org 2")
    sys1 = make_system(organisation=org1, name="Assessment Sys 1")
    sys2 = make_system(organisation=org2, name="Assessment Sys 2")
    asm_empty = make_assessment(system=sys1, assessments_data={})
    asm_full = make_assessment(
        system=sys2,
        assessments_data={"A1.a": {"confirmation": {"outcome_status": "Achieved"}}},
    )

    asm_admin = AssessmentAdmin(Assessment, admin_site)
    qs = asm_admin.get_queryset(admin_request())
    annotated_empty = qs.get(pk=asm_empty.pk)
    annotated_full = qs.get(pk=asm_full.pk)

    assert asm_admin.system_name(annotated_empty) == "Assessment Sys 1"
    assert asm_admin.system_organisation(annotated_empty) == "Assessment Org 1"
    assert asm_admin.completed_percentage(annotated_empty) == "N/A"

    with patch(
        "webcaf.webcaf.templatetags.form_extras.generate_assessment_progress_indicators",
        return_value={"percentage": 42},
    ):
        assert asm_admin.completed_percentage(annotated_full) == "42%"

    with patch(
        "webcaf.webcaf.templatetags.form_extras.generate_assessment_progress_indicators",
        return_value={"percentage": None},
    ):
        assert asm_admin.completed_percentage(annotated_full) == "N/A"


def test_assessment_admin_import_excel_get_and_preview_paths(
    default_config: Configuration,
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    excel_upload: Callable[..., SimpleUploadedFile],
    make_system: Callable[..., System],
) -> None:
    make_system()
    asm_admin = AssessmentAdmin(Assessment, admin_site)

    assert asm_admin.import_excel_standalone(admin_request()).status_code == 200

    req_no_file = admin_request(method="post")
    assert asm_admin.import_excel_standalone(req_no_file).status_code == 302
    assert "Choose an Excel file to upload." in [m.message for m in get_messages(req_no_file)]

    with patch.object(Configuration.objects, "get_default_config", return_value=None):
        req_no_cfg = admin_request(method="post", data={"excel_file": excel_upload()})
        assert asm_admin.import_excel_standalone(req_no_cfg).status_code == 302
        assert any("No active assessment period" in m.message for m in get_messages(req_no_cfg))

    with patch("webcaf.webcaf.admin.excel_to_assessment_json_with_raw", side_effect=ExcelImportError("Bad workbook")):
        req_imp_err = admin_request(method="post", data={"excel_file": excel_upload()})
        assert asm_admin.import_excel_standalone(req_imp_err).status_code == 302
        assert "Bad workbook" in [m.message for m in get_messages(req_imp_err)]

    with patch("webcaf.webcaf.admin.excel_to_assessment_json_with_raw", side_effect=RuntimeError("boom")):
        req_err = admin_request(method="post", data={"excel_file": excel_upload()})
        assert asm_admin.import_excel_standalone(req_err).status_code == 302
        assert any("Failed to import Excel file: boom" in m.message for m in get_messages(req_err))

    req_ok = admin_request(method="post", data={"excel_file": excel_upload("caf32")})
    resp_ok = asm_admin.import_excel_standalone(req_ok)
    assert resp_ok.status_code == 200
    assert b"Preview CAF Excel import" in resp_ok.content


def test_assessment_admin_create_assessment_from_import(
    default_config: Configuration,
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
) -> None:
    org1 = make_org(name="Import Org 1")
    org2 = make_org(name="Import Org 2")
    sys1 = make_system(organisation=org1, name="Import Sys 1")
    sys2 = make_system(organisation=org2, name="Import Sys 2")
    asm_admin = AssessmentAdmin(Assessment, admin_site)

    base_data = {
        "action": "upload",
        "assessment_json": json.dumps({"A1.a": {}}),
        "status": "draft",
        "caf_profile": "baseline",
        "review_type": "independent",
        "organisation": str(org1.id),
        "system": str(sys1.id),
    }

    req_bad_json = admin_request(method="post", data={**base_data, "assessment_json": "{bad"})
    assert asm_admin.import_excel_standalone(req_bad_json).status_code == 302
    assert any("Could not read the previewed data" in m.message for m in get_messages(req_bad_json))

    with patch.object(Configuration.objects, "get_default_config", return_value=None):
        req_no_cfg = admin_request(method="post", data=base_data)
        assert asm_admin.import_excel_standalone(req_no_cfg).status_code == 302

    for field, bad_val, expected_msg in [
        ("status", "invalid", "Choose a valid status"),
        ("caf_profile", "invalid", "Choose a valid CAF profile"),
        ("review_type", "invalid", "Choose a valid review type"),
        ("system", str(sys2.id), "Choose a valid organisation and one of its systems"),
    ]:
        req = admin_request(method="post", data={**base_data, field: bad_val})
        assert asm_admin.import_excel_standalone(req).status_code == 302
        assert any(expected_msg in m.message for m in get_messages(req)), field

    req_ok = admin_request(method="post", data=base_data)
    assert asm_admin.import_excel_standalone(req_ok).status_code == 302
    assert Assessment.objects.filter(system=sys1, status="draft").count() == 1

    req_dup = admin_request(method="post", data=base_data)
    assert asm_admin.import_excel_standalone(req_dup).status_code == 302
    assert any("already exists" in m.message for m in get_messages(req_dup))


def test_assessment_admin_export_excel_and_formfield_for_foreignkey(
    default_config: Configuration,
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
) -> None:
    asm_admin = AssessmentAdmin(Assessment, admin_site)

    resp = asm_admin.export_excel_template(admin_request())
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert "caf32-assessment-template.xlsx" in resp["Content-Disposition"]

    org1 = make_org(name="FK Org 1")
    org2 = make_org(name="FK Org 2")
    sys1 = make_system(organisation=org1)
    make_system(organisation=org2)
    asm = make_assessment(system=sys1)

    system_field = Assessment._meta.get_field("system")
    created_by_field = Assessment._meta.get_field("created_by")

    req_edit = admin_request(resolver_kwargs={"object_id": str(asm.pk)})
    field_edit = asm_admin.formfield_for_foreignkey(system_field, req_edit)
    assert list(field_edit.queryset) == [sys1]

    req_add = admin_request(resolver_kwargs={})
    field_add = asm_admin.formfield_for_foreignkey(system_field, req_add)
    assert field_add.queryset.count() == 2

    assert asm_admin.formfield_for_foreignkey(created_by_field, req_edit) is not None


# --- ReviewAdmin --------------------------------------------------------------


def test_review_admin_display_methods_forms_and_save(
    default_config: Configuration,
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
    superuser: User,
) -> None:
    org = make_org(name="Review Org")
    system = make_system(organisation=org, name="Review System")
    other_system = make_system(organisation=org, name="Other Review System")
    submitted_asm = make_assessment(system=system, status="submitted")
    unassigned_asm = make_assessment(system=other_system, status="submitted")
    review = make_review(assessment=submitted_asm)

    rev_admin = ReviewAdmin(Review, admin_site)
    req = admin_request()
    annotated = rev_admin.get_queryset(req).get(pk=review.pk)

    assert rev_admin.assessment_review_type(annotated) == "independent"
    assert rev_admin.assessment_system_name(annotated) == "Review System"
    assert rev_admin.assessment_reference(annotated) == submitted_asm.reference
    assert rev_admin.assessment_framework(annotated) == "caf32"
    assert rev_admin.assessment_organisation(annotated) == "Review Org"
    assert rev_admin.completed_percentage(None) == "N/A"

    with patch("webcaf.webcaf.templatetags.review_tags.get_review_completed_percentage", return_value=75):
        assert rev_admin.completed_percentage(annotated) == "75%"
    with patch("webcaf.webcaf.templatetags.review_tags.get_review_completed_percentage", return_value=None):
        assert rev_admin.completed_percentage(annotated) == "N/A"

    add_form = rev_admin.get_form(req, obj=None)
    assert list(add_form.base_fields["assessment"].queryset) == [unassigned_asm]

    change_form = rev_admin.get_form(req, obj=review)
    assert set(change_form.base_fields["assessment"].queryset.values_list("pk", flat=True)) == {
        unassigned_asm.pk,
        submitted_asm.pk,
    }
    limited_form = rev_admin.get_form(req, obj=review, fields=["status"])
    assert "assessment" not in limited_form.base_fields

    other_fk = Review._meta.get_field("last_updated_by")
    assert rev_admin.formfield_for_foreignkey(other_fk, req) is not None

    mock_form = MagicMock()
    mock_form.save.return_value = review
    assert rev_admin.save_form(req, mock_form, change=True) == review

    post_req = admin_request(method="post", data={"_save": "Save"})
    rev_admin.save_model(post_req, review, form=mock_form, change=True)
    review.refresh_from_db()
    assert review.last_updated_by == superuser


def test_review_admin_import_excel_preview_paths(
    default_config: Configuration,
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    excel_upload: Callable[..., SimpleUploadedFile],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    superuser: User,
) -> None:
    org = make_org(name="Review Import Org")
    system = make_system(organisation=org, name="Review Import System")
    submitted_asm = make_assessment(system=system, status="submitted")
    rev_admin = ReviewAdmin(Review, admin_site)

    assert rev_admin.import_excel_standalone(admin_request()).status_code == 200
    assert rev_admin.import_excel_standalone(admin_request(method="post")).status_code == 302

    with patch.object(Configuration.objects, "get_default_config", return_value=None):
        req_no_cfg = admin_request(method="post", data={"excel_file": excel_upload()})
        assert rev_admin.import_excel_standalone(req_no_cfg).status_code == 302

    with patch("webcaf.webcaf.admin.excel_to_assessment_json_with_raw", side_effect=ExcelImportError("Corrupt file")):
        req_err = admin_request(method="post", data={"excel_file": excel_upload()})
        assert rev_admin.import_excel_standalone(req_err).status_code == 302
        assert "Corrupt file" in [m.message for m in get_messages(req_err)]

    with patch("webcaf.webcaf.admin.excel_to_assessment_json_with_raw", side_effect=RuntimeError("unexpected")):
        req_exc = admin_request(method="post", data={"excel_file": excel_upload()})
        assert rev_admin.import_excel_standalone(req_exc).status_code == 302

    with patch("webcaf.webcaf.admin.excel_framework_id", return_value="unknown_fw"):
        req_fw = admin_request(
            method="post",
            data={"excel_file": excel_upload(), "assessment": str(submitted_asm.id)},
        )
        assert rev_admin.import_excel_standalone(req_fw).status_code == 302
        assert any("supported CAF template" in m.message for m in get_messages(req_fw))

    req_bad_asm = admin_request(
        method="post",
        data={"excel_file": excel_upload(), "assessment": "999999"},
    )
    assert rev_admin.import_excel_standalone(req_bad_asm).status_code == 302
    assert "Choose a valid submitted assessment." in [m.message for m in get_messages(req_bad_asm)]

    submitted_asm.framework = "caf40"
    submitted_asm.save()
    req_mismatch = admin_request(
        method="post",
        data={"excel_file": excel_upload("caf32"), "assessment": str(submitted_asm.id)},
    )
    assert rev_admin.import_excel_standalone(req_mismatch).status_code == 302
    assert any("was generated for" in m.message for m in get_messages(req_mismatch))

    submitted_asm.framework = "caf32"
    submitted_asm.save()
    req_ok = admin_request(
        method="post",
        data={"excel_file": excel_upload("caf32"), "assessment": str(submitted_asm.id)},
    )
    resp_ok = rev_admin.import_excel_standalone(req_ok)
    assert resp_ok.status_code == 200
    assert b"Preview CAF Excel review import" in resp_ok.content

    UserProfile.objects.create(user=superuser, organisation=org, role="cyber_advisor")
    req_ok_profile = admin_request(
        method="post",
        data={"excel_file": excel_upload("caf32"), "assessment": str(submitted_asm.id)},
    )
    assert rev_admin.import_excel_standalone(req_ok_profile).status_code == 200


def test_review_admin_create_review_from_import(
    default_config: Configuration,
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
) -> None:
    system = make_system()
    submitted_asm = make_assessment(system=system, status="submitted")
    draft_asm = make_assessment(system=system, status="draft")
    rev_admin = ReviewAdmin(Review, admin_site)

    base_data = {
        "action": "upload",
        "review_json": json.dumps({"assessor_response_data": {}}),
        "status": "in_progress",
        "assessment": str(submitted_asm.id),
    }

    assert (
        rev_admin.import_excel_standalone(
            admin_request(method="post", data={**base_data, "review_json": "{bad"})
        ).status_code
        == 302
    )
    assert (
        rev_admin.import_excel_standalone(
            admin_request(method="post", data={**base_data, "status": "bogus"})
        ).status_code
        == 302
    )
    assert (
        rev_admin.import_excel_standalone(
            admin_request(method="post", data={**base_data, "assessment": str(draft_asm.id)})
        ).status_code
        == 302
    )

    assert rev_admin.import_excel_standalone(admin_request(method="post", data=base_data)).status_code == 302
    assert Review.objects.filter(assessment=submitted_asm).count() == 1

    req_dup = admin_request(method="post", data=base_data)
    assert rev_admin.import_excel_standalone(req_dup).status_code == 302
    assert any("already exists" in m.message for m in get_messages(req_dup))


# --- TipAdmin & UserAssociationAdmin ------------------------------------------


def test_tip_admin_superuser_get_form_not_readonly(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_tip: Callable[..., Tip],
) -> None:
    tip = make_tip()
    tip_admin = TipAdmin(Tip, admin_site)
    form_cls = tip_admin.get_form(admin_request(), tip)
    assert not form_cls.base_fields["tip_data"].widget.attrs.get("readonly")


def test_tip_admin_display_methods_status_badge_links_and_percentage(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_system: Callable[..., System],
    make_assessment: Callable[..., Assessment],
    make_review: Callable[..., Review],
    make_tip: Callable[..., Tip],
) -> None:
    org = make_org(name="Tip Org")
    system = make_system(organisation=org, name="Tip System")
    assessment = make_assessment(system=system)
    review = make_review(assessment=assessment)
    tip = make_tip(review=review)

    tip_admin = TipAdmin(Tip, admin_site)
    annotated = tip_admin.get_queryset(admin_request()).get(pk=tip.pk)

    assert tip_admin.assessment_review_type(annotated) == "independent"
    assert tip_admin.assessment_system_name(annotated) == "Tip System"
    assert tip_admin.assessment_reference(annotated) == assessment.reference
    assert tip_admin.assessment_framework(annotated) == "caf32"
    assert tip_admin.assessment_organisation(annotated) == "Tip Org"
    assert tip_admin.assessment_period(annotated) == "49/50"

    for status, expected_cls in [
        ("review", "pending"),
        ("approved", "approved"),
        ("rejected", "rejected"),
        ("completed", "completed"),
    ]:
        annotated.status = status
        assert expected_cls in tip_admin.status_badge(annotated)
    annotated.status = "in_progress"
    assert tip_admin.status_badge(annotated) == annotated.get_status_display()

    assert "View PDF" in tip_admin.pdf_link(tip)
    assert "View Excel" in tip_admin.excel_link(tip)
    unsaved = Tip(review=review)
    assert tip_admin.pdf_link(None) == "-"
    assert tip_admin.pdf_link(unsaved) == "-"
    assert tip_admin.excel_link(None) == "-"
    assert tip_admin.excel_link(unsaved) == "-"

    assert tip_admin.completed_percentage(None) == "-"
    assert tip_admin.completed_percentage(unsaved) == "-"
    with patch("webcaf.webcaf.utils.review.get_review_recommendations", return_value=[]):
        assert tip_admin.completed_percentage(tip) == "0%"

    bad_obj = MagicMock(pk=1)
    type(bad_obj).completed_percentage = property(lambda _self: (_ for _ in ()).throw(RuntimeError("calc err")))
    with patch.object(tip_admin, "logger", MagicMock()):
        assert tip_admin.completed_percentage(bad_obj) == "-"


def test_tip_admin_formfield_for_foreignkey_and_permissions(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_tip: Callable[..., Tip],
    make_user: Callable[..., User],
) -> None:
    tip = make_tip()
    tip_admin = TipAdmin(Tip, admin_site)
    req = admin_request()

    assert tip_admin.formfield_for_foreignkey(Tip._meta.get_field("review"), req) is not None
    assert tip_admin.formfield_for_foreignkey(Tip._meta.get_field("last_updated_by"), req) is not None

    approver = make_user(username="tip_approver", is_staff=True, permissions=["can_approve_tip"])
    assert tip_admin.has_change_permission(admin_request(approver, method="get"), tip)
    assert tip_admin.has_change_permission(admin_request(approver, method="post", data={"_approve": "1"}), tip)
    assert tip_admin.has_change_permission(admin_request(approver, method="post", data={"_reject": "1"}), tip)


def test_tip_admin_download_view_pdf_and_excel(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_tip: Callable[..., Tip],
) -> None:
    tip = make_tip()
    tip_admin = TipAdmin(Tip, admin_site)
    req = admin_request()

    with patch("webcaf.webcaf.admin.RecommendationService") as mock_svc_cls:
        mock_svc = mock_svc_cls.return_value
        mock_svc.filter_recommendations.return_value = []
        mock_svc.render_pdf.return_value = HttpResponse(b"%PDF", content_type="application/pdf")
        mock_svc.render_excel.return_value = HttpResponse(b"XLSX", content_type="application/octet-stream")

        assert tip_admin.download_view(req, tip.pk, "pdf").content == b"%PDF"
        mock_svc.render_pdf.assert_called_once()

        assert tip_admin.download_view(req, tip.pk, "excel").content == b"XLSX"
        mock_svc.render_excel.assert_called_once()


def test_tip_admin_save_model_actions(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_tip: Callable[..., Tip],
    superuser: User,
) -> None:
    tip = make_tip()
    tip_admin = TipAdmin(Tip, admin_site)

    tip_admin.save_model(admin_request(method="post", data={"_save": "Save"}), tip, form=None, change=True)
    assert tip.last_updated_by == superuser

    with (
        patch.object(tip, "approve") as mock_approve,
        patch.object(tip, "reject") as mock_reject,
        patch.object(tip, "reopen") as mock_reopen,
    ):
        tip_admin.save_model(admin_request(method="post", data={"_approve": "1"}), tip, form=None, change=True)
        mock_approve.assert_called_once_with(superuser)

        tip_admin.save_model(admin_request(method="post", data={"_reject": "1"}), tip, form=None, change=True)
        mock_reject.assert_called_once_with(superuser)

        tip_admin.save_model(admin_request(method="post", data={"_reopen": "1"}), tip, form=None, change=True)
        mock_reopen.assert_called_once_with(superuser)


def test_user_association_admin_formfield_for_foreignkey(
    admin_site: AdminSite,
    admin_request: Callable[..., HttpRequest],
    make_org: Callable[..., Organisation],
    make_user: Callable[..., User],
    superuser: User,
) -> None:
    org = make_org()
    frontend_cyber = make_user(username="fe_cyber", is_active=True, is_staff=False)
    UserProfile.objects.create(user=frontend_cyber, organisation=org, role="cyber_advisor")
    frontend_other = make_user(username="fe_other", is_active=True, is_staff=False)
    UserProfile.objects.create(user=frontend_other, organisation=org, role="organisation_user")
    backend_staff = make_user(username="be_staff", is_active=True, is_staff=True, is_superuser=False)

    ua_admin = UserAssociationAdmin(UserAssociation, admin_site)
    req = admin_request()

    fe_field = ua_admin.formfield_for_foreignkey(UserAssociation._meta.get_field("frontend_user"), req)
    assert frontend_cyber in fe_field.queryset
    assert frontend_other not in fe_field.queryset

    be_field = ua_admin.formfield_for_foreignkey(UserAssociation._meta.get_field("backend_user"), req)
    assert backend_staff in be_field.queryset
    assert superuser not in be_field.queryset
    assert frontend_cyber not in be_field.queryset
