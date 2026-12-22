from __future__ import annotations

import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from api.config import get_settings


class GenieMCPClient:
    """Thin client calling the backend's /mcp endpoint with the user's own bearer token.

    Genie gets zero shortcuts that an external MCP client lacks.
    """

    def __init__(self, bearer_token: str, mcp_url: str | None = None) -> None:
        self.bearer_token = bearer_token
        self.mcp_url = (mcp_url or get_settings().mcp_base_url).rstrip("/") + "/"

    async def list_tools(self) -> list[dict[str, Any]]:
        headers = {"Authorization": f"Bearer {self.bearer_token}"}
        async with create_mcp_http_client(headers=headers) as http_client:
            async with streamable_http_client(self.mcp_url, http_client=http_client) as (read, write, *_):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    return [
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

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.bearer_token}"}
        async with create_mcp_http_client(headers=headers) as http_client:
            async with streamable_http_client(self.mcp_url, http_client=http_client) as (read, write, *_):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(name, arguments or {})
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
