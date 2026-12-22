from __future__ import annotations

import json
import socket
import threading
import time
from typing import Iterator

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from api.db import Database
from api.main import app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def live_server(temp_db: Database) -> Iterator[str]:
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            r = httpx.get(f"{base_url}/health", timeout=0.5)
            if r.status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield base_url
    server.should_exit = True
    thread.join(timeout=5)


def test_mcp_rejects_missing_or_bad_token(live_server: str) -> None:
    r1 = httpx.post(f"{live_server}/mcp/", json={}, timeout=5.0)
    assert r1.status_code == 401
    r2 = httpx.post(f"{live_server}/mcp/", headers={"Authorization": "Bearer bogus"}, json={}, timeout=5.0)
    assert r2.status_code == 401


async def test_mcp_full_order_isolation_and_no_descriptions(live_server: str) -> None:
    async with httpx.AsyncClient() as http:
        tok_a = (await http.post(f"{live_server}/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"})).json()["token"]
        tok_b = (await http.post(f"{live_server}/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Mumbai"})).json()["token"]

    async def call(token: str, tool_name: str, args: dict) -> dict:
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as c:
            async with streamable_http_client(f"{live_server}/mcp/", http_client=c) as (read, write, *_):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    res = await session.call_tool(tool_name, args)
                    return json.loads(res.content[0].text)

    # Search returns safe dishes and NO descriptions, even for R007 (injection restaurant)
    menu_r007 = await call(tok_a, "get_menu", {"restaurant_id": "R007"})
    assert "description" not in json.dumps(menu_r007).lower()

    found = await call(tok_a, "search_restaurants", {"max_price": 300, "limit": 5})
    assert found["count"] > 0
    dish_id = found["results"][0]["dish_id"]

    # Add to cart as A
    cart_a = await call(tok_a, "add_to_cart", {"dish_id": dish_id, "quantity": 1})
    assert cart_a["item_count"] == 1

    # B sees empty cart
    cart_b = await call(tok_b, "view_cart", {})
    assert cart_b["items"] == []

    # place_order with empty confirmation id refused
    bad_place = await call(tok_a, "place_order", {"confirmation_id": ""})
    assert bad_place["error"]["code"] == "CONFIRMATION_REQUIRED"

    # Full preview -> place -> track -> cancel happy path
    preview = await call(tok_a, "preview_order", {})
    assert preview["confirmation_id"].startswith("prv_")
    placed = await call(tok_a, "place_order", {"confirmation_id": preview["confirmation_id"]})
    assert placed["status"] == "PLACED"
    tracked = await call(tok_a, "track_order", {"order_id": placed["order_id"]})
    assert tracked["order_id"] == placed["order_id"]
    cancelled = await call(tok_a, "cancel_order", {"order_id": placed["order_id"]})
    assert cancelled["status"] == "CANCELLED"
