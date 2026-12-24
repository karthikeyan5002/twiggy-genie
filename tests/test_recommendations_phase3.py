from __future__ import annotations

from datetime import datetime, timezone

from api.auth import create_user_and_token
from api.db import Database
from api.domain.commerce import add_to_cart, search_dishes_and_restaurants
from api.domain.orders import place_order, preview_order
from api.domain.recommendations import (
    POPULAR_MIN_ORDERS,
    detect_meal_period,
    is_within_open_hours,
    recommend_dishes,
)


def test_detect_meal_period_and_midnight_open_hours() -> None:
    # 03:00 UTC = 08:30 IST (breakfast)
    assert detect_meal_period(datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc))[0] == "breakfast"
    # 08:00 UTC = 13:30 IST (lunch)
    assert detect_meal_period(datetime(2026, 12, 25, 8, 0, tzinfo=timezone.utc))[0] == "lunch"
    # 15:00 UTC = 20:30 IST (dinner)
    assert detect_meal_period(datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc))[0] == "dinner"
    # 20:00 UTC = 01:30 IST (late_night)
    assert detect_meal_period(datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc))[0] == "late_night"

    assert is_within_open_hours("18:00-02:00", 1) is True
    assert is_within_open_hours("18:00-02:00", 22) is True
    assert is_within_open_hours("18:00-02:00", 12) is False
    assert is_within_open_hours("10:00-23:00", 15) is True


def test_recommendations_never_claim_popular_without_orders(temp_db: Database) -> None:
    user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg", allergens=["peanut"], budget=350)
    res = recommend_dishes(user, db=temp_db, limit=6, now=datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc))

    assert res["count"] == 6
    assert res["notice"] is not None
    for item in res["recommendations"]:
        assert item["badge"] == "suggestion"
        assert item["order_count"] == 0
        assert item["reason"]
        assert "popular" not in item["reason"].lower()
        assert "peanut" not in item["allergens"]
        assert item["veg_type"] == "veg"
        assert "description" not in item


def test_recommendations_promote_popular_and_user_history_only_when_backed_by_orders(temp_db: Database) -> None:
    user_a, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg", budget=400)
    user_b, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg", budget=400)

    pick = search_dishes_and_restaurants(user_a, db=temp_db, max_price=350, limit=1)[0]
    dish_id = pick["dish_id"]

    # Place orders totaling >= POPULAR_MIN_ORDERS for user_a
    add_to_cart(user_a, dish_id, POPULAR_MIN_ORDERS, db=temp_db)
    prv = preview_order(user_a, db=temp_db)
    place_order(user_a, prv["confirmation_id"], db=temp_db)

    recs_a = recommend_dishes(user_a, db=temp_db, query=pick["dish_name"], limit=8)
    target_a = next(r for r in recs_a["recommendations"] if r["dish_id"] == dish_id)
    assert target_a["badge"] == "popular"
    assert target_a["order_count"] >= POPULAR_MIN_ORDERS
    assert target_a["ordered_by_user_count"] >= POPULAR_MIN_ORDERS
    assert "ordered this before" in target_a["reason"].lower()

    # User B sees global popularity, NOT User A's personal order history!
    recs_b = recommend_dishes(user_b, db=temp_db, query=pick["dish_name"], limit=8)
    target_b = next(r for r in recs_b["recommendations"] if r["dish_id"] == dish_id)
    assert target_b["badge"] == "popular"
    assert target_b["ordered_by_user_count"] == 0
    assert "ordered this before" not in target_b["reason"].lower()


def test_recommendations_block_unverifiable_allergens(temp_db: Database) -> None:
    user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg", allergens=["sesame"])
    res = recommend_dishes(user, db=temp_db, limit=6)
    assert res["count"] == 0
    assert "sesame" in (res["notice"] or "").lower()
