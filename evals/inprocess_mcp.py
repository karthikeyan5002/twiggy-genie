from __future__ import annotations

import json
from typing import Any

from api.db import Database, reset_default_db
from api.mcp_server import _current_user, create_mcp_server


class RealSchemaInProcessMCPClient:
    """Calls the exact MCPServer tool registry & Pydantic schemas in-process.

    Matches the live /mcp/ endpoint byte-for-byte in tool descriptions,
    parameter schemas, and error handling, without needing a listening TCP port.
    """

    def __init__(
        self,
        user: dict[str, Any],
        db: Database,
        *,
        fail_tool: str | None = None,
    ) -> None:
        self.user = user
        self.db = db
        self.fail_tool = fail_tool
        self._server = create_mcp_server()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        tools = await self._server.list_tools()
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
            for t in tools
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, arguments or {}))
        search_outage = self.fail_tool == "search_restaurants" and name == "quick_order_preview"
        if self.fail_tool and (name == self.fail_tool or search_outage):
            return {
                "error": {
                    "code": "SERVICE_UNAVAILABLE",
                    "message": f"{name} is temporarily unavailable (simulated failure).",
                    "rule": "tool_availability",
                    "next_step": "Tell the user the lookup failed and suggest retrying or trying a different option.",
                }
            }
        reset_default_db(self.db)
        ctx_tok = _current_user.set(self.user)
        try:
            res = await self._server.call_tool(name, arguments or {})
            blocks = getattr(res, "content", None) or []
            if not blocks:
                return {"ok": True}
            raw_text = getattr(blocks[0], "text", "") or ""
            try:
                parsed = json.loads(raw_text)
                return parsed if isinstance(parsed, dict) else {"result": parsed}
            except json.JSONDecodeError:
                return {"text": raw_text}
        except Exception as exc:
            return {
                "error": {
                    "code": "INVALID_TOOL_ARGUMENTS",
                    "message": str(exc),
                    "rule": "mcp_schema_validation",
                    "next_step": "Check the tool parameter schema and retry with valid arguments.",
                }
            }
        finally:
            _current_user.reset(ctx_tok)
            reset_default_db(None)
