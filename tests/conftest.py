"""Shared pytest fixtures for WebCAF tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from io import BytesIO
from itertools import count
from typing import TYPE_CHECKING, Any

import pytest
from freezegun import freeze_time

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.http import HttpRequest

    from webcaf.webcaf.models import (
        Assessment,
        Configuration,
        Organisation,
        Review,
        System,
        Tip,
    )


@pytest.fixture
def frozen_2050() -> Iterator[None]:
    """Freeze wall-clock time to 2050-01-15 so test assessment periods don't clash with real data."""
    with freeze_time("2050-01-15 10:00:00"):
        yield


@pytest.fixture
def default_config(db: Any, frozen_2050: None) -> Configuration:
    """Active assessment period configuration aligned with frozen test time (2050-01-15)."""
    from webcaf.webcaf.models import Configuration

    return Configuration.objects.create(
        name="2050 Assessment Period",
        config_data={
            "current_assessment_period": "49/50",
            "assessment_period_end": "31 March 2050 11:59pm",
            "banner_display_until": "31 March 2050 11:59pm",
            "default_framework": "caf32",
        },
    )


@pytest.fixture
def make_org(db: Any) -> Callable[..., Organisation]:
    from webcaf.webcaf.models import Organisation

    seq = count(1)

    def _make_org(**kwargs: Any) -> Organisation:
        defaults = {"name": f"Test Organisation {next(seq)}"}
        defaults.update(kwargs)
        return Organisation.objects.create(**defaults)

    return _make_org


@pytest.fixture
def make_system(db: Any, make_org: Callable[..., Organisation]) -> Callable[..., System]:
    from webcaf.webcaf.models import System

    seq = count(1)

    def _make_system(organisation: Organisation | None = None, **kwargs: Any) -> System:
        org = organisation or make_org()
        defaults = {"name": f"Test System {next(seq)}", "organisation": org}
        defaults.update(kwargs)
        return System.objects.create(**defaults)

    return _make_system


@pytest.fixture
def make_assessment(db: Any, make_system: Callable[..., System]) -> Callable[..., Assessment]:
    from webcaf.webcaf.models import Assessment

    def _make_assessment(system: System | None = None, **kwargs: Any) -> Assessment:
        sys_obj = system or make_system()
        defaults: dict[str, Any] = {
            "system": sys_obj,
            "status": "submitted",
            "assessment_period": "49/50",
            "framework": "caf32",
            "caf_profile": "baseline",
            "review_type": "independent",
        }
        defaults.update(kwargs)
        return Assessment.objects.create(**defaults)

    return _make_assessment


@pytest.fixture
def make_review(db: Any, make_assessment: Callable[..., Assessment]) -> Callable[..., Review]:
    from webcaf.webcaf.models import Review

    def _make_review(assessment: Assessment | None = None, **kwargs: Any) -> Review:
        asm = assessment or make_assessment()
        defaults: dict[str, Any] = {"assessment": asm, "status": "in_progress"}
        defaults.update(kwargs)
        return Review.objects.create(**defaults)

    return _make_review


@pytest.fixture
def make_tip(db: Any, make_review: Callable[..., Review]) -> Callable[..., Tip]:
    from webcaf.webcaf.models import Tip

    def _make_tip(review: Review | None = None, **kwargs: Any) -> Tip:
        rev = review or make_review()
        defaults: dict[str, Any] = {"review": rev, "status": "in_progress"}
        defaults.update(kwargs)
        return Tip.objects.create(**defaults)

    return _make_tip


@pytest.fixture
def make_user(db: Any) -> Callable[..., User]:
    from django.contrib.auth.models import Group, Permission, User

    seq = count(1)

    def _make_user(
        *,
        username: str | None = None,
        email: str | None = None,
        password: str = "pw",  # pragma: allowlist secret
        is_staff: bool = False,
        is_superuser: bool = False,
        groups: list[str] | None = None,
        permissions: list[str] | None = None,
        **extra: Any,
    ) -> User:
        idx = next(seq)
        uname = username or f"user_{idx}"
        uemail = email or f"{uname}@test.gov.uk"
        if is_superuser:
            user = User.objects.create_superuser(username=uname, email=uemail, password=password, **extra)
        else:
            user = User.objects.create_user(
                username=uname,
                email=uemail,
                password=password,
                is_staff=is_staff,
                **extra,
            )
        for group_name in groups or []:
            group, _ = Group.objects.get_or_create(name=group_name)
            user.groups.add(group)
        if permissions:
            for codename in permissions:
                user.user_permissions.add(Permission.objects.get(codename=codename))
            # Re-fetch to clear Django's per-instance permission cache
            user = User.objects.get(pk=user.pk)
        return user

    return _make_user


@pytest.fixture
def superuser(make_user: Callable[..., User]) -> User:
    return make_user(username="super_test", is_superuser=True, first_name="Super", last_name="Admin")


@pytest.fixture
def staff_user(make_user: Callable[..., User]) -> User:
    return make_user(username="staff_test", is_staff=True)


@pytest.fixture
def add_request_middleware() -> Callable[[HttpRequest], HttpRequest]:
    """Attach Django SessionMiddleware and MessageMiddleware to a RequestFactory request."""
    from django.contrib.messages.middleware import MessageMiddleware
    from django.contrib.sessions.middleware import SessionMiddleware
    from django.http import HttpResponse

    def _attach(request: HttpRequest) -> HttpRequest:
        def get_response(_req: HttpRequest) -> HttpResponse:
            return HttpResponse()

        session_mw = SessionMiddleware(get_response)
        session_mw.process_request(request)
        request.session.save()

        message_mw = MessageMiddleware(get_response)
        message_mw.process_request(request)
        return request

    return _attach


@pytest.fixture(scope="session")
def _excel_template_cache() -> dict[str, bytes]:
    return {}


@pytest.fixture
def excel_upload(_excel_template_cache: dict[str, bytes]) -> Callable[..., SimpleUploadedFile]:
    """Return a fresh SimpleUploadedFile containing a valid CAF Excel template."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from webcaf.webcaf.utils.excel_exporter import create_assessment_template_workbook

    def _build(framework_id: str = "caf32") -> SimpleUploadedFile:
        if framework_id not in _excel_template_cache:
            wb = create_assessment_template_workbook(framework_id)
            buf = BytesIO()
            wb.save(buf)
            _excel_template_cache[framework_id] = buf.getvalue()
        return SimpleUploadedFile(
            f"{framework_id}.xlsx",
            _excel_template_cache[framework_id],
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    return _build
