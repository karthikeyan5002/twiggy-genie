from __future__ import annotations

import json
import time
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from api.config import get_settings

# Cache static MCP tool schemas per URL (5 min TTL) to avoid redundant tools/list round-trips.
_TOOLS_CACHE_TTL_SECONDS = 300.0
_tools_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def clear_tools_cache() -> None:
    _tools_cache.clear()


def peek_cached_tools(mcp_url: str) -> list[dict[str, Any]] | None:
    """Return cached MCP tool schemas if still fresh, without touching the network."""
    normalized = mcp_url.rstrip("/") + "/"
    cached = _tools_cache.get(normalized)
    if cached and (time.monotonic() - cached[0]) < _TOOLS_CACHE_TTL_SECONDS:
        return cached[1]
    return None


class GenieMCPClient:
    """Thin client calling the backend's /mcp endpoint with the user's own bearer token.

    Supports `async with client:` to open ONE authenticated HTTP client, Streamable HTTP
    transport, and initialized ClientSession per chat turn, reusing it for `list_tools`
    and every `call_tool` before closing resources cleanly.
    """

    def __init__(self, bearer_token: str, mcp_url: str | None = None) -> None:
        self.bearer_token = bearer_token
        self.mcp_url = (mcp_url or get_settings().mcp_base_url).rstrip("/") + "/"
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self.connect_ms: float = 0.0
        self.init_count: int = 0

    async def __aenter__(self) -> "GenieMCPClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def connect(self) -> None:
        if self._session is not None:
            return
        t0 = time.perf_counter()
        headers = {"Authorization": f"Bearer {self.bearer_token}"}
        stack = AsyncExitStack()
        try:
            http_client = await stack.enter_async_context(create_mcp_http_client(headers=headers))
            read, write, *_ = await stack.enter_async_context(
                streamable_http_client(self.mcp_url, http_client=http_client)
            )
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            self._stack = stack
            self._session = session
            self.init_count += 1
            self.connect_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        except Exception:
            await stack.aclose()
            raise

    async def aclose(self) -> None:
        stack = self._stack
        self._stack = None
        self._session = None
        if stack is not None:
            await stack.aclose()

    async def _list_tools_with_session(self, session: ClientSession) -> list[dict[str, Any]]:
        now = time.monotonic()
        cached = _tools_cache.get(self.mcp_url)
        if cached and (now - cached[0]) < _TOOLS_CACHE_TTL_SECONDS:
            return cached[1]
        result = await session.list_tools()
        tools = [
            {
                "name": t.name,
                "description": t.description or "",
                "parameters": (
                    getattr(t, "input_schema", None)
                    or getattr(t, "inputSchema", None)
                    or {"type": "object", "properties": {}}
                ),
            }
            for t in result.tools
        ]
        _tools_cache[self.mcp_url] = (now, tools)
        return tools

    async def list_tools(self) -> list[dict[str, Any]]:
        if self._session is not None:
            return await self._list_tools_with_session(self._session)
        # Standalone fallback for callers not using `async with`.
        async with GenieMCPClient(self.bearer_token, self.mcp_url) as temp:
            assert temp._session is not None
            return await temp._list_tools_with_session(temp._session)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._session is not None:
            result = await self._session.call_tool(name, arguments or {})
            return _parse_tool_result(result)
        async with GenieMCPClient(self.bearer_token, self.mcp_url) as temp:
            assert temp._session is not None
            result = await temp._session.call_tool(name, arguments or {})
            return _parse_tool_result(result)


def _parse_tool_result(result: Any) -> dict[str, Any]:
    contents = getattr(result, "content", None) or []
    texts: list[str] = []
    for block in contents:
        text = getattr(block, "text", None)
        if text:
            texts.append(text)
    if not texts:
        return {"ok": True}
    joined = "\n".join(texts).strip()
    try:
        parsed = json.loads(joined)
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    except json.JSONDecodeError:
        return {"text": joined}
