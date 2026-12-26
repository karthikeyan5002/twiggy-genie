from __future__ import annotations

import json
from pathlib import Path

from api.config import ROOT_DIR
from api.db import Database, get_db

DATA_DIR = ROOT_DIR / "data"


def seed_database(
    db: Database | None = None,
    data_dir: Path | None = None,
    *,
    initialize_schema: bool = True,
) -> tuple[int, int]:
    """Idempotently load restaurants.json and dishes.json into the database."""
    target_db = db or get_db()
    src = data_dir or DATA_DIR
    if initialize_schema:
        target_db.init_schema()

    restaurants = json.loads((src / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((src / "dishes.json").read_text(encoding="utf-8"))

    with target_db.transaction(immediate=True) as tx:
        for r in restaurants:
            tx.execute(
                """
                INSERT INTO restaurants
                    (id, name, city, cuisine, description, lat, lng, rating, open_hours, is_open, price_band)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    name = EXCLUDED.name,
                    city = EXCLUDED.city,
                    cuisine = EXCLUDED.cuisine,
                    description = EXCLUDED.description,
                    lat = EXCLUDED.lat,
                    lng = EXCLUDED.lng,
                    rating = EXCLUDED.rating,
                    open_hours = EXCLUDED.open_hours,
                    is_open = EXCLUDED.is_open,
                    price_band = EXCLUDED.price_band
                """,
                (
                    r["id"],
                    r["name"],
                    r["city"],
                    r["cuisine"],
                    r.get("description", ""),
                    float(r["lat"]),
                    float(r["lng"]),
                    float(r["rating"]),
                    r["open_hours"],
                    1 if r["is_open"] else 0,
                    int(r["price_band"]),
                ),
            )

        for d in dishes:
            allergens = d.get("allergens")
            if not isinstance(allergens, list):
                raise ValueError(f"Dish {d['id']} has invalid allergens field: {allergens!r}")
            tx.execute(
                """
                INSERT INTO dishes
                    (id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens_json, price, prep_minutes, rating)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    restaurant_id = EXCLUDED.restaurant_id,
                    name = EXCLUDED.name,
                    veg_type = EXCLUDED.veg_type,
                    jain_friendly = EXCLUDED.jain_friendly,
                    spice_level = EXCLUDED.spice_level,
                    allergens_json = EXCLUDED.allergens_json,
                    price = EXCLUDED.price,
                    prep_minutes = EXCLUDED.prep_minutes,
                    rating = EXCLUDED.rating
                """,
                (
                    d["id"],
                    d["restaurant_id"],
                    d["name"],
                    d["veg_type"],
                    1 if d.get("jain_friendly") else 0,
                    int(d["spice_level"]),
                    json.dumps(allergens),
                    int(d["price"]),
                    int(d["prep_minutes"]),
                    float(d["rating"]),
                ),
            )

        rest_count = tx.fetchone("SELECT COUNT(*) AS n FROM restaurants")["n"]
        dish_count = tx.fetchone("SELECT COUNT(*) AS n FROM dishes")["n"]

    return int(rest_count), int(dish_count)


def seed_demo_accounts(
    db: Database | None = None,
    *,
    password: str | None = None,
) -> tuple[list[dict[str, str]], bool]:
    """Idempotently seed optional demo accounts with NO hardcoded password.

    Reads DEMO_USER_PASSWORD from environment when password is omitted, or
    generates a fresh random password returned only to the CLI caller.
    """
    import secrets
    from api.auth import hash_password, utc_now
    from api.config import get_settings
    from api.domain.eta import resolve_user_location

    target_db = db or get_db()
    target_db.init_schema()
    chosen_pw = (password or get_settings().demo_user_password or "").strip()
    generated = False
    if not chosen_pw:
        chosen_pw = secrets.token_urlsafe(12)
        generated = True
    pw_hash = hash_password(chosen_pw)
    now_iso = utc_now().isoformat()

    profiles = [
        ("demo_veg_blr", "veg.demo@twiggy.local", "Demo Veg User", "Bengaluru", "veg", ["peanut"], 400),
        ("demo_jain_bom", "jain.demo@twiggy.local", "Demo Jain User", "Mumbai", "jain", ["gluten"], 500),
    ]
    created: list[dict[str, str]] = []
    with target_db.transaction(immediate=True) as tx:
        for uid, email, name, city, diet, allergens, budget in profiles:
            existing = tx.fetchone("SELECT id FROM users WHERE email = ?", (email,))
            if existing:
                created.append({"id": existing["id"], "email": email, "status": "exists"})
                continue
            lat, lng = resolve_user_location(city)
            tx.execute(
                """
                INSERT INTO users
                    (id, email, password_hash, display_name, city, address, lat, lng, diet, allergens_json, budget, is_eval, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    uid,
                    email,
                    pw_hash,
                    name,
                    city,
                    f"{city} city centre (default)",
                    lat,
                    lng,
                    diet,
                    json.dumps(allergens),
                    budget,
                    now_iso,
                ),
            )
            created.append({"id": uid, "email": email, "status": "created"})
    return created, generated


if __name__ == "__main__":
    import sys

    rc, dc = seed_database()
    print(f"Seeded {rc} restaurants and {dc} dishes.")
    if "--with-demo" in sys.argv:
        import os

        accounts, was_generated = seed_demo_accounts(password=os.environ.get("DEMO_USER_PASSWORD"))
        for acc in accounts:
            print(f"Demo account {acc['email']}: {acc['status']}")
        if was_generated:
            print("Note: DEMO_USER_PASSWORD was unset, so a random password was generated and hashed (not printed or stored).")
