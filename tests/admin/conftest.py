"""Pytest fixtures for Django admin tests."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from django.contrib.admin.sites import AdminSite
    from django.contrib.auth.models import User
    from django.http import HttpRequest
    from django.test import RequestFactory


@pytest.fixture
def admin_site() -> AdminSite:
    from django.contrib.admin.sites import AdminSite

    return AdminSite()


@pytest.fixture
def admin_request(
    rf: RequestFactory,
    superuser: User,
    add_request_middleware: Callable[[HttpRequest], HttpRequest],
) -> Callable[..., HttpRequest]:
    """Build a Django admin HttpRequest with session, messages, and optional resolver kwargs."""

    def _make_request(
        user: User | None = None,
        *,
        method: str = "get",
        path: str = "/",
        data: dict[str, Any] | None = None,
        resolver_kwargs: dict[str, Any] | None = None,
    ) -> HttpRequest:
        request: HttpRequest = getattr(rf, method)(path, data or {})
        request.user = user or superuser
        if resolver_kwargs is not None:
            request.resolver_match = SimpleNamespace(kwargs=resolver_kwargs)  # type: ignore[assignment]
        return add_request_middleware(request)

    return _make_request
