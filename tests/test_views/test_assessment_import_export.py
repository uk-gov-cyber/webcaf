from collections.abc import Callable
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from django.template.response import TemplateResponse
from django.test import Client, RequestFactory
from django.urls import reverse

from webcaf.webcaf.models import Configuration, Organisation, UserProfile
from webcaf.webcaf.utils.excel_importer import ExcelImportError
from webcaf.webcaf.views.assessments.import_export import ImportAssessmentExcelView

# All tests in this file require DB state and a deterministic future date (2050)
# to prevent subscription/expiration logic from breaking over time.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_2050")]


def _import_request(
    rf: RequestFactory,
    add_request_middleware: Callable[[HttpRequest], HttpRequest],
    profile: UserProfile,
    *,
    method: str = "get",
    data: dict | None = None,
) -> HttpRequest:
    request: HttpRequest = getattr(rf, method)("/import-excel/", data or {})
    request.user = profile.user
    request = add_request_middleware(request)
    request.session["current_profile_id"] = profile.id
    return request


# ExportAssessmentTemplateView


def test_export_assessment_template_view_allowed_and_forbidden(
    default_config: Configuration,
    make_org: Callable[..., Organisation],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Export Org")
    url = reverse("export-assessment-template")

    lead_client, _ = login_as("organisation_lead", org)
    resp = lead_client.get(url)
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert "caf32-assessment-template.xlsx" in resp["Content-Disposition"]

    # Non-lead user is forbidden
    user_client, _ = login_as("organisation_user", org)
    resp_forbidden = user_client.get(url)
    assert resp_forbidden.status_code == 403


# ImportAssessmentExcelView


def test_import_assessment_excel_view_get_and_post_paths(
    rf: RequestFactory,
    add_request_middleware: Callable[[HttpRequest], HttpRequest],
    excel_upload: Callable[..., SimpleUploadedFile],
    make_org: Callable[..., Organisation],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Import Org")
    _, profile = login_as("organisation_lead", org)
    view = ImportAssessmentExcelView.as_view()

    # GET renders form with breadcrumbs
    req_get = _import_request(rf, add_request_middleware, profile, method="get")
    resp_get = view(req_get)
    assert resp_get.status_code == 200
    assert isinstance(resp_get, TemplateResponse)
    assert resp_get.context_data is not None
    assert resp_get.context_data["breadcrumbs"][-1]["text"] == "Import CAF Excel file"

    # POST with ExcelImportError returns form_invalid with error message
    req_imp_err = _import_request(
        rf, add_request_middleware, profile, method="post", data={"excel_file": excel_upload()}
    )
    with patch(
        "webcaf.webcaf.views.assessments.import_export.excel_to_assessment_json",
        side_effect=ExcelImportError("Invalid template"),
    ):
        resp_imp_err = view(req_imp_err)
    assert resp_imp_err.status_code == 200
    assert "Invalid template" in [m.message for m in get_messages(req_imp_err)]

    # POST with unexpected Exception logs and returns form_invalid
    req_exc = _import_request(rf, add_request_middleware, profile, method="post", data={"excel_file": excel_upload()})
    with patch(
        "webcaf.webcaf.views.assessments.import_export.excel_to_assessment_json",
        side_effect=RuntimeError("boom"),
    ):
        resp_exc = view(req_exc)
    assert resp_exc.status_code == 200
    assert any("Failed to import Excel file: boom" in m.message for m in get_messages(req_exc))

    # POST success adds success message and redirects to my-account
    req_ok = _import_request(rf, add_request_middleware, profile, method="post", data={"excel_file": excel_upload()})
    with patch("webcaf.webcaf.views.assessments.import_export.excel_to_assessment_json", return_value={}):
        resp_ok = view(req_ok)
    assert resp_ok.status_code == 302
    assert resp_ok["Location"] == reverse("my-account")
    assert "Imported Excel file successfully." in [m.message for m in get_messages(req_ok)]

    # Non-lead user cannot access ImportAssessmentExcelView
    _, non_lead_profile = login_as("organisation_user", org)
    req_denied = _import_request(rf, add_request_middleware, non_lead_profile, method="get")
    with pytest.raises(PermissionDenied):
        view(req_denied)
