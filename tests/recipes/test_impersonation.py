from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, override_settings
from rest_framework.authentication import SessionAuthentication

from tests.recipes.impersonation import may_impersonate
from tests.testapp.models import Author, Post

pytestmark = pytest.mark.django_db

_PROJECT = override_settings(
    ROOT_URLCONF="tests.recipes.impersonation",
    SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies",
    MIDDLEWARE=[
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
    ],
)
_POLICY = override_settings(
    SERVICE_SPECS_IMPERSONATION_POLICY="tests.recipes.impersonation.may_impersonate"
)


@pytest.fixture(autouse=True)
def project() -> Any:
    with _PROJECT, _POLICY:
        yield


@pytest.fixture
def ana() -> User:
    Post.objects.create(title="Mine", author=Author.objects.create(name="ana"))
    return User.objects.create(username="ana", email="ana@example.com")


@pytest.fixture
def support() -> Client:
    client = Client()
    client.force_login(User.objects.create(username="sam", is_staff=True))
    return client


def test_support_reads_the_customer_s_rows_until_they_stop(support: Client, ana: User) -> None:
    assert support.get("/posts/").json() == []

    assert support.post(f"/impersonate/{ana.pk}/").status_code == 204
    assert support.get("/posts/").json() == [{"title": "Mine"}]

    assert support.post("/impersonate/stop/").status_code == 204
    assert support.get("/posts/").json() == []


def test_a_write_records_who_really_made_it(support: Client, ana: User, caplog: Any) -> None:
    caplog.set_level("INFO", "impersonation")
    support.post(f"/impersonate/{ana.pk}/")

    response = support.post("/posts/", {"title": "Hello"}, content_type="application/json")

    assert response.status_code == 201, response.json()
    assert "for ana by sam" in caplog.text


def test_the_spec_that_opts_out_is_refused(support: Client, ana: User) -> None:
    support.post(f"/impersonate/{ana.pk}/")
    body = {"email": "sam@example.com"}

    assert support.post("/email/", body, content_type="application/json").status_code == 403

    ana.refresh_from_db()
    assert ana.email == "ana@example.com"
    own = Client()
    own.force_login(ana)
    assert own.post("/email/", body, content_type="application/json").status_code == 204


def test_with_no_policy_the_hook_alone_opens_nothing(support: Client, ana: User) -> None:
    support.post(f"/impersonate/{ana.pk}/")

    with override_settings(SERVICE_SPECS_IMPERSONATION_POLICY=None):
        assert support.get("/posts/").status_code == 403


def test_a_customer_deleted_meanwhile_is_a_refusal(support: Client, ana: User) -> None:
    support.post(f"/impersonate/{ana.pk}/")
    ana.delete()

    response = support.get("/posts/")

    assert response.status_code == 403
    assert response.json() == {"detail": "The person you were logged in as is gone."}


def test_a_customer_starts_nothing(ana: User) -> None:
    client = Client()
    client.force_login(ana)
    other = User.objects.create(username="bob")

    assert client.post(f"/impersonate/{other.pk}/").status_code == 403
    assert client.post("/impersonate/999/").status_code == 403


def test_the_policy_refuses_a_colleague() -> None:
    staff = User(username="sam", is_staff=True)

    assert may_impersonate(staff, User(username="ana")) is True
    assert may_impersonate(staff, User(username="kim", is_staff=True)) is False
    assert may_impersonate(staff, User(username="root", is_superuser=True)) is False


def test_a_schema_served_to_the_reader_alone_is_still_served(support: Client, ana: User) -> None:
    """drf-spectacular asks the hook with a mock request, which carries no session."""
    views = pytest.importorskip("drf_spectacular.views")
    view = views.SpectacularAPIView.as_view(
        serve_public=False,
        urlconf="tests.recipes.impersonation",
        authentication_classes=[SessionAuthentication],
    )
    request = RequestFactory().get("/schema/")
    request.user = User.objects.get(username="sam")

    response = view(request)

    assert response.status_code == 200
    assert "/posts/" in response.data["paths"]
