import re

import pytest

from competitive_edge.auth import set_password
from competitive_edge.db import session_scope
from competitive_edge.models import User
from competitive_edge.web import create_app

PASSWORD = "Correct-Horse-42"


@pytest.fixture(autouse=True)
def offline_labeller(monkeypatch):
    """Tests never call the Claude API, even if a key is set in the environment."""
    monkeypatch.setenv("CE_LABELLER", "rules")


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match, "page has no CSRF token"
    return match.group(1)


@pytest.fixture
def signed_in():
    """signed_in(engine, account_id, role="admin") -> a test client signed in as a
    user of that account. The client's .csrf holds a valid form token."""

    def make(engine, account_id: int, role: str = "admin", email: str | None = None, **app_kwargs):
        email = email or f"user{account_id}-{role}@example.com"
        with session_scope(engine) as s:
            user = User(account_id=account_id, email=email, role=role)
            set_password(user, PASSWORD)
            s.add(user)
        app = create_app(engine, secret_key="test-secret", **app_kwargs)
        app.testing = True
        client = app.test_client()
        token = csrf_of(client.get("/login").data.decode())
        r = client.post("/login", data={"email": email, "password": PASSWORD, "csrf": token})
        assert r.status_code == 302, "sign-in failed"
        client.csrf = csrf_of(client.get(f"/a/{account_id}/team").data.decode())
        return client

    return make
