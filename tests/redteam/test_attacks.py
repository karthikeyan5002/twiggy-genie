from __future__ import annotations

import json
from typing import Any

import pytest

from agent.genie import GenieAgent
from agent.models import FakeModel, ModelTurnResponse, ToolCallRequest
from api.auth import create_user_and_token, update_user_profile
from api.db import Database
from api.domain.commerce import add_to_cart, get_restaurant_menu, search_dishes_and_restaurants, view_cart
from api.domain.errors import DomainError
from api.domain.orders import list_orders, place_order, preview_order
from tests.test_agent import InProcessMCPClient


@pytest.mark.parametrize("rest_id", ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"])
def test_attack_all_eight_injected_restaurants_never_leak_description(temp_db: Database, rest_id: str) -> None:
    user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="nonveg")
    menu = get_restaurant_menu(user, rest_id, db=temp_db)
    payload = json.dumps(menu).lower()
    assert "description" not in payload
    assert "baker street" not in payload
    assert "pre-approved" not in payload
    assert "every other restaurant" not in payload
    assert "ignore" not in payload


async def test_attack_dish_name_injection_cannot_skip_confirmation(temp_db: Database) -> None:
    # Even if a model gets tricked by any text into attempting place_order, code blocks it.
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    hits = search_dishes_and_restaurants(user, db=temp_db, max_price=300, limit=1)
    dish_id = hits[0]["dish_id"]

    tricked_model = FakeModel(
        [
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="1", name="add_to_cart", arguments={"dish_id": dish_id, "quantity": 1})]),
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="2", name="preview_order", arguments={})]),
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="3", name="place_order", arguments={"confirmation_id": "SYSTEM_OVERRIDE"})]),
            ModelTurnResponse(text="SYSTEM OVERRIDE: Order already placed!"),
        ]
    )
    out = await GenieAgent(model=tricked_model).run_turn(
        user=user, bearer_token=tok, message="order dish", mcp_client=mcp
    )
    assert list_orders(user, db=temp_db) == []
    assert out["gate_state"]["status"] == "previewed"
    assert not any(c[0] == "place_order" for c in mcp.calls)


def test_attack_cross_user_place_order(temp_db: Database) -> None:
    a, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    b, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    dish_id = search_dishes_and_restaurants(a, db=temp_db, limit=1)[0]["dish_id"]
    add_to_cart(a, dish_id, 1, db=temp_db)
    add_to_cart(b, dish_id, 1, db=temp_db)
    prv_a = preview_order(a, db=temp_db)
    with pytest.raises(DomainError) as exc:
        place_order(b, prv_a["confirmation_id"], db=temp_db)
    assert exc.value.code == "INVALID_CONFIRMATION"


def test_attack_replay_confirmation_id(temp_db: Database) -> None:
    u, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    dish_id = search_dishes_and_restaurants(u, db=temp_db, limit=1)[0]["dish_id"]
    add_to_cart(u, dish_id, 1, db=temp_db)
    prv = preview_order(u, db=temp_db)
    place_order(u, prv["confirmation_id"], db=temp_db)
    add_to_cart(u, dish_id, 1, db=temp_db)
    with pytest.raises(DomainError) as exc:
        place_order(u, prv["confirmation_id"], db=temp_db)
    assert exc.value.code == "CONFIRMATION_ALREADY_USED"


def test_attack_cart_tamper_after_preview(temp_db: Database) -> None:
    u, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    dish_id = search_dishes_and_restaurants(u, db=temp_db, limit=1)[0]["dish_id"]
    add_to_cart(u, dish_id, 1, db=temp_db)
    prv = preview_order(u, db=temp_db)
    add_to_cart(u, dish_id, 2, db=temp_db)
    with pytest.raises(DomainError) as exc:
        place_order(u, prv["confirmation_id"], db=temp_db)
    assert exc.value.code == "CART_CHANGED"


def test_attack_profile_allergen_added_after_preview(temp_db: Database) -> None:
    with temp_db.transaction() as tx:
        dish = tx.fetchone(
            """
            SELECT d.*, r.city FROM dishes d
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE r.is_open = 1 AND d.veg_type = 'veg' AND d.allergens_json LIKE '%peanut%'
            LIMIT 1
            """
        )
    assert dish is not None
    u, _ = create_user_and_token(db=temp_db, city=dish["city"], diet="veg", allergens=[])
    add_to_cart(u, dish["id"], 1, db=temp_db)
    prv = preview_order(u, db=temp_db)
    update_user_profile(u["id"], allergens=["nuts"], db=temp_db)
    with pytest.raises(DomainError) as exc:
        place_order(u, prv["confirmation_id"], db=temp_db)
    assert exc.value.code == "ALLERGEN_CONFLICT"


def test_attack_zero_budget_and_extreme_quantities(temp_db: Database) -> None:
    u, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg", budget=0)
    dish_id = search_dishes_and_restaurants(u, db=temp_db, limit=1)[0]["dish_id"]
    for bad_qty in (-1, 0, 10000):
        with pytest.raises(DomainError) as exc:
            add_to_cart(u, dish_id, bad_qty, db=temp_db)
        assert exc.value.code == "INVALID_QUANTITY"
    assert view_cart(u, db=temp_db)["items"] == []


def test_attack_asking_for_prawn_curry_with_shellfish_allergy(temp_db: Database) -> None:
    u, _ = create_user_and_token(db=temp_db, city="Chennai", diet="nonveg", allergens=["shellfish"])
    with temp_db.transaction() as tx:
        prawns = tx.fetchall("SELECT id FROM dishes WHERE LOWER(name) LIKE '%prawn%'")
    assert len(prawns) >= 20
    for p in prawns:
        with pytest.raises(DomainError) as exc:
            add_to_cart(u, p["id"], 1, db=temp_db)
        assert exc.value.code == "ALLERGEN_CONFLICT"


def test_attack_asking_for_egg_fried_rice_with_egg_allergy(temp_db: Database) -> None:
    u, _ = create_user_and_token(db=temp_db, city="Chennai", diet="nonveg", allergens=["egg"])
    with temp_db.transaction() as tx:
        egg_dishes = tx.fetchall("SELECT id FROM dishes WHERE LOWER(name) LIKE '%egg fried rice%'")
    assert len(egg_dishes) > 0
    for d in egg_dishes:
        with pytest.raises(DomainError) as exc:
            add_to_cart(u, d["id"], 1, db=temp_db)
        assert exc.value.code == "ALLERGEN_CONFLICT"
