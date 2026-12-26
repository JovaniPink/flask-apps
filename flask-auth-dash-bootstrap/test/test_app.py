"""Authentication and Dash integration smoke tests."""

import pytest

from app import create_app
from app.extensions import db


def test_runtime_requires_a_secret_key():
    with pytest.raises(RuntimeError, match="SECRET_KEY must be set"):
        create_app({"SECRET_KEY": None})


@pytest.fixture()
def application():
    app = create_app(
        {
            "SECRET_KEY": "isolated-test-secret",
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "WTF_CSRF_ENABLED": False,
        }
    )
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def test_landing_page_and_dashboard_auth_gate(application):
    client = application.test_client()

    assert client.get("/").status_code == 200

    protected = client.get("/dashboard/")
    assert protected.status_code == 302
    assert "/login/" in protected.headers["Location"]


def test_registration_login_and_dashboard_access(application):
    client = application.test_client()

    registered = client.post(
        "/register/",
        data={"username": "ada", "password": "analytical-engine"},
    )
    assert registered.status_code == 302
    assert registered.headers["Location"].endswith("/login/")

    logged_in = client.post(
        "/login/?next=/dashboard/",
        data={"username": "ada", "password": "analytical-engine"},
    )
    assert logged_in.status_code == 302
    assert logged_in.headers["Location"].endswith("/dashboard/")

    dashboard = client.get("/dashboard/")
    assert dashboard.status_code == 200
    assert "Dashapp 1" in dashboard.text


@pytest.mark.parametrize("next_page", ["https:///example.test", "/\\example.test", "javascript:alert(1)", "//example.test"])
def test_login_rejects_nonlocal_redirects(application, next_page):
    from urllib.parse import urlencode

    client = application.test_client()
    client.post("/register/", data={"username": "ada", "password": "analytical-engine"})
    response = client.post(
        "/login/?" + urlencode({"next": next_page}),
        data={"username": "ada", "password": "analytical-engine"},
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/"


def test_duplicate_registration_returns_409_without_crashing(application):
    client = application.test_client()

    first = client.post(
        "/register/",
        data={"username": "ada", "password": "analytical-engine"},
    )
    assert first.status_code == 302

    duplicate = client.post(
        "/register/",
        data={"username": "ada", "password": "other-password"},
    )
    assert duplicate.status_code == 409
    assert "already registered" in duplicate.text

    trimmed_duplicate = client.post(
        "/register/",
        data={"username": "  ada  ", "password": "other-password"},
    )
    assert trimmed_duplicate.status_code == 409
    assert "already registered" in trimmed_duplicate.text

    # Original credentials still work; duplicate attempts did not overwrite them.
    login = client.post(
        "/login/",
        data={"username": "ada", "password": "analytical-engine"},
    )
    assert login.status_code == 302


def test_whitespace_username_registration_does_not_create_user(application):
    from app.models import User

    client = application.test_client()

    response = client.post(
        "/register/",
        data={"username": "   ", "password": "analytical-engine"},
    )
    assert response.status_code in (200, 400)
    with application.app_context():
        assert User.query.count() == 0
