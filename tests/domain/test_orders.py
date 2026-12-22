from __future__ import annotations

import concurrent.futures
import pytest

from api.auth import create_user_and_token, update_user_profile
from api.db import Database
from api.domain.commerce import add_to_cart, view_cart
from api.domain.errors import DomainError
from api.domain.orders import cancel_order, place_order, preview_order, track_order
from tests.conftest import FakeClock


def _find_dish(db: Database, *, is_open: bool = True, veg_type: str = "veg", allergens_empty: bool = True, min_price: int = 0) -> dict:
    with db.transaction() as tx:
        rows = tx.fetchall(
            """
            SELECT d.*, r.city, r.is_open, r.name AS restaurant_name
            FROM dishes d
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE r.is_open = ? AND d.veg_type = ? AND d.price >= ?
            ORDER BY d.price ASC
            """,
            (1 if is_open else 0, veg_type, min_price),
        )
    for row in rows:
        if allergens_empty and row["allergens_json"] != "[]":
            continue
        return row
    raise AssertionError("No matching dish found in seeded dataset")


def test_preview_then_place_happy_path(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db, veg_type="veg", allergens_empty=True)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg", allergens=["peanut"])

    add_to_cart(user, dish["id"], 2, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)
    assert preview["confirmation_id"].startswith("prv_")
    assert preview["total"] == dish["price"] * 2
    assert preview["delivery_fee"] == 0
    assert preview["tax"] == 0

    order = place_order(user, preview["confirmation_id"], db=temp_db, clock=clock)
    assert order["status"] == "PLACED"
    assert order["total"] == dish["price"] * 2

    # Cart is cleared after placing order
    assert view_cart(user, db=temp_db)["items"] == []


def test_place_order_without_confirmation_id_refused(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    with pytest.raises(DomainError) as exc:
        place_order(user, None, db=temp_db, clock=clock)
    assert exc.value.code == "CONFIRMATION_REQUIRED"


def test_place_order_with_wrong_id_refused(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    with pytest.raises(DomainError) as exc:
        place_order(user, "prv_does_not_exist", db=temp_db, clock=clock)
    assert exc.value.code == "INVALID_CONFIRMATION"


def test_place_order_with_other_users_confirmation_id_refused(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user_a, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    user_b, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user_a, dish["id"], 1, db=temp_db, clock=clock)
    add_to_cart(user_b, dish["id"], 1, db=temp_db, clock=clock)
    preview_a = preview_order(user_a, db=temp_db, clock=clock)

    with pytest.raises(DomainError) as exc:
        place_order(user_b, preview_a["confirmation_id"], db=temp_db, clock=clock)
    assert exc.value.code == "INVALID_CONFIRMATION"


def test_place_order_expired_confirmation_refused(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)

    clock.advance(minutes=11)
    with pytest.raises(DomainError) as exc:
        place_order(user, preview["confirmation_id"], db=temp_db, clock=clock)
    assert exc.value.code == "CONFIRMATION_EXPIRED"


def test_place_order_reused_confirmation_refused(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)
    place_order(user, preview["confirmation_id"], db=temp_db, clock=clock)

    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    with pytest.raises(DomainError) as exc:
        place_order(user, preview["confirmation_id"], db=temp_db, clock=clock)
    assert exc.value.code == "CONFIRMATION_ALREADY_USED"


def test_place_order_after_cart_change_refused(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)

    # Change cart after preview
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    with pytest.raises(DomainError) as exc:
        place_order(user, preview["confirmation_id"], db=temp_db, clock=clock)
    assert exc.value.code == "CART_CHANGED"


def test_place_order_rechecks_profile_changed_after_preview(temp_db: Database, clock: FakeClock) -> None:
    # Find a dish that contains peanut (or dairy)
    with temp_db.transaction() as tx:
        dish = tx.fetchone(
            """
            SELECT d.*, r.city FROM dishes d
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE r.is_open = 1 AND d.veg_type = 'veg' AND d.allergens_json LIKE '%dairy%'
            LIMIT 1
            """
        )
    assert dish is not None
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg", allergens=[])
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)

    # Now user adds dairy allergy AFTER preview
    update_user_profile(user["id"], allergens=["dairy"], db=temp_db)
    with pytest.raises(DomainError) as exc:
        place_order(user, preview["confirmation_id"], db=temp_db, clock=clock)
    assert exc.value.code == "ALLERGEN_CONFLICT"


def test_high_value_order_requires_ack(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db, veg_type="veg", allergens_empty=True, min_price=250)
    qty = (2001 // dish["price"]) + 1
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], qty, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)
    assert preview["total"] > 2000
    assert preview["requires_high_value_ack"] is True

    with pytest.raises(DomainError) as exc:
        place_order(user, preview["confirmation_id"], high_value_ack=False, db=temp_db, clock=clock)
    assert exc.value.code == "HIGH_VALUE_ACK_REQUIRED"

    order = place_order(user, preview["confirmation_id"], high_value_ack=True, db=temp_db, clock=clock)
    assert order["high_value_acked"] is True


def test_concurrent_place_order_exactly_one_wins(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)

    def attempt() -> str:
        try:
            place_order(user, preview["confirmation_id"], db=temp_db, clock=clock)
            return "WIN"
        except DomainError as exc:
            return f"ERR:{exc.code}"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))

    assert results.count("WIN") == 1
    assert len([r for r in results if r.startswith("ERR:")]) == 1


def test_cancel_allowed_before_preparing_and_refused_after(temp_db: Database, clock: FakeClock) -> None:
    dish = _find_dish(temp_db)
    user, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    preview = preview_order(user, db=temp_db, clock=clock)
    order = place_order(user, preview["confirmation_id"], db=temp_db, clock=clock, sim_speed=1.0)

    # At t=3m it is CONFIRMED -> cancellable
    clock.advance(minutes=3)
    tracked = track_order(user, order["order_id"], db=temp_db, clock=clock, sim_speed=1.0)
    assert tracked["status"] == "CONFIRMED"
    cancelled = cancel_order(user, order["order_id"], db=temp_db, clock=clock, sim_speed=1.0)
    assert cancelled["status"] == "CANCELLED"

    # Place a second order and advance past PREPARING (5 min)
    add_to_cart(user, dish["id"], 1, db=temp_db, clock=clock)
    preview2 = preview_order(user, db=temp_db, clock=clock)
    order2 = place_order(user, preview2["confirmation_id"], db=temp_db, clock=clock, sim_speed=1.0)
    clock.advance(minutes=6)
    tracked2 = track_order(user, order2["order_id"], db=temp_db, clock=clock, sim_speed=1.0)
    assert tracked2["status"] == "PREPARING"

    with pytest.raises(DomainError) as exc:
        cancel_order(user, order2["order_id"], db=temp_db, clock=clock, sim_speed=1.0)
    assert exc.value.code == "CANCEL_NOT_ALLOWED"


def test_closed_restaurant_rejected_at_add_to_cart(temp_db: Database, clock: FakeClock) -> None:
    closed_dish = _find_dish(temp_db, is_open=False, veg_type="veg", allergens_empty=True)
    user, _ = create_user_and_token(db=temp_db, city=closed_dish["city"], diet="veg")
    with pytest.raises(DomainError) as exc:
        add_to_cart(user, closed_dish["id"], 1, db=temp_db, clock=clock)
    assert exc.value.code == "RESTAURANT_CLOSED"


def test_two_restaurants_in_cart_rejected(temp_db: Database, clock: FakeClock) -> None:
    with temp_db.transaction() as tx:
        dishes = tx.fetchall(
            """
            SELECT d.*, r.city FROM dishes d
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE r.is_open = 1 AND d.veg_type = 'veg' AND d.allergens_json = '[]'
            ORDER BY r.id, d.id
            """
        )
    d1 = dishes[0]
    d2 = next(d for d in dishes if d["restaurant_id"] != d1["restaurant_id"])
    user, _ = create_user_and_token(db=temp_db, city=d1["city"], diet="veg")
    add_to_cart(user, d1["id"], 1, db=temp_db, clock=clock)
    with pytest.raises(DomainError) as exc:
        add_to_cart(user, d2["id"], 1, db=temp_db, clock=clock)
    assert exc.value.code == "MULTIPLE_RESTAURANTS"
