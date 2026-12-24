from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from api.db import Database, get_db
from api.domain.eta import calculate_eta_minutes, resolve_user_location
from api.domain.rules import dish_safety_summary, normalize_allergens, normalize_diet

# Evidence threshold: a dish is only labeled "popular" when real DB orders support it.
POPULAR_MIN_ORDERS: int = 2

# IST offset for local meal-period detection when given a UTC clock.
IST = timezone(timedelta(hours=5, minutes=30))

MEAL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "breakfast": ("dosa", "idli", "paratha", "poha", "upma", "uttapam", "vada", "coffee", "chai", "tea", "sandwich", "omelette"),
    "lunch": ("biryani", "thali", "pulao", "rice", "dal", "curry", "bowl", "roti", "meal", "rajma", "chole", "paneer"),
    "snack": ("chaat", "samosa", "momo", "roll", "burger", "fries", "pakora", "sandwich", "brownie", "cake", "dessert", "gulab", "tea", "coffee"),
    "dinner": ("biryani", "paneer", "masala", "curry", "tikka", "kebab", "noodles", "fried rice", "pasta", "pizza", "dal", "naan", "parotta"),
    "late_night": ("biryani", "roll", "burger", "noodles", "fried rice", "pizza", "dosa", "paratha", "brownie", "cake", "dessert"),
}


def detect_meal_period(now: datetime | None = None) -> tuple[str, int]:
    """Return (meal_period, local_hour_ist)."""
    ts = now or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    hour = ts.astimezone(IST).hour
    if 5 <= hour < 11:
        return "breakfast", hour
    if 11 <= hour < 16:
        return "lunch", hour
    if 16 <= hour < 19:
        return "snack", hour
    if 19 <= hour < 23:
        return "dinner", hour
    return "late_night", hour


def is_within_open_hours(open_hours: str | None, local_hour: int) -> bool | None:
    """Advisory open-hours check handling midnight wrap-around (e.g. '18:00-02:00').

    Never overrides the authoritative `is_open` flag; used only for recommendation
    scoring and human-readable reasons.
    """
    if not open_hours or "-" not in open_hours:
        return None
    parts = open_hours.strip().split("-", 1)
    try:
        start_h = int(parts[0].strip().split(":")[0])
        end_h = int(parts[1].strip().split(":")[0])
    except (ValueError, IndexError):
        return None
    if start_h == end_h:
        return True
    if start_h < end_h:
        return start_h <= local_hour < end_h
    # Wraps across midnight (e.g. 18 -> 2)
    return local_hour >= start_h or local_hour < end_h


def _load_order_signals(db: Database, user_id: str) -> tuple[Counter[str], Counter[str], Counter[str]]:
    """Return (global_dish_counts, user_dish_counts, user_cuisine_counts) from real placed orders."""
    global_dishes: Counter[str] = Counter()
    user_dishes: Counter[str] = Counter()
    user_cuisines: Counter[str] = Counter()

    with db.transaction() as tx:
        rows = tx.fetchall(
            """
            SELECT o.user_id, o.items_snapshot_json, r.cuisine
            FROM orders o
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.cancelled_at IS NULL
            """
        )

    for row in rows:
        try:
            items = json.loads(row["items_snapshot_json"])
        except (TypeError, ValueError):
            continue
        for it in items:
            did = it.get("dish_id")
            if not did:
                continue
            qty = max(1, int(it.get("quantity") or 1))
            global_dishes[did] += qty
            if row["user_id"] == user_id:
                user_dishes[did] += qty
                if row.get("cuisine"):
                    user_cuisines[str(row["cuisine"]).lower()] += qty

    return global_dishes, user_dishes, user_cuisines


def _build_reason(
    *,
    badge: str,
    global_count: int,
    user_count: int,
    cuisine_repeat: bool,
    price: int,
    budget: int | None,
    eta_minutes: int,
    meal_period: str,
    meal_match: bool,
    hours_match: bool | None,
    diet: str,
) -> str:
    bits: list[str] = []
    if user_count > 0:
        bits.append("You ordered this before")
    elif badge == "popular":
        bits.append(f"Popular ({global_count} orders)")
    elif cuisine_repeat:
        bits.append("Matches a cuisine you ordered before")
    else:
        bits.append(f"Fits your {diet} profile")

    if budget and budget > 0 and price <= budget:
        bits.append(f"₹{price} within your ₹{budget} budget")
    else:
        bits.append(f"₹{price}")

    bits.append(f"~{eta_minutes} min")

    if meal_match:
        bits.append(f"good for {meal_period.replace('_', ' ')}")
    elif hours_match is True:
        bits.append("listed open now")

    return "; ".join(bits[:1]) + (" — " + ", ".join(bits[1:]) if len(bits) > 1 else "") + "."


def recommend_dishes(
    user: dict[str, Any],
    *,
    db: Database | None = None,
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    max_price: int | None = None,
    max_eta: int | None = None,
    limit: int = 8,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Recommend safe orderable dishes using distance, hours, diet, budget, history, and time of day.

    Never labels a dish "popular" unless real non-cancelled orders in the DB meet POPULAR_MIN_ORDERS.
    """
    target_db = db or get_db()
    target_city = (city or user.get("city") or "Bengaluru").strip()
    user_lat, user_lng = resolve_user_location(target_city, user.get("lat"), user.get("lng"))
    effective_diet = normalize_diet(user.get("diet", "veg"))
    user_allergens = user.get("allergens") or []
    norm_allergens = normalize_allergens(user_allergens)
    budget = max_price if max_price is not None else user.get("budget")
    cap = max(1, min(int(limit or 8), 20))
    meal_period, local_hour = detect_meal_period(now)
    meal_kws = MEAL_KEYWORDS[meal_period]

    # If the user has an unverifiable allergen (e.g. sesame), never assume any dish is safe.
    if norm_allergens.unverifiable:
        unknown = ", ".join(sorted(norm_allergens.unverifiable))
        return {
            "meal_period": meal_period,
            "local_hour_ist": local_hour,
            "city": target_city,
            "popular_threshold": POPULAR_MIN_ORDERS,
            "count": 0,
            "notice": (
                f"Cannot safely recommend dishes for untracked allergen(s): {unknown}. "
                "The menu dataset tracks only dairy, gluten, soy, peanut, tree_nut, egg, and shellfish."
            ),
            "recommendations": [],
        }

    global_dishes, user_dishes, user_cuisines = _load_order_signals(target_db, user["id"])

    clauses = ["LOWER(r.city) = LOWER(?)", "r.is_open = 1"]
    params: list[Any] = [target_city]
    if cuisine and cuisine.strip():
        clauses.append("LOWER(r.cuisine) LIKE LOWER(?)")
        params.append(f"%{cuisine.strip()}%")
    if query and query.strip():
        q_like = f"%{query.strip()}%"
        clauses.append("(LOWER(d.name) LIKE LOWER(?) OR LOWER(r.cuisine) LIKE LOWER(?))")
        params.extend([q_like, q_like])
    if max_price is not None:
        clauses.append("d.price <= ?")
        params.append(int(max_price))

    # Explicitly list columns — NEVER select r.description!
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
            r.is_open
        FROM dishes d
        JOIN restaurants r ON r.id = d.restaurant_id
        WHERE {' AND '.join(clauses)}
    """

    with target_db.transaction() as tx:
        rows = tx.fetchall(sql, tuple(params))

    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        try:
            dish_allergens = json.loads(row["allergens_json"])
        except (TypeError, ValueError):
            dish_allergens = []

        is_safe, _ = dish_safety_summary(
            effective_diet,
            user_allergens,
            row["veg_type"],
            bool(row["jain_friendly"]),
            dish_allergens,
        )
        if not is_safe:
            continue

        eta_min, dist_km = calculate_eta_minutes(
            int(row["prep_minutes"]),
            float(row["lat"]),
            float(row["lng"]),
            user_lat,
            user_lng,
        )
        if max_eta is not None and eta_min > int(max_eta):
            continue

        price = int(row["price"])
        name_low = row["dish_name"].lower()
        cuisine_low = str(row["cuisine"]).lower()
        global_cnt = int(global_dishes.get(row["dish_id"], 0))
        user_cnt = int(user_dishes.get(row["dish_id"], 0))
        cuisine_repeat = user_cuisines.get(cuisine_low, 0) > 0
        meal_match = any(kw in name_low for kw in meal_kws)
        hours_match = is_within_open_hours(row["open_hours"], local_hour)
        badge = "popular" if global_cnt >= POPULAR_MIN_ORDERS else "suggestion"

        # Transparent deterministic scoring
        score = float(row["dish_rating"]) * 2.0
        score += max(0.0, (45.0 - eta_min) / 10.0)
        score += max(0.0, (12.0 - dist_km) / 6.0)
        if budget and budget > 0:
            if price <= budget:
                score += 2.5
            else:
                score -= min(4.0, (price - budget) / 100.0)
        if user_cnt > 0:
            score += min(4.0, 2.5 + 0.5 * user_cnt)
        elif cuisine_repeat:
            score += 1.2
        if badge == "popular":
            score += min(3.0, 1.0 + 0.4 * global_cnt)
        if meal_match:
            score += 1.8
        if hours_match is True:
            score += 0.8
        elif hours_match is False:
            score -= 0.8

        reason = _build_reason(
            badge=badge,
            global_count=global_cnt,
            user_count=user_cnt,
            cuisine_repeat=cuisine_repeat,
            price=price,
            budget=budget,
            eta_minutes=eta_min,
            meal_period=meal_period,
            meal_match=meal_match,
            hours_match=hours_match,
            diet=effective_diet,
        )

        item = {
            "dish_id": row["dish_id"],
            "dish_name": row["dish_name"],
            "restaurant_id": row["restaurant_id"],
            "restaurant_name": row["restaurant_name"],
            "city": row["city"],
            "cuisine": row["cuisine"],
            "price": price,
            "eta_minutes": eta_min,
            "distance_km": dist_km,
            "spice_level": int(row["spice_level"]),
            "veg_type": row["veg_type"],
            "jain_friendly": bool(row["jain_friendly"]),
            "allergens": dish_allergens,
            "rating": float(row["dish_rating"]),
            "open_hours": row["open_hours"],
            "hours_match_now": hours_match,
            "orderable": True,
            "source": "demo_catalog",
            "badge": badge,
            "order_count": global_cnt,
            "ordered_by_user_count": user_cnt,
            "reason": reason,
            "score": round(score, 2),
        }
        scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["eta_minutes"], pair[1]["price"]))
    picks = [item for _, item in scored[:cap]]

    return {
        "meal_period": meal_period,
        "local_hour_ist": local_hour,
        "city": target_city,
        "popular_threshold": POPULAR_MIN_ORDERS,
        "count": len(picks),
        "notice": (
            "No dishes have enough order history yet to be marked 'popular'; showing suggestions."
            if picks and all(p["badge"] == "suggestion" for p in picks)
            else None
        ),
        "recommendations": picks,
    }
