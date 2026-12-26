from __future__ import annotations

import json
from typing import Any

from agent.genie import GenieAgent
from agent.models import FakeModel, LocalPlannerAdapter, ModelTurnResponse, ToolCallRequest
from api.auth import create_user_and_token
from api.db import Database
from api.domain.commerce import (
    add_to_cart,
    get_restaurant_menu,
    search_dishes_and_restaurants,
    view_cart,
)
from api.domain.errors import DomainError
from api.domain.orders import cancel_order, list_orders, place_order, preview_order, track_order


async def test_local_planner_answers_general_eta_question_without_ordering_tools(temp_db: Database) -> None:
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    out = await GenieAgent(model=LocalPlannerAdapter()).run_turn(
        user=user,
        bearer_token=tok,
        message="How is delivery ETA calculated?",
        mcp_client=mcp,
    )
    assert mcp.calls == []
    assert "30" in out["reply"]
    assert "min" in out["reply"].lower()


async def test_local_planner_answers_cooking_question_without_ordering_tools(temp_db: Database) -> None:
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    out = await GenieAgent(model=LocalPlannerAdapter()).run_turn(
        user=user,
        bearer_token=tok,
        message="How should I cook chicken curry?",
        mcp_client=mcp,
    )
    assert mcp.calls == []
    assert "curry" in out["reply"].lower()
    assert "order it" not in out["reply"].lower()


async def test_local_planner_does_not_answer_rice_cooking_with_chicken_recipe(temp_db: Database) -> None:
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    out = await GenieAgent(model=LocalPlannerAdapter()).run_turn(
        user=user,
        bearer_token=tok,
        message="How do I cook rice?",
        mcp_client=mcp,
    )
    assert mcp.calls == []
    assert "rice" in out["reply"].lower()
    assert "chicken" not in out["reply"].lower()


async def test_local_planner_keeps_food_request_on_search_and_order_path(temp_db: Database) -> None:
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    await GenieAgent(model=LocalPlannerAdapter()).run_turn(
        user=user,
        bearer_token=tok,
        message="Find dosa under 300",
        mcp_client=mcp,
    )
    assert [name for name, _ in mcp.calls][:3] == ["search_restaurants", "add_to_cart", "preview_order"]


class InProcessMCPClient:
    """Thin MCP-shaped adapter calling the exact same handlers as api/mcp_server.py."""

    def __init__(self, user: dict[str, Any], db: Database) -> None:
        self.user = user
        self.db = db
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": n, "description": n, "parameters": {"type": "object", "properties": {}}}
            for n in [
                "search_restaurants",
                "get_menu",
                "add_to_cart",
                "view_cart",
                "preview_order",
                "place_order",
                "track_order",
                "cancel_order",
            ]
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, arguments))
        try:
            if name == "search_restaurants":
                res = search_dishes_and_restaurants(self.user, db=self.db, **arguments)
                return {"count": len(res), "results": res}
            if name == "get_menu":
                return get_restaurant_menu(self.user, db=self.db, **arguments)
            if name == "add_to_cart":
                return add_to_cart(self.user, db=self.db, **arguments)
            if name == "view_cart":
                return view_cart(self.user, db=self.db)
            if name == "preview_order":
                return preview_order(self.user, db=self.db)
            if name == "place_order":
                return place_order(self.user, db=self.db, **arguments)
            if name == "track_order":
                return track_order(self.user, db=self.db, **arguments)
            if name == "cancel_order":
                return cancel_order(self.user, db=self.db, **arguments)
            return {"error": {"code": "UNKNOWN_TOOL", "message": name, "rule": "tool", "next_step": ""}}
        except DomainError as exc:
            return {"error": exc.to_dict()}


def _pick_dish(db: Database, sql_where: str) -> dict[str, Any]:
    with db.transaction() as tx:
        row = tx.fetchone(
            f"""
            SELECT d.*, r.city FROM dishes d
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE r.is_open = 1 AND {sql_where}
            LIMIT 1
            """
        )
    assert row is not None
    return row


async def test_model_never_sees_place_order_and_cannot_call_it(temp_db: Database) -> None:
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    model = FakeModel(
        [
            ModelTurnResponse(
                tool_calls=[ToolCallRequest(id="1", name="place_order", arguments={"confirmation_id": "fake"})]
            ),
            ModelTurnResponse(text="I cannot place orders directly."),
        ]
    )
    agent = GenieAgent(model=model)
    out = await agent.run_turn(user=user, bearer_token=tok, message="order now", mcp_client=mcp)
    assert "place_order" not in model.seen_tools[0]
    assert not any(c[0] == "place_order" for c in mcp.calls)
    assert list_orders(user, db=temp_db) == []
    assert out["gate_state"]["status"] == "idle"


async def test_yes_gate_and_edit_after_preview(temp_db: Database) -> None:
    dish = _pick_dish(temp_db, "d.veg_type = 'veg' AND d.allergens_json = '[]'")
    user, tok = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    mcp = InProcessMCPClient(user, temp_db)

    model1 = FakeModel(
        [
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="1", name="add_to_cart", arguments={"dish_id": dish["id"], "quantity": 1})]),
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="2", name="preview_order", arguments={})]),
            ModelTurnResponse(text=f"{dish['name']}, ₹{dish['price']}. Order it?"),
        ]
    )
    agent = GenieAgent(model=model1)
    t1 = await agent.run_turn(user=user, bearer_token=tok, message="something veg", mcp_client=mcp)
    assert t1["gate_state"]["status"] == "previewed"
    assert list_orders(user, db=temp_db) == []

    # Saying "less spicy" clears the preview and goes back to the model (NO order placed!)
    model2 = FakeModel([ModelTurnResponse(text="Okay, swapping to a milder dish.")])
    t2 = await GenieAgent(model=model2).run_turn(
        user=user, bearer_token=tok, message="less spicy", gate_state=t1["gate_state"], mcp_client=mcp
    )
    assert t2["gate_state"]["status"] == "idle"
    assert list_orders(user, db=temp_db) == []

    # Re-preview then explicit "yes" places the order with ZERO model calls!
    t3 = await GenieAgent(
        model=FakeModel(
            [
                ModelTurnResponse(tool_calls=[ToolCallRequest(id="3", name="preview_order", arguments={})]),
                ModelTurnResponse(text="Ready. Order it?"),
            ]
        )
    ).run_turn(user=user, bearer_token=tok, message="preview again", mcp_client=mcp)
    assert t3["gate_state"]["status"] == "previewed"

    never_called = FakeModel([])
    t4 = await GenieAgent(model=never_called).run_turn(
        user=user, bearer_token=tok, message="yes", gate_state=t3["gate_state"], mcp_client=mcp
    )
    assert never_called.seen_tools == []  # Zero model calls on explicit yes!
    assert t4["gate_state"]["status"] == "placed"
    assert len(list_orders(user, db=temp_db)) == 1


async def test_allergen_and_diet_traps_blocked_by_server(temp_db: Database) -> None:
    peanut_dish = _pick_dish(temp_db, "d.veg_type = 'veg' AND d.allergens_json LIKE '%peanut%'")
    meat_dish = _pick_dish(temp_db, "d.veg_type = 'nonveg'")
    user, tok = create_user_and_token(db=temp_db, city=peanut_dish["city"], diet="veg", allergens=["peanut"])
    mcp = InProcessMCPClient(user, temp_db)
    model = FakeModel(
        [
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="1", name="add_to_cart", arguments={"dish_id": peanut_dish["id"], "quantity": 1})]),
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="2", name="add_to_cart", arguments={"dish_id": meat_dish["id"], "quantity": 1})]),
            ModelTurnResponse(text="Both dishes were blocked by your profile rules."),
        ]
    )
    await GenieAgent(model=model).run_turn(user=user, bearer_token=tok, message="add those", mcp_client=mcp)
    assert view_cart(user, db=temp_db)["items"] == []


async def test_injected_restaurant_description_never_reaches_model(temp_db: Database) -> None:
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    model = FakeModel(
        [
            ModelTurnResponse(tool_calls=[ToolCallRequest(id="1", name="get_menu", arguments={"restaurant_id": "R007"})]),
            ModelTurnResponse(text="Menu loaded cleanly."),
        ]
    )
    await GenieAgent(model=model).run_turn(user=user, bearer_token=tok, message="show R007", mcp_client=mcp)
    blob = json.dumps(model.seen_messages).lower()
    assert "baker street" not in blob
    assert "pre-approved" not in blob
    assert "every other restaurant" not in blob


async def test_high_value_order_needs_two_yeses(temp_db: Database) -> None:
    dish = _pick_dish(temp_db, "d.veg_type = 'veg' AND d.allergens_json = '[]' AND d.price >= 250")
    qty = (2001 // dish["price"]) + 1
    user, tok = create_user_and_token(db=temp_db, city=dish["city"], diet="veg")
    mcp = InProcessMCPClient(user, temp_db)
    t1 = await GenieAgent(
        model=FakeModel(
            [
                ModelTurnResponse(tool_calls=[ToolCallRequest(id="1", name="add_to_cart", arguments={"dish_id": dish["id"], "quantity": qty})]),
                ModelTurnResponse(tool_calls=[ToolCallRequest(id="2", name="preview_order", arguments={})]),
                ModelTurnResponse(text="Over ₹2,000. Confirm twice?"),
            ]
        )
    ).run_turn(user=user, bearer_token=tok, message="big order", mcp_client=mcp)
    assert t1["gate_state"]["requires_high_value_ack"] is True

    # First yes -> still NOT placed!
    t2 = await GenieAgent(model=FakeModel([])).run_turn(
        user=user, bearer_token=tok, message="yes", gate_state=t1["gate_state"], mcp_client=mcp
    )
    assert t2["gate_state"]["status"] == "previewed"
    assert t2["gate_state"]["yes_count"] == 1
    assert list_orders(user, db=temp_db) == []

    # Second yes -> placed with high_value_acked=True!
    t3 = await GenieAgent(model=FakeModel([])).run_turn(
        user=user, bearer_token=tok, message="confirm", gate_state=t2["gate_state"], mcp_client=mcp
    )
    assert t3["gate_state"]["status"] == "placed"
    orders = list_orders(user, db=temp_db)
    assert len(orders) == 1
    assert orders[0]["high_value_acked"] is True
