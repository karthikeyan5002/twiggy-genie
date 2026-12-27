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

from agent.genie import GenieAgent
from agent.mcp_client import GenieMCPClient
from agent.models import (
    FakeModel,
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
