"""Pytest fixtures for WebCAF view tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.test import Client

    from webcaf.webcaf.models import Organisation, UserProfile


@pytest.fixture
def login_as(
    db: Any,
    client: Client,
    make_user: Callable[..., User],
) -> Callable[..., tuple[Client, UserProfile]]:
    """Log in a user with the requested role/organisation and set current_profile_id in session."""
    from webcaf.webcaf.models import UserProfile

    def _login(
        role: str,
        organisation: Organisation,
        *,
        username: str | None = None,
    ) -> tuple[Client, UserProfile]:
        user = make_user(username=username)
        profile = UserProfile.objects.create(user=user, organisation=organisation, role=role)
        client.force_login(user)
        session = client.session
        session["current_profile_id"] = profile.id
        session.save()
        return client, profile

    return _login
