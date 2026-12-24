from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from api.auth import (
    create_user_and_token,
    reset_rate_limits,
    resolve_bearer_token,
    revoke_bearer_token,
    utc_now,
)
from api.config import get_settings
from api.db import Database
from api.domain.errors import DomainError
from api.main import app
from api.seed import seed_demo_accounts


@pytest.fixture(autouse=True)
def _clean_limits() -> None:
    reset_rate_limits()
    yield
    reset_rate_limits()


def test_logout_revokes_token_immediately(temp_db: Database) -> None:
    with TestClient(app) as client:
        s = client.post(
            "/api/auth/signup",
            json={
                "email": "logout@example.com",
                "password": "strong-password-123",
                "display_name": "Logout Tester",
                "city": "Bengaluru",
                "diet": "veg",
            },
        )
        assert s.status_code == 200
        tok = s.json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}

        assert client.get("/api/profile", headers=headers).status_code == 200

        out = client.post("/api/auth/logout", headers=headers)
        assert out.status_code == 200
        assert out.json()["revoked"] is True

        # Same token must now be rejected with 401
        after = client.get("/api/profile", headers=headers)
        assert after.status_code == 401
        assert after.json()["error"]["code"] == "UNAUTHORIZED"


def test_expired_token_is_rejected_and_cleaned_up(temp_db: Database) -> None:
    past = (utc_now() - timedelta(minutes=5)).isoformat()
    _, tok = create_user_and_token(
        db=temp_db,
        email="expired@example.com",
        password="strong-password-123",
        city="Pune",
        expires_at=past,
    )
    with pytest.raises(DomainError) as exc:
        resolve_bearer_token(tok, db=temp_db)
    assert exc.value.code == "TOKEN_EXPIRED"
    assert exc.value.status_code == 401

    # Expired row is deleted on sight
    with temp_db.transaction() as tx:
        remaining = tx.fetchone("SELECT COUNT(*) AS n FROM tokens")["n"]
    assert remaining == 0


def test_user_cannot_revoke_another_users_token(temp_db: Database) -> None:
    user_a, tok_a = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    user_b, _ = create_user_and_token(db=temp_db, city="Mumbai", diet="nonveg")

    assert revoke_bearer_token(tok_a, user_id=user_b["id"], db=temp_db) is False
    # Token A must still resolve to User A
    assert resolve_bearer_token(tok_a, db=temp_db)["id"] == user_a["id"]


def test_login_and_signup_are_rate_limited(temp_db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_RATE_LIMIT", "3")
    get_settings.cache_clear()
    try:
        with TestClient(app) as client:
            for _ in range(3):
                r = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
                assert r.status_code == 401
            blocked = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
            assert blocked.status_code == 429
            assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    finally:
        monkeypatch.delenv("AUTH_RATE_LIMIT", raising=False)
        get_settings.cache_clear()


def test_profile_accepts_and_validates_coordinates(temp_db: Database) -> None:
    with TestClient(app) as client:
        tok = client.post("/api/eval/token", json={"city": "Bengaluru", "diet": "veg"}).json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}

        ok = client.patch(
            "/api/profile",
            json={"lat": 12.9352, "lng": 77.6245, "address": "Koramangala 4th Block"},
            headers=headers,
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["lat"] == pytest.approx(12.9352)
        assert body["lng"] == pytest.approx(77.6245)

        bad_lat = client.patch("/api/profile", json={"lat": 120.0, "lng": 77.6}, headers=headers)
        assert bad_lat.status_code == 422

        half_coords = client.patch("/api/profile", json={"lat": 12.9}, headers=headers)
        assert half_coords.status_code == 422


def test_seed_demo_accounts_is_idempotent_and_uses_argon2(temp_db: Database) -> None:
    first, gen1 = seed_demo_accounts(temp_db, password="env-supplied-demo-pass")
    assert gen1 is False
    assert [r["status"] for r in first] == ["created", "created"]

    second, _ = seed_demo_accounts(temp_db, password="env-supplied-demo-pass")
    assert [r["status"] for r in second] == ["exists", "exists"]

    with temp_db.transaction() as tx:
        row = tx.fetchone("SELECT password_hash FROM users WHERE email = ?", ("veg.demo@twiggy.local",))
    assert row is not None
    assert row["password_hash"].startswith("$argon2")
