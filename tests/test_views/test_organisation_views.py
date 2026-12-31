from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertRedirects

from webcaf.webcaf.models import Organisation, UserProfile
from webcaf.webcaf.views.organisation import OrganisationContactForm, OrganisationTypeForm

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_2050")]


# Forms


def test_organisation_contact_form_validation(make_org: Callable[..., Organisation]) -> None:
    org = make_org(name="Contact Form Org")

    invalid_form = OrganisationContactForm(
        data={"contact_name": "", "contact_role": "", "contact_email": ""},
        instance=org,
    )
    assert not invalid_form.is_valid()
    assert "Enter full name" in invalid_form.errors["contact_name"]
    assert "Enter organisation role" in invalid_form.errors["contact_role"]
    assert "Enter an email address" in invalid_form.errors["contact_email"]

    valid_form = OrganisationContactForm(
        data={
            "contact_name": "Jane Doe",
            "contact_role": "CISO",
            "contact_email": "jane@example.gov.uk",
        },
        instance=org,
    )
    assert valid_form.is_valid()


def test_organisation_type_form_validation(make_org: Callable[..., Organisation]) -> None:
    org = make_org(name="Type Form Org")

    invalid_form = OrganisationTypeForm(data={"organisation_type": ""}, instance=org)
    assert not invalid_form.is_valid()
    assert "Select an organisation type" in invalid_form.errors["organisation_type"]

    valid_form = OrganisationTypeForm(data={"organisation_type": "ministerial-department"}, instance=org)
    assert valid_form.is_valid()


# --- OrganisationTypeView, OrganisationContactView, MyOrganisationView --------


def test_organisation_type_view_get_and_post(
    make_org: Callable[..., Organisation],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Type View Org")
    client, profile = login_as("organisation_lead", org)
    url = reverse("edit-my-organisation-type", kwargs={"profile_uid": profile.uid})

    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert resp_get.context["profile"] == profile

    resp_post = client.post(url, data={"organisation_type": "executive-agency"})
    assertRedirects(
        resp_post,
        reverse("edit-my-organisation-contact", kwargs={"profile_uid": profile.uid}),
        fetch_redirect_response=False,
    )
    org.refresh_from_db()
    assert org.organisation_type == "executive-agency"


def test_organisation_contact_view_get_and_post(
    make_org: Callable[..., Organisation],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="Contact View Org")
    client, profile = login_as("organisation_lead", org)
    url = reverse("edit-my-organisation-contact", kwargs={"profile_uid": profile.uid})

    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert resp_get.context["profile"] == profile

    resp_post = client.post(
        url,
        data={
            "contact_name": "Alex Smith",
            "contact_role": "Security Lead",
            "contact_email": "alex@example.gov.uk",
        },
    )
    assertRedirects(
        resp_post,
        reverse("my-organisation", kwargs={"profile_uid": profile.uid}),
        fetch_redirect_response=False,
    )
    org.refresh_from_db()
    assert org.contact_name == "Alex Smith"
    assert org.contact_role == "Security Lead"
    assert org.contact_email == "alex@example.gov.uk"


def test_my_organisation_view_get(
    make_org: Callable[..., Organisation],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org = make_org(name="My Org View Org")
    client, profile = login_as("organisation_lead", org)
    url = reverse("my-organisation", kwargs={"profile_uid": profile.uid})

    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.context["profile"] == profile


# ChangeActiveProfileView


def test_change_active_profile_view_get_and_post(
    make_org: Callable[..., Organisation],
    make_user: Callable[..., User],
    login_as: Callable[..., tuple[Client, UserProfile]],
) -> None:
    org_b = make_org(name="Zebra Org")
    org_a = make_org(name="Alpha Org")
    client, profile_b = login_as("organisation_lead", org_b)
    profile_a = UserProfile.objects.create(user=profile_b.user, organisation=org_a, role="cyber_advisor")

    url = reverse("change-organisation")
    resp_get = client.get(url)
    assert resp_get.status_code == 200
    assert list(resp_get.context["profiles"]) == [profile_a, profile_b]

    # Switching to own second profile updates current_profile_id and redirects
    resp_switch = client.post(url, data={"profile_uid": str(profile_a.uid)})
    assertRedirects(resp_switch, reverse("my-account"), fetch_redirect_response=False)
    assert client.session["current_profile_id"] == profile_a.id

    # Submitting with no profile_uid redirects back to my-account unchanged
    resp_empty = client.post(url, data={})
    assertRedirects(resp_empty, reverse("my-account"), fetch_redirect_response=False)
    assert client.session["current_profile_id"] == profile_a.id

    # Attempting to switch to another user's profile returns 403
    other_user = make_user(username="other_org_user")
    other_profile = UserProfile.objects.create(user=other_user, organisation=org_a, role="organisation_lead")
    resp_forbidden = client.post(url, data={"profile_uid": str(other_profile.uid)})
    assert resp_forbidden.status_code == 403
    assert client.session["current_profile_id"] == profile_a.id
