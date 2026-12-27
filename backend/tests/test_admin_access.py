import pytest
from fastapi import HTTPException

from app.core.auth import User, get_current_admin_user, get_current_user, is_admin_email
from app.main import app

_ADMIN_ROUTES = ["/admin/stats", "/admin/brands"]


def test_is_admin_email_matches_allow_list_case_insensitively(monkeypatch):
    monkeypatch.setattr("app.core.auth.settings.ADMIN_EMAILS", "Op@Example.com")

    assert is_admin_email("op@example.com") is True
    assert is_admin_email("other@example.com") is False


@pytest.mark.parametrize(
    "admin_emails",
    [
        pytest.param("", id="empty"),
        pytest.param(None, id="unset"),
    ],
)
def test_empty_or_unset_allow_list_denies_everyone(monkeypatch, admin_emails):
    monkeypatch.setattr("app.core.auth.settings.ADMIN_EMAILS", admin_emails)

    assert is_admin_email("op@example.com") is False
    assert is_admin_email("other@example.com") is False


def test_get_current_admin_user_denies_non_operator(monkeypatch):
    monkeypatch.setattr("app.core.auth.settings.ADMIN_EMAILS", "op@example.com")
    user = User(id="u1", email="nope@example.com")

    with pytest.raises(HTTPException) as exc:
        get_current_admin_user(user=user)

    assert exc.value.status_code == 403
    assert exc.value.detail["error"]["code"] == "FORBIDDEN"


def test_get_current_admin_user_returns_operator(monkeypatch):
    monkeypatch.setattr("app.core.auth.settings.ADMIN_EMAILS", "op@example.com")
    user = User(id="u1", email="op@example.com")

    assert get_current_admin_user(user=user) == user


def test_non_first_admin_email_with_surrounding_spaces_is_allowed(monkeypatch):
    monkeypatch.setattr(
        "app.core.auth.settings.ADMIN_EMAILS",
        "first@example.com,  op@example.com  ",
    )

    assert is_admin_email("op@example.com") is True
    assert is_admin_email("other@example.com") is False


@pytest.mark.parametrize("path", _ADMIN_ROUTES)
def test_admin_route_without_token_returns_401(client, path):
    response = client.get(path)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


@pytest.mark.parametrize("path", _ADMIN_ROUTES)
def test_admin_route_non_admin_returns_403(client, monkeypatch, path):
    monkeypatch.setattr("app.core.auth.settings.ADMIN_EMAILS", "op@example.com")
    app.dependency_overrides[get_current_user] = lambda: User(
        id="user-non-admin",
        email="nope@example.com",
    )
    try:
        response = client.get(path)
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
