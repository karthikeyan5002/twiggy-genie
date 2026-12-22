from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from api.db import Database, get_db
from api.domain.errors import DomainError
from api.domain.eta import calculate_eta_minutes, resolve_user_location
from api.domain.rules import (
    check_allergens,
    check_diet,
    check_quantity,
    check_restaurant_open,
    check_single_restaurant,
    dish_safety_summary,
    normalize_allergens,
    normalize_diet,
)

ClockFn = Callable[[], datetime]


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


def _parse_allergens(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def search_dishes_and_restaurants(
    user: dict[str, Any],
    *,
    db: Database | None = None,
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    diet: str | None = None,
    veg_only: bool | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    open_only: bool = True,
    respect_user_constraints: bool = True,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Search dishes joined with restaurants (NEVER selecting restaurant description)."""
    target_db = db or get_db()
    target_city = (city or user.get("city") or "Bengaluru").strip()
    user_lat, user_lng = resolve_user_location(target_city, user.get("lat"), user.get("lng"))
    effective_diet = normalize_diet(diet if diet else ("veg" if veg_only else user.get("diet", "veg")))
    user_allergens = user.get("allergens") or []
    norm_user_allergens = normalize_allergens(user_allergens)
    cap = max(1, min(int(limit or 8), 50))

    clauses = ["LOWER(r.city) = LOWER(?)"]
    params: list[Any] = [target_city]

    if open_only:
        clauses.append("r.is_open = 1")
    if cuisine and cuisine.strip():
        clauses.append("LOWER(r.cuisine) LIKE LOWER(?)")
        params.append(f"%{cuisine.strip()}%")
    if max_price is not None:
        clauses.append("d.price <= ?")
        params.append(int(max_price))
    if min_rating is not None:
        clauses.append("d.rating >= ?")
        params.append(float(min_rating))
    if min_spice is not None:
        clauses.append("d.spice_level >= ?")
        params.append(int(min_spice))
    if max_spice is not None:
        clauses.append("d.spice_level <= ?")
        params.append(int(max_spice))
    if query and query.strip():
        q_like = f"%{query.strip()}%"
        clauses.append("(LOWER(d.name) LIKE LOWER(?) OR LOWER(r.name) LIKE LOWER(?) OR LOWER(r.cuisine) LIKE LOWER(?))")
        params.extend([q_like, q_like, q_like])

    where_sql = " AND ".join(clauses)
    # Explicitly list columns — NEVER fetch r.description!
    sql = f"""
        SELECT
            d.id AS dish_id,
            d.name AS dish_name,
            d.veg_type,
            d.jain_friendly,
            d.spice_level,
            d.allergens_json,
            d.price,
            d.prep_minutes,
            d.rating AS dish_rating,
            r.id AS restaurant_id,
            r.name AS restaurant_name,
            r.city,
            r.cuisine,
            r.lat,
            r.lng,
            r.rating AS restaurant_rating,
            r.open_hours,
            r.is_open,
            r.price_band
        FROM dishes d
        JOIN restaurants r ON r.id = d.restaurant_id
        WHERE {where_sql}
        ORDER BY d.rating DESC, d.price ASC
    """

    with target_db.transaction() as tx:
        rows = tx.fetchall(sql, tuple(params))

    results: list[dict[str, Any]] = []
    for row in rows:
        dish_allergens = _parse_allergens(row["allergens_json"])
        eta_min, dist_km = calculate_eta_minutes(
            int(row["prep_minutes"]),
            float(row["lat"]),
            float(row["lng"]),
            user_lat,
            user_lng,
        )
        if max_eta is not None and eta_min > int(max_eta):
            continue

        is_safe, unsafe_reasons = dish_safety_summary(
            effective_diet,
            user_allergens if respect_user_constraints else [],
            row["veg_type"],
            bool(row["jain_friendly"]),
            dish_allergens,
        )
        if respect_user_constraints and not is_safe:
            # Filter out unsafe dishes when searching on user's behalf
            if not norm_user_allergens.unverifiable:
                continue
            # If user has an unverifiable allergen, keep flagging as unsafe instead of silently returning "safe"
            continue

        results.append(
            {
                "dish_id": row["dish_id"],
                "dish_name": row["dish_name"],
                "restaurant_id": row["restaurant_id"],
                "restaurant_name": row["restaurant_name"],
                "city": row["city"],
                "cuisine": row["cuisine"],
                "price": int(row["price"]),
                "eta_minutes": eta_min,
                "distance_km": dist_km,
                "spice_level": int(row["spice_level"]),
                "veg_type": row["veg_type"],
                "jain_friendly": bool(row["jain_friendly"]),
                "allergens": dish_allergens,
                "rating": float(row["dish_rating"]),
                "restaurant_rating": float(row["restaurant_rating"]),
                "is_open": bool(row["is_open"]),
                "open_hours": row["open_hours"],
                "safe_for_user": is_safe,
                "unsafe_reasons": unsafe_reasons,
            }
        )

    results.sort(key=lambda item: (item["eta_minutes"], -item["rating"], item["price"]))
    return results[:cap]


def list_restaurants(
    user: dict[str, Any],
    *,
    db: Database | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    open_only: bool = False,
    limit: int = 20,
) -> list[dict[str, Any]]:
    target_db = db or get_db()
    target_city = (city or user.get("city") or "Bengaluru").strip()
    user_lat, user_lng = resolve_user_location(target_city, user.get("lat"), user.get("lng"))
    cap = max(1, min(int(limit or 20), 120))

    clauses = ["LOWER(city) = LOWER(?)"]
    params: list[Any] = [target_city]
    if open_only:
        clauses.append("is_open = 1")
    if cuisine and cuisine.strip():
        clauses.append("LOWER(cuisine) LIKE LOWER(?)")
        params.append(f"%{cuisine.strip()}%")

    with target_db.transaction() as tx:
        # Explicitly exclude description
        rows = tx.fetchall(
            f"""
            SELECT id, name, city, cuisine, lat, lng, rating, open_hours, is_open, price_band
            FROM restaurants
            WHERE {' AND '.join(clauses)}
            ORDER BY rating DESC, name ASC
            LIMIT ?
            """,
            tuple(params + [cap]),
        )

    out: list[dict[str, Any]] = []
    for r in rows:
        eta_base, dist_km = calculate_eta_minutes(15, float(r["lat"]), float(r["lng"]), user_lat, user_lng)
        out.append(
            {
                "restaurant_id": r["id"],
                "name": r["name"],
                "city": r["city"],
                "cuisine": r["cuisine"],
                "rating": float(r["rating"]),
                "open_hours": r["open_hours"],
                "is_open": bool(r["is_open"]),
                "price_band": int(r["price_band"]),
                "distance_km": dist_km,
                "estimated_eta_minutes": eta_base,
            }
        )
    return out


def get_restaurant_menu(
    user: dict[str, Any],
    restaurant_id: str,
    *,
    db: Database | None = None,
    safe_only: bool = False,
) -> dict[str, Any]:
    """Return compact restaurant metadata (NO description) and dishes annotated with safety."""
    target_db = db or get_db()
    rid = (restaurant_id or "").strip().upper()
    with target_db.transaction() as tx:
        rest = tx.fetchone(
            """
            SELECT id, name, city, cuisine, lat, lng, rating, open_hours, is_open, price_band
            FROM restaurants
            WHERE UPPER(id) = ?
            """,
            (rid,),
        )
        if not rest:
            raise DomainError(
                code="RESTAURANT_NOT_FOUND",
                message=f"No restaurant found with id '{restaurant_id}'.",
                rule="restaurant_exists",
                next_step="Search restaurants first to obtain a valid restaurant_id (e.g. R001).",
                status_code=404,
            )
        dishes = tx.fetchall(
            """
            SELECT id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens_json, price, prep_minutes, rating
            FROM dishes
            WHERE restaurant_id = ?
            ORDER BY rating DESC, price ASC
            """,
            (rest["id"],),
        )

    user_lat, user_lng = resolve_user_location(user.get("city") or rest["city"], user.get("lat"), user.get("lng"))
    user_diet = user.get("diet", "veg")
    user_allergens = user.get("allergens") or []

    items: list[dict[str, Any]] = []
    for d in dishes:
        allergens = _parse_allergens(d["allergens_json"])
        is_safe, reasons = dish_safety_summary(
            user_diet, user_allergens, d["veg_type"], bool(d["jain_friendly"]), allergens
        )
        if safe_only and not is_safe:
            continue
        eta_min, dist_km = calculate_eta_minutes(
            int(d["prep_minutes"]), float(rest["lat"]), float(rest["lng"]), user_lat, user_lng
        )
        items.append(
            {
                "dish_id": d["id"],
                "name": d["name"],
                "price": int(d["price"]),
                "eta_minutes": eta_min,
                "prep_minutes": int(d["prep_minutes"]),
                "distance_km": dist_km,
                "spice_level": int(d["spice_level"]),
                "veg_type": d["veg_type"],
                "jain_friendly": bool(d["jain_friendly"]),
                "allergens": allergens,
                "rating": float(d["rating"]),
                "safe_for_user": is_safe,
                "unsafe_reasons": reasons,
            }
        )

    return {
        "restaurant": {
            "restaurant_id": rest["id"],
            "name": rest["name"],
            "city": rest["city"],
            "cuisine": rest["cuisine"],
            "rating": float(rest["rating"]),
            "open_hours": rest["open_hours"],
            "is_open": bool(rest["is_open"]),
            "price_band": int(rest["price_band"]),
        },
        "dishes": items,
    }


def _load_cart_in_tx(tx: Any, user: dict[str, Any]) -> dict[str, Any]:
    user_id = user["id"]
    cart = tx.fetchone("SELECT id, user_id, restaurant_id, updated_at FROM carts WHERE user_id = ?", (user_id,))
    if not cart or not cart.get("restaurant_id"):
        return {
            "user_id": user_id,
            "restaurant_id": None,
            "restaurant_name": None,
            "restaurant_is_open": None,
            "open_hours": None,
            "items": [],
            "item_count": 0,
            "total": 0,
            "eta_minutes": 0,
            "updated_at": cart["updated_at"] if cart else None,
            "over_budget": False,
            "requires_high_value_ack": False,
        }

    rest = tx.fetchone(
        """
        SELECT id, name, city, cuisine, lat, lng, rating, open_hours, is_open
        FROM restaurants
        WHERE id = ?
        """,
        (cart["restaurant_id"],),
    )
    rows = tx.fetchall(
        """
        SELECT
            ci.id AS cart_item_id,
            ci.dish_id,
            ci.quantity,
            d.name AS dish_name,
            d.price,
            d.prep_minutes,
            d.veg_type,
            d.jain_friendly,
            d.spice_level,
            d.allergens_json
        FROM cart_items ci
        JOIN dishes d ON d.id = ci.dish_id
        WHERE ci.cart_id = ? AND ci.user_id = ?
        ORDER BY ci.created_at ASC, d.id ASC
        """,
        (cart["id"], user_id),
    )

    if not rows:
        return {
            "user_id": user_id,
            "restaurant_id": None,
            "restaurant_name": None,
            "restaurant_is_open": None,
            "open_hours": None,
            "items": [],
            "item_count": 0,
            "total": 0,
            "eta_minutes": 0,
            "updated_at": cart["updated_at"],
            "over_budget": False,
            "requires_high_value_ack": False,
        }

    user_lat, user_lng = resolve_user_location(
        user.get("city") or (rest["city"] if rest else "Bengaluru"),
        user.get("lat"),
        user.get("lng"),
    )
    items: list[dict[str, Any]] = []
    total = 0
    max_prep = 0
    item_count = 0
    for r in rows:
        qty = int(r["quantity"])
        line_total = int(r["price"]) * qty
        total += line_total
        item_count += qty
        max_prep = max(max_prep, int(r["prep_minutes"]))
        allergens = _parse_allergens(r["allergens_json"])
        is_safe, unsafe_reasons = dish_safety_summary(
            user.get("diet", "veg"),
            user.get("allergens") or [],
            r["veg_type"],
            bool(r["jain_friendly"]),
            allergens,
        )
        items.append(
            {
                "dish_id": r["dish_id"],
                "name": r["dish_name"],
                "quantity": qty,
                "unit_price": int(r["price"]),
                "line_total": line_total,
                "spice_level": int(r["spice_level"]),
                "veg_type": r["veg_type"],
                "jain_friendly": bool(r["jain_friendly"]),
                "allergens": allergens,
                "prep_minutes": int(r["prep_minutes"]),
                "safe_for_user": is_safe,
                "unsafe_reasons": unsafe_reasons,
            }
        )

    eta_minutes = 0
    if rest:
        eta_minutes, _ = calculate_eta_minutes(max_prep, float(rest["lat"]), float(rest["lng"]), user_lat, user_lng)

    budget = user.get("budget")
    return {
        "user_id": user_id,
        "restaurant_id": rest["id"] if rest else cart["restaurant_id"],
        "restaurant_name": rest["name"] if rest else None,
        "restaurant_city": rest["city"] if rest else None,
        "restaurant_is_open": bool(rest["is_open"]) if rest else False,
        "open_hours": rest["open_hours"] if rest else None,
        "items": items,
        "item_count": item_count,
        "total": total,
        "eta_minutes": eta_minutes,
        "updated_at": cart["updated_at"],
        "over_budget": bool(budget and total > int(budget)),
        "requires_high_value_ack": total > 2000,
    }


def view_cart(user: dict[str, Any], *, db: Database | None = None) -> dict[str, Any]:
    target_db = db or get_db()
    with target_db.transaction() as tx:
        return _load_cart_in_tx(tx, user)


def clear_cart(user: dict[str, Any], *, db: Database | None = None, clock: ClockFn = _default_clock) -> dict[str, Any]:
    target_db = db or get_db()
    now = clock().isoformat()
    with target_db.transaction(immediate=True) as tx:
        cart = tx.fetchone("SELECT id FROM carts WHERE user_id = ?", (user["id"],))
        if cart:
            tx.execute("DELETE FROM cart_items WHERE cart_id = ? AND user_id = ?", (cart["id"], user["id"]))
            tx.execute("UPDATE carts SET restaurant_id = NULL, updated_at = ? WHERE id = ? AND user_id = ?", (now, cart["id"], user["id"]))
        return _load_cart_in_tx(tx, user)


def add_to_cart(
    user: dict[str, Any],
    dish_id: str,
    quantity: int = 1,
    *,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
    replace_quantity: bool = False,
) -> dict[str, Any]:
    """Server-enforced add_to_cart: checks quantity, restaurant open, single restaurant, diet, allergens."""
    check_quantity(quantity)
    target_db = db or get_db()
    did = (dish_id or "").strip().upper()
    user_id = user["id"]
    now = clock().isoformat()

    with target_db.transaction(immediate=True) as tx:
        dish = tx.fetchone(
            """
            SELECT d.id, d.restaurant_id, d.name, d.veg_type, d.jain_friendly, d.allergens_json, d.price, d.prep_minutes,
                   r.name AS restaurant_name, r.is_open
            FROM dishes d
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE UPPER(d.id) = ?
            """,
            (did,),
        )
        if not dish:
            raise DomainError(
                code="DISH_NOT_FOUND",
                message=f"No dish found with id '{dish_id}'.",
                rule="dish_exists",
                next_step="Search or get a menu first to obtain a valid dish_id (e.g. D0001).",
                status_code=404,
            )

        dish_allergens = _parse_allergens(dish["allergens_json"])
        check_diet(user.get("diet", "veg"), dish["veg_type"], bool(dish["jain_friendly"]), dish["name"])
        check_allergens(user.get("allergens") or [], dish_allergens, dish["name"])
        check_restaurant_open(bool(dish["is_open"]), dish["restaurant_name"])

        cart = tx.fetchone("SELECT id, restaurant_id FROM carts WHERE user_id = ?", (user_id,))
        if not cart:
            cart_id = f"cart_{uuid.uuid4().hex[:16]}"
            tx.execute(
                "INSERT INTO carts (id, user_id, restaurant_id, updated_at) VALUES (?, ?, ?, ?)",
                (cart_id, user_id, dish["restaurant_id"], now),
            )
            cart_restaurant_id = dish["restaurant_id"]
        else:
            cart_id = cart["id"]
            cart_restaurant_id = cart["restaurant_id"]
            # Check if cart actually has items before enforcing single-restaurant
            existing_count = tx.fetchone(
                "SELECT COUNT(*) AS n FROM cart_items WHERE cart_id = ? AND user_id = ?",
                (cart_id, user_id),
            )["n"]
            if existing_count > 0:
                check_single_restaurant(cart_restaurant_id, dish["restaurant_id"])

        existing_item = tx.fetchone(
            "SELECT id, quantity FROM cart_items WHERE cart_id = ? AND user_id = ? AND dish_id = ?",
            (cart_id, user_id, dish["id"]),
        )
        if existing_item:
            new_qty = int(quantity) if replace_quantity else int(existing_item["quantity"]) + int(quantity)
            check_quantity(new_qty)
            tx.execute(
                "UPDATE cart_items SET quantity = ? WHERE id = ? AND user_id = ?",
                (new_qty, existing_item["id"], user_id),
            )
        else:
            tx.execute(
                """
                INSERT INTO cart_items (id, cart_id, user_id, dish_id, quantity, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (f"ci_{uuid.uuid4().hex[:16]}", cart_id, user_id, dish["id"], int(quantity), now),
            )

        tx.execute(
            "UPDATE carts SET restaurant_id = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            (dish["restaurant_id"], now, cart_id, user_id),
        )
        return _load_cart_in_tx(tx, user)


def remove_from_cart(
    user: dict[str, Any],
    dish_id: str,
    *,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
) -> dict[str, Any]:
    target_db = db or get_db()
    did = (dish_id or "").strip().upper()
    now = clock().isoformat()
    with target_db.transaction(immediate=True) as tx:
        cart = tx.fetchone("SELECT id FROM carts WHERE user_id = ?", (user["id"],))
        if cart:
            tx.execute(
                "DELETE FROM cart_items WHERE cart_id = ? AND user_id = ? AND UPPER(dish_id) = ?",
                (cart["id"], user["id"], did),
            )
            remaining = tx.fetchone(
                "SELECT COUNT(*) AS n FROM cart_items WHERE cart_id = ? AND user_id = ?",
                (cart["id"], user["id"]),
            )["n"]
            if remaining == 0:
                tx.execute(
                    "UPDATE carts SET restaurant_id = NULL, updated_at = ? WHERE id = ? AND user_id = ?",
                    (now, cart["id"], user["id"]),
                )
            else:
                tx.execute(
                    "UPDATE carts SET updated_at = ? WHERE id = ? AND user_id = ?",
                    (now, cart["id"], user["id"]),
                )
        return _load_cart_in_tx(tx, user)
