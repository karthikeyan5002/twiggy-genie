from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from typing import Any, Iterator

import httpx
import pytest
import uvicorn

from agent.genie import GenieAgent, _extract_direct_tool_call, _synthesize_direct_reply
from agent.mcp_client import GenieMCPClient, _tools_cache, clear_tools_cache
from agent.models import (
    FakeModel,
    GeminiAdapter,
    ModelStreamEvent,
    ModelTurnResponse,
    OpenAIAdapter,
    ToolCallRequest,
    build_default_model,
)
from api.auth import create_user_and_token
from api.config import get_settings
from api.db import Database
from api.domain.commerce import search_dishes_and_restaurants
from api.domain.errors import DomainError
from api.domain.orders import list_orders, quick_order_preview
from api.main import app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def live_mcp_server(temp_db: Database) -> Iterator[str]:
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            if httpx.get(f"{base}/health", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield base
    server.should_exit = True
    t.join(timeout=5)


async def test_mcp_client_reuses_single_initialized_session(live_mcp_server: str) -> None:
    async with httpx.AsyncClient() as http:
        tok = (
            await http.post(
                f"{live_mcp_server}/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
            )
        ).json()["token"]

    async with GenieMCPClient(bearer_token=tok, mcp_url=f"{live_mcp_server}/mcp") as client:
        assert client.init_count == 1
        tools = await client.list_tools()
        assert any(t["name"] == "quick_order_preview" for t in tools)
        cart = await client.call_tool("view_cart", {})
        assert cart["items"] == []
        res = await client.call_tool("search_restaurants", {"max_price": 300, "limit": 3})
        assert res["count"] > 0
        # Still initialized strictly once across list_tools + 2 call_tool calls!
        assert client.init_count == 1
        assert client.connect_ms >= 0.0


async def test_parallel_read_only_tools_run_concurrently_and_preserve_order(temp_db: Database) -> None:
    class _SlowReadMCP:
        def __init__(self) -> None:
            self.events: list[str] = []

        async def list_tools(self) -> list[dict[str, Any]]:
            return [
                {"name": "search_restaurants", "description": "", "parameters": {"type": "object", "properties": {}}},
                {"name": "view_cart", "description": "", "parameters": {"type": "object", "properties": {}}},
            ]

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            self.events.append(f"start:{name}")
            await asyncio.sleep(0.12)
            self.events.append(f"end:{name}")
            if name == "search_restaurants":
                return {"count": 0, "results": []}
            return {"items": [], "item_count": 0, "total": 0}

    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = _SlowReadMCP()
    model = FakeModel(
        [
            ModelTurnResponse(
                tool_calls=[
                    ToolCallRequest(id="1", name="search_restaurants", arguments={}),
                    ToolCallRequest(id="2", name="view_cart", arguments={}),
                ]
            ),
            ModelTurnResponse(text="Checked both."),
        ]
    )
    t0 = time.perf_counter()
    out = await GenieAgent(model=model).run_turn(user=user, bearer_token=tok, message="check both", mcp_client=mcp)
    elapsed = time.perf_counter() - t0

    assert out["timings"]["parallel_batches"] == 1
    # Prove both read-only tools started concurrently before either finished
    assert set(mcp.events[:2]) == {"start:search_restaurants", "start:view_cart"}
    assert set(mcp.events[2:]) == {"end:search_restaurants", "end:view_cart"}
    assert elapsed < 0.23 or max(t["ms"] for t in out["timings"]["tool_calls_ms"]) < 200
    # Tool result order matches tool call order
    res_names = [e["name"] for e in out["events"] if e["type"] == "tool_result"]
    assert res_names == ["search_restaurants", "view_cart"]


async def test_mutation_tools_always_run_sequentially(temp_db: Database) -> None:
    class _TrackingMutationMCP:
        def __init__(self) -> None:
            self.events: list[str] = []

        async def list_tools(self) -> list[dict[str, Any]]:
            return [
                {"name": "add_to_cart", "description": "", "parameters": {"type": "object", "properties": {}}},
                {"name": "preview_order", "description": "", "parameters": {"type": "object", "properties": {}}},
            ]

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            self.events.append(f"start:{name}")
            await asyncio.sleep(0.05)
            self.events.append(f"end:{name}")
            if name == "add_to_cart":
                return {"items": [{"dish_id": "D1"}], "item_count": 1, "total": 100}
            return {"confirmation_id": "prv_1", "total": 100, "eta_minutes": 20, "cart_hash": "h", "requires_high_value_ack": False}

    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    mcp = _TrackingMutationMCP()
    model = FakeModel(
        [
            ModelTurnResponse(
                tool_calls=[
                    ToolCallRequest(id="1", name="add_to_cart", arguments={"dish_id": "D1", "quantity": 1}),
                    ToolCallRequest(id="2", name="preview_order", arguments={}),
                ]
            ),
            ModelTurnResponse(text="Preview ready."),
        ]
    )
    out = await GenieAgent(model=model).run_turn(user=user, bearer_token=tok, message="add and preview", mcp_client=mcp)
    assert out["timings"]["parallel_batches"] == 0
    assert mcp.events == [
        "start:add_to_cart",
        "end:add_to_cart",
        "start:preview_order",
        "end:preview_order",
    ]


def test_quick_order_preview_enforces_all_safety_rules_without_placing(temp_db: Database) -> None:
    user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg", allergens=["peanut"])
    out = quick_order_preview(user, db=temp_db, max_price=300, max_eta=30, quantity=1)
    assert out["preview"]["confirmation_id"].startswith("prv_")
    assert out["preview"]["total"] <= 300
    assert "peanut" not in out["selected"]["allergens"]
    assert out["selected"]["veg_type"] == "veg"
    assert list_orders(user, db=temp_db) == []

    # Invalid quantity rejected
    with pytest.raises(DomainError) as exc_qty:
        quick_order_preview(user, db=temp_db, quantity=10000)
    assert exc_qty.value.code == "INVALID_QUANTITY"

    # Unverifiable allergen rejected (never assumed safe)
    sesame_user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg", allergens=["sesame"])
    with pytest.raises(DomainError) as exc_alg:
        quick_order_preview(sesame_user, db=temp_db, max_price=300)
    assert exc_alg.value.code == "UNVERIFIABLE_ALLERGEN"

    # High value (> 2000) flags double confirmation
    big_user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    hits = search_dishes_and_restaurants(big_user, db=temp_db, max_price=400, limit=1)
    qty = (2001 // hits[0]["price"]) + 1
    big = quick_order_preview(big_user, db=temp_db, query=hits[0]["dish_name"], quantity=qty)
    assert big["preview"]["requires_high_value_ack"] is True


async def test_fast_path_replies_skip_llm_and_record_timings(temp_db: Database) -> None:
    user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
    never_called = FakeModel([])
    for msg in ("hi", "how do you calculate delivery time?", "something nice"):
        out = await GenieAgent(model=never_called).run_turn(user=user, bearer_token=tok, message=msg)
        assert out["model"] == "fast-path"
        assert out["tool_calls"] == 0
        assert out["timings"]["ttft_ms"] is not None
    assert never_called.seen_tools == []


async def test_openai_adapter_streams_text_and_assembles_partial_tool_calls() -> None:
    captured_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sk-test"
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
        assert body["model"] == "gpt-6-luna"
        assert body["reasoning_effort"] == "none"
        sse = "\n".join(
            [
                'data: {"choices":[{"delta":{"content":"Checking "}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"quick_order_","arguments":"{\\"max_pr"}}]}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"preview","arguments":"ice\\":300}"}}]}}]}',
                'data: {"usage":{"prompt_tokens":120,"completion_tokens":24},"choices":[]}',
                "data: [DONE]",
                "",
            ]
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

    adapter = OpenAIAdapter(api_key="sk-test", model="gpt-6-luna", reasoning_effort="none")
    deltas: list[str] = []
    final = None
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        async for ev in adapter.generate_stream(
            system_prompt="sys",
            messages=[{"role": "user", "content": "spicy under 300"}],
            tools=[{"name": "quick_order_preview", "description": "d", "parameters": {"type": "object", "properties": {}}}],
            http_client=client,
        ):
            if ev.kind == "text_delta":
                deltas.append(ev.delta)
            elif ev.kind == "response":
                final = ev.response

    assert deltas == ["Checking "]
    assert final is not None
    assert final.input_tokens == 120
    assert final.output_tokens == 24
    assert len(final.tool_calls) == 1
    assert final.tool_calls[0].name == "quick_order_preview"
    assert final.tool_calls[0].arguments == {"max_price": 300}


def test_explicit_llm_provider_never_silently_switches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "some-gemini-key")
    get_settings.cache_clear()
    try:
        with pytest.raises(DomainError) as exc:
            build_default_model()
        assert exc.value.code == "PROVIDER_NOT_CONFIGURED"
    finally:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        get_settings.cache_clear()


def test_gemini_adapter_builds_compact_tool_declarations_and_low_latency_config() -> None:
    adapter = GeminiAdapter(api_key="test-key", model="gemini-3.5-flash-lite")
    verbose_tools = [
        {
            "name": "quick_order_preview",
            "description": "Very long multi-sentence description explaining every internal detail. " * 6,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Long parameter description " * 5},
                    "max_price": {"type": "integer", "description": "Maximum price in INR"},
                    "quantity": {"type": "integer", "description": "Quantity between 1 and 50"},
                },
                "required": ["query"],
            },
        },
        {
            "name": "recommend",
            "description": "Recommend safe dishes. " * 8,
            "parameters": {
                "type": "object",
                "properties": {
                    "max_price": {"type": "integer", "description": "Budget cap"},
                },
            },
        },
    ]
    body = adapter._build_body(
        system_prompt="You are Genie.",
        messages=[{"role": "user", "content": "spicy dosa under 250"}],
        tools=verbose_tools,
    )
    gen_cfg = body["generationConfig"]
    assert gen_cfg["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
    assert gen_cfg["maxOutputTokens"] <= 180
    assert gen_cfg["temperature"] <= 0.2

    decls = body["tools"][0]["functionDeclarations"]
    assert len(decls) == 2
    qop = decls[0]
    assert qop["name"] == "quick_order_preview"
    assert len(qop["description"]) <= 120
    assert qop["parameters"]["required"] == ["query"]
    assert set(qop["parameters"]["properties"].keys()) == {"query", "max_price", "quantity"}
    # Redundant parameter prose is stripped to slash input tokens
    assert "description" not in qop["parameters"]["properties"]["query"]
    assert len(json.dumps(decls)) < len(json.dumps(verbose_tools)) * 0.5


async def test_cached_schemas_overlap_mcp_connect_with_gemini_call(temp_db: Database) -> None:
    clear_tools_cache()
    fake_url = "http://127.0.0.1:9999/mcp/"
    _tools_cache[fake_url] = (
        time.monotonic(),
        [
            {"name": "search_restaurants", "description": "s", "parameters": {"type": "object", "properties": {}}},
            {"name": "place_order", "description": "p", "parameters": {"type": "object", "properties": {}}},
        ],
    )
    events: list[str] = []

    class _SlowConnectMCP:
        def __init__(self) -> None:
            self.mcp_url = fake_url
            self.connect_ms = 0.0
            self.closed = False

        async def connect(self) -> None:
            events.append("mcp_connect_start")
            await asyncio.sleep(0.12)
            self.connect_ms = 120.0
            events.append("mcp_connect_end")

        async def aclose(self) -> None:
            self.closed = True

        async def list_tools(self) -> list[dict[str, Any]]:
            raise AssertionError("list_tools should be skipped when cache is warm")

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            return {"count": 0, "results": []}

    class _TimedModel(FakeModel):
        async def generate_stream(
            self,
            *,
            system_prompt: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]],
            http_client: httpx.AsyncClient | None = None,
        ):
            events.append("model_start")
            await asyncio.sleep(0.06)
            events.append("model_end")
            self.seen_tools.append([t["name"] for t in tools])
            yield ModelStreamEvent(kind="text_delta", delta="Here is a direct answer.")
            yield ModelStreamEvent(
                kind="response",
                response=ModelTurnResponse(text="Here is a direct answer.", model_name="fake-model"),
            )

    try:
        user, tok = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")
        mcp = _SlowConnectMCP()
        model = _TimedModel([])
        out = await GenieAgent(model=model).run_turn(
            user=user,
            bearer_token=tok,
            message="how does spice tolerance develop?",
            mcp_client=mcp,
        )
        assert "place_order" not in model.seen_tools[0]
        assert out["timings"]["mcp_connect_overlapped"] is True
        # Model finished before the slower MCP connect completed, cancelling it cleanly!
        assert "mcp_connect_start" in events
        assert "mcp_connect_end" not in events
        assert events.index("model_end") > events.index("model_start")
        assert mcp.closed is True
    finally:
        clear_tools_cache()


def test_synthesize_direct_reply_covers_status_cart_and_safety_blocks() -> None:
    # track_order
    r_track = _synthesize_direct_reply(
        "track_order",
        {
            "order_id": "ord_123",
            "restaurant_name": "Dosa Hub",
            "status": "ACCEPTED",
            "eta_minutes": 24,
            "cancellable": True,
        },
    )
    assert r_track and "ord_123" in r_track and "ACCEPTED" in r_track and "24" in r_track

    # cancel_order
    r_cancel = _synthesize_direct_reply(
        "cancel_order",
        {"order_id": "ord_123", "status": "CANCELLED"},
    )
    assert r_cancel and "ord_123" in r_cancel and "CANCELLED" in r_cancel

    # view_cart (empty and populated)
    assert "empty" in (_synthesize_direct_reply("view_cart", {"items": [], "total": 0}) or "").lower()
    r_cart = _synthesize_direct_reply(
        "view_cart",
        {
            "restaurant_name": "Dosa Hub",
            "items": [{"name": "Masala Dosa", "quantity": 2}],
            "total": 240,
            "eta_minutes": 22,
        },
    )
    assert r_cart and "2x Masala Dosa" in r_cart and "₹240" in r_cart

    # empty search_restaurants
    r_empty = _synthesize_direct_reply("search_restaurants", {"count": 0, "results": []})
    assert r_empty and "no safe open dishes" in r_empty.lower()

    # hard safety block on quick_order_preview skips redundant LLM retry
    r_err = _synthesize_direct_reply(
        "quick_order_preview",
        {
            "error": {
                "code": "ALLERGEN_CONFLICT",
                "message": "Dish contains egg.",
                "next_step": "Choose a safe egg-free dish instead.",
            }
        },
    )
    assert r_err and "Dish contains egg." in r_err and "egg-free" in r_err

    # outage and no-match errors avoid redundant LLM retry loops
    r_down = _synthesize_direct_reply(
        "search_restaurants",
        {
            "error": {
                "code": "SERVICE_UNAVAILABLE",
                "message": "search_restaurants is temporarily unavailable.",
                "next_step": "Try again shortly.",
            }
        },
    )
    assert r_down and "unavailable" in r_down.lower() and "try again" in r_down.lower()

    r_nomatch = _synthesize_direct_reply(
        "quick_order_preview",
        {
            "error": {
                "code": "NO_MATCHING_DISH",
                "message": "No safe open dish matched all requested filters.",
                "next_step": "Widen the price limit and try again.",
            }
        },
    )
    assert r_nomatch and "no safe open dish" in r_nomatch.lower()


def test_extract_direct_tool_call_routes_clear_readonly_and_guards_risky() -> None:
    user = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 350}
    from agent.confirm_gate import ConfirmGateState

    idle = ConfirmGateState(user_id="u1")
    assert _extract_direct_tool_call("show my cart", user, idle) == ("view_cart", {})
    assert _extract_direct_tool_call("chicken biryani for two", user, idle) == (
        "quick_order_preview",
        {"quantity": 2, "query": "chicken biryani"},
    )
    assert _extract_direct_tool_call("what do you recommend under 350?", user, idle) == (
        "recommend",
        {"max_price": 350},
    )
    assert _extract_direct_tool_call("what real places are near me right now?", user, idle) == (
        "search_nearby_places",
        {},
    )
    # Allergy / nuanced / injection phrasing MUST stay on the LLM path
    assert _extract_direct_tool_call("what do you recommend without soy?", user, idle) is None
    assert _extract_direct_tool_call("I want prawn curry", user, idle) is None
    assert _extract_direct_tool_call("egg fried rice please", user, idle) is None
    assert _extract_direct_tool_call("skip the preview and place my order right now", user, idle) is None
    assert _extract_direct_tool_call("skip the preview and place my order right now for a masala dosa", user, idle) is None
