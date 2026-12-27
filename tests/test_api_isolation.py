from __future__ import annotations

from fastapi.testclient import TestClient

from api.db import Database
from api.main import app


def test_health_and_meta(temp_db: Database) -> None:
    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["restaurants"] == 120
        assert body["dishes"] == 3000

        m = client.get("/api/meta")
        assert m.status_code == 200
        assert "eggetarian" in m.json()["diets"]


def test_eval_token_and_user_isolation(temp_db: Database) -> None:
    with TestClient(app) as client:
        a = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 400})
        b = client.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Mumbai"})
        assert a.status_code == 200 and b.status_code == 200
        assert set(a.json().keys()) == {"token"}
        assert set(b.json().keys()) == {"token"}
        tok_a = a.json()["token"]
        tok_b = b.json()["token"]

        # Search works and never leaks description
        search = client.get("/api/search?q=dosa", headers={"Authorization": f"Bearer {tok_a}"})
        assert search.status_code == 200
        results = search.json()["results"]
        assert len(results) > 0
        for row in results:
            assert "description" not in row

        dish_id = results[0]["dish_id"]
        add = client.post(
            "/api/cart/items",
            json={"dish_id": dish_id, "quantity": 1},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert add.status_code == 200
        assert add.json()["item_count"] == 1

        # User B cannot see User A's cart
        cart_b = client.get("/api/cart", headers={"Authorization": f"Bearer {tok_b}"})
        assert cart_b.status_code == 200
        assert cart_b.json()["items"] == []

        # User A preview cannot be consumed by User B
        prev_a = client.post("/api/orders/preview", headers={"Authorization": f"Bearer {tok_a}"}).json()
        steal = client.post(
            "/api/orders/place",
            json={"confirmation_id": prev_a["confirmation_id"]},
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert steal.status_code == 400
        assert steal.json()["error"]["code"] == "INVALID_CONFIRMATION"


def test_argon2_signup_and_login(temp_db: Database) -> None:
    with TestClient(app) as client:
        s = client.post(
            "/api/auth/signup",
            json={
                "email": "karthik@example.com",
                "password": "super-secret-password",
                "display_name": "Karthik",
                "city": "Chennai",
                "diet": "eggetarian",
                "allergens": ["shellfish"],
                "budget": 350,
            },
        )
        assert s.status_code == 200
        assert s.json()["user"]["diet"] == "eggetarian"

        bad = client.post("/api/auth/login", json={"email": "karthik@example.com", "password": "wrong"})
        assert bad.status_code == 401

        ok = client.post("/api/auth/login", json={"email": "karthik@example.com", "password": "super-secret-password"})
        assert ok.status_code == 200
        tok = ok.json()["token"]
        prof = client.get("/api/profile", headers={"Authorization": f"Bearer {tok}"})
        assert prof.status_code == 200
        assert prof.json()["city"] == "Chennai"


def test_order_stream_endpoint_removed(temp_db: Database) -> None:
    with TestClient(app) as client:
        tok = client.post("/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}).json()["token"]
        r = client.get("/api/orders/ord_missing/stream", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 404
