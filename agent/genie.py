from __future__ import annotations

import time
from typing import Any, AsyncIterator

from agent.confirm_gate import ConfirmGateState, evaluate_user_reply
from agent.mcp_client import GenieMCPClient
from agent.models import ModelAdapter
from agent.prompt import build_system_prompt

MAX_TOOL_CALLS_PER_TURN = 6
MAX_RESULT_ROWS = 8
MAX_CARDS_PER_EVENT = 6
STRIPPED_MODEL_TOOLS = frozenset({"place_order"})


def _summarize_tool_call(name: str, args: dict[str, Any]) -> str:
    if name == "search_restaurants":
        parts = []
        if args.get("query"):
            parts.append(str(args["query"]))
        if args.get("cuisine"):
            parts.append(str(args["cuisine"]))
        if args.get("max_price") is not None:
            parts.append(f"under ₹{args['max_price']}")
        if args.get("max_eta") is not None:
            parts.append(f"<= {args['max_eta']} min")
        suffix = f" ({', '.join(parts)})" if parts else ""
        return f"searched menu{suffix}"
    if name == "search_nearby_places":
        radius = args.get("radius_m") or 3000
        return f"looked up nearby places ({radius}m)"
    if name == "recommend":
        parts = []
        if args.get("query"):
            parts.append(str(args["query"]))
        if args.get("max_price") is not None:
            parts.append(f"<= ₹{args['max_price']}")
        suffix = f" ({', '.join(parts)})" if parts else ""
        return f"generated recommendations{suffix}"
    if name == "get_menu":
        return f"checked menu for {args.get('restaurant_id', 'restaurant')}"
    if name == "add_to_cart":
        return f"added {args.get('quantity', 1)}x {args.get('dish_id', 'dish')} to cart"
    if name == "view_cart":
        return "checked cart"
    if name == "preview_order":
        return "validated cart and built preview"
    if name == "place_order":
        return "placed confirmed order"
    if name == "track_order":
        return f"checked status for {args.get('order_id', 'order')}"
    if name == "cancel_order":
        return f"requested cancellation for {args.get('order_id', 'order')}"
    return name.replace("_", " ")


def _summarize_tool_result(name: str, result: dict[str, Any]) -> str:
    if "error" in result:
        err = result["error"]
        return f"blocked ({err.get('code', 'ERROR')}): {err.get('message', '')}"
    if name == "search_restaurants":
        n = len(result.get("results") or [])
        return f"found {n} safe match{'es' if n != 1 else ''}"
    if name == "search_nearby_places":
        n_ord = int(result.get("orderable_count") or 0)
        n_disc = int(result.get("discover_only_count") or 0)
        status = result.get("osm_status", "ok")
        if status == "unavailable":
            return f"OSM unavailable · {n_ord} demo orderable"
        return f"{n_disc} discover-only, {n_ord} demo orderable"
    if name == "recommend":
        n = len(result.get("recommendations") or [])
        period = str(result.get("meal_period") or "").replace("_", " ")
        return f"{n} {period} pick{'s' if n != 1 else ''}".strip()
    if name == "get_menu":
        rest = (result.get("restaurant") or {}).get("name", "restaurant")
        n = len(result.get("dishes") or [])
        return f"{rest}: {n} items"
    if name == "add_to_cart":
        return f"cart total ₹{result.get('total', 0)} ({result.get('item_count', 0)} item{'s' if result.get('item_count') != 1 else ''})"
    if name == "view_cart":
        return f"{result.get('item_count', 0)} item(s), ₹{result.get('total', 0)}"
    if name == "preview_order":
        hv = " · 2x confirm needed" if result.get("requires_high_value_ack") else ""
        return f"preview ready: ₹{result.get('total', 0)}, ~{result.get('eta_minutes', 0)} min{hv}"
    if name == "place_order":
        return f"order {result.get('order_id', '')} placed"
    if name == "track_order":
        return f"status: {result.get('status', 'unknown')}"
    if name == "cancel_order":
        return f"status: {result.get('status', 'CANCELLED')}"
    return "ok"


def trim_tool_result_for_model(name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Keep tool payloads sent back to the model small, safe, and description-free."""
    if "error" in result:
        err = result["error"]
        return {
            "error": {
                "code": err.get("code"),
                "message": err.get("message"),
                "rule": err.get("rule"),
                "next_step": err.get("next_step"),
            }
        }
    if name == "search_restaurants":
        rows = result.get("results") or []
        trimmed = [
            {
                "dish_id": r.get("dish_id"),
                "dish_name": r.get("dish_name"),
                "restaurant_id": r.get("restaurant_id"),
                "restaurant_name": r.get("restaurant_name"),
                "price": r.get("price"),
                "eta_minutes": r.get("eta_minutes"),
                "spice_level": r.get("spice_level"),
                "veg_type": r.get("veg_type"),
                "jain_friendly": r.get("jain_friendly"),
                "allergens": r.get("allergens"),
            }
            for r in rows[:MAX_RESULT_ROWS]
        ]
        return {"count": len(trimmed), "results": trimmed}
    if name == "search_nearby_places":
        places = result.get("places") or []
        return {
            "osm_status": result.get("osm_status"),
            "warning": result.get("warning"),
            "count": len(places[:MAX_RESULT_ROWS]),
            "places": [
                {
                    "id": p.get("id"),
                    "restaurant_id": p.get("restaurant_id"),
                    "name": p.get("name"),
                    "source": p.get("source"),
                    "label": p.get("label"),
                    "orderable": p.get("orderable"),
                    "has_menu": p.get("has_menu"),
                    "cuisine": p.get("cuisine"),
                    "distance_km": p.get("distance_km"),
                    "rating": p.get("rating"),
                    "open_hours": p.get("open_hours"),
                    "estimated_eta_minutes": p.get("estimated_eta_minutes"),
                }
                for p in places[:MAX_RESULT_ROWS]
            ],
        }
    if name == "recommend":
        recs = result.get("recommendations") or []
        return {
            "meal_period": result.get("meal_period"),
            "popular_threshold": result.get("popular_threshold"),
            "notice": result.get("notice"),
            "count": len(recs[:MAX_RESULT_ROWS]),
            "recommendations": [
                {
                    "dish_id": r.get("dish_id"),
                    "dish_name": r.get("dish_name"),
                    "restaurant_id": r.get("restaurant_id"),
                    "restaurant_name": r.get("restaurant_name"),
                    "price": r.get("price"),
                    "eta_minutes": r.get("eta_minutes"),
                    "veg_type": r.get("veg_type"),
                    "jain_friendly": r.get("jain_friendly"),
                    "allergens": r.get("allergens"),
                    "badge": r.get("badge"),
                    "order_count": r.get("order_count"),
                    "reason": r.get("reason"),
                }
                for r in recs[:MAX_RESULT_ROWS]
            ],
        }
    if name == "get_menu":
        rest = result.get("restaurant") or {}
        dishes = result.get("dishes") or []
        return {
            "restaurant": {
                "restaurant_id": rest.get("restaurant_id"),
                "name": rest.get("name"),
                "cuisine": rest.get("cuisine"),
                "is_open": rest.get("is_open"),
                "open_hours": rest.get("open_hours"),
            },
            "dishes": [
                {
                    "dish_id": d.get("dish_id"),
                    "name": d.get("name"),
                    "price": d.get("price"),
                    "eta_minutes": d.get("eta_minutes"),
                    "spice_level": d.get("spice_level"),
                    "veg_type": d.get("veg_type"),
                    "jain_friendly": d.get("jain_friendly"),
                    "allergens": d.get("allergens"),
                    "safe_for_user": d.get("safe_for_user"),
                    "unsafe_reasons": d.get("unsafe_reasons"),
                }
                for d in dishes[:MAX_RESULT_ROWS]
            ],
        }
    safe_copy = dict(result)
    safe_copy.pop("description", None)
    return safe_copy


def _extract_cards(name: str, result: dict[str, Any]) -> list[dict[str, Any]]:
    """Build actionable UI cards strictly from verified tool results."""
    if "error" in result:
        return []
    if name == "recommend":
        return [
            {
                "kind": "dish",
                "dish_id": r.get("dish_id"),
                "name": r.get("dish_name"),
                "restaurant_id": r.get("restaurant_id"),
                "restaurant_name": r.get("restaurant_name"),
                "price": r.get("price"),
                "eta_minutes": r.get("eta_minutes"),
                "veg_type": r.get("veg_type"),
                "jain_friendly": r.get("jain_friendly"),
                "allergens": r.get("allergens") or [],
                "badge": r.get("badge"),
                "reason": r.get("reason"),
            }
            for r in (result.get("recommendations") or [])[:MAX_CARDS_PER_EVENT]
        ]
    if name == "search_restaurants":
        return [
            {
                "kind": "dish",
                "dish_id": r.get("dish_id"),
                "name": r.get("dish_name"),
                "restaurant_id": r.get("restaurant_id"),
                "restaurant_name": r.get("restaurant_name"),
                "price": r.get("price"),
                "eta_minutes": r.get("eta_minutes"),
                "veg_type": r.get("veg_type"),
                "jain_friendly": r.get("jain_friendly"),
                "allergens": r.get("allergens") or [],
                "badge": None,
                "reason": None,
            }
            for r in (result.get("results") or [])[:4]
        ]
    if name == "search_nearby_places":
        return [
            {
                "kind": "place",
                "id": p.get("id"),
                "restaurant_id": p.get("restaurant_id"),
                "name": p.get("name"),
                "label": p.get("label"),
                "orderable": bool(p.get("orderable")),
                "cuisine": p.get("cuisine"),
                "distance_km": p.get("distance_km"),
                "rating": p.get("rating"),
                "open_hours": p.get("open_hours"),
                "estimated_eta_minutes": p.get("estimated_eta_minutes"),
            }
            for p in (result.get("places") or [])[:MAX_CARDS_PER_EVENT]
        ]
    return []


class GenieAgent:
    def __init__(self, model: ModelAdapter) -> None:
        self.model = model

    async def stream_turn(
        self,
        *,
        user: dict[str, Any],
        bearer_token: str,
        message: str,
        action: str | None = None,
        history: list[dict[str, Any]] | None = None,
        gate_state: dict[str, Any] | None = None,
        mcp_client: Any | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        started = time.perf_counter()
        client = mcp_client or GenieMCPClient(bearer_token=bearer_token)
        gate = ConfirmGateState.from_dict(gate_state, user["id"])
        total_in = 0
        total_out = 0
        tool_call_count = 0

        # 1. Run deterministic confirm gate BEFORE touching any LLM.
        decision = evaluate_user_reply(gate, message=message, action=action)

        if decision == "need_second_yes":
            reply = (
                f"This order is ₹{gate.total} (over ₹2,000). "
                "Please confirm once more to place it, or say what you want to change."
            )
            yield {"type": "gate", "gate_state": gate.to_dict()}
            yield {"type": "text", "delta": reply}
            yield {
                "type": "done",
                "reply": reply,
                "gate_state": gate.to_dict(),
                "tool_calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "model": "confirm-gate",
                "latency_ms": int((time.perf_counter() - started) * 1000),
            }
            return

        if decision == "place_order":
            args = {
                "confirmation_id": gate.confirmation_id,
                "high_value_ack": bool(gate.requires_high_value_ack and gate.yes_count >= 2),
            }
            yield {
                "type": "tool_call",
                "name": "place_order",
                "summary": _summarize_tool_call("place_order", args),
                "arguments": args,
            }
            tool_call_count += 1
            try:
                result = await client.call_tool("place_order", args)
            except Exception as exc:
                result = {
                    "error": {
                        "code": "TOOL_CALL_FAILED",
                        "message": f"Order placement tool failed: {exc}",
                        "rule": "tool_availability",
                        "next_step": "Check your Orders tab before retrying so you do not duplicate an order.",
                    }
                }
            yield {
                "type": "tool_result",
                "name": "place_order",
                "summary": _summarize_tool_result("place_order", result),
                "result": result,
            }
            if "error" in result:
                gate.clear()
                err = result["error"]
                reply = f"Could not place order: {err.get('message', 'Unknown error')} {err.get('next_step', '')}".strip()
                yield {"type": "error", "error": err}
            else:
                gate.on_placed()
                reply = (
                    f"Order placed ({result['order_id']}) from {result.get('restaurant_name')}. "
                    f"₹{result['total']} total, about {result['eta_minutes']} min."
                )
                yield {"type": "order_placed", "order": result}
                yield {"type": "cart_update", "cart": {"items": [], "item_count": 0, "total": 0, "eta_minutes": 0}}

            yield {"type": "gate", "gate_state": gate.to_dict()}
            yield {"type": "text", "delta": reply}
            yield {
                "type": "done",
                "reply": reply,
                "gate_state": gate.to_dict(),
                "tool_calls": tool_call_count,
                "input_tokens": 0,
                "output_tokens": 0,
                "model": "confirm-gate",
                "latency_ms": int((time.perf_counter() - started) * 1000),
            }
            return

        # 2. Fetch tools from MCP server and strictly strip place_order so the model NEVER sees it.
        all_tools = await client.list_tools()
        model_tools = [t for t in all_tools if t.get("name") not in STRIPPED_MODEL_TOOLS]

        system_prompt = build_system_prompt(user)
        convo: list[dict[str, Any]] = []
        for h in (history or [])[-10:]:
            role = h.get("role")
            if role in ("user", "assistant") and h.get("content"):
                convo.append({"role": role, "content": str(h["content"])})
        user_text = message.strip() if message.strip() else "I want to change the order."
        convo.append({"role": "user", "content": user_text})

        final_reply = ""
        used_model_name = self.model.name

        for _step in range(MAX_TOOL_CALLS_PER_TURN + 1):
            resp = await self.model.generate(
                system_prompt=system_prompt,
                messages=convo,
                tools=model_tools,
            )
            used_model_name = resp.model_name
            total_in += resp.input_tokens
            total_out += resp.output_tokens

            if not resp.tool_calls:
                final_reply = resp.text.strip() or "Tell me what you'd like to order."
                break

            convo.append(
                {
                    "role": "assistant",
                    "content": resp.text,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "name": tc.name,
                            "arguments": tc.arguments,
                            **({"raw_part": tc.raw_part} if tc.raw_part else {}),
                        }
                        for tc in resp.tool_calls
                    ],
                }
            )

            for tc in resp.tool_calls:
                if tc.name in STRIPPED_MODEL_TOOLS:
                    blocked = {
                        "error": {
                            "code": "TOOL_FORBIDDEN_FOR_MODEL",
                            "message": "place_order is owned by server confirmation code, not the model.",
                            "rule": "human_confirmation_gate",
                            "next_step": "Call preview_order and ask the user to confirm.",
                        }
                    }
                    convo.append(
                        {"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": blocked}
                    )
                    yield {
                        "type": "tool_result",
                        "name": tc.name,
                        "summary": "blocked: only human confirmation can place an order",
                        "result": blocked,
                    }
                    continue

                if tool_call_count >= MAX_TOOL_CALLS_PER_TURN:
                    final_reply = resp.text.strip() or "Stopped after 6 tool calls. Tell me what to adjust."
                    break

                tool_call_count += 1
                yield {
                    "type": "tool_call",
                    "name": tc.name,
                    "summary": _summarize_tool_call(tc.name, tc.arguments),
                    "arguments": tc.arguments,
                }
                try:
                    raw_result = await client.call_tool(tc.name, tc.arguments)
                except Exception as exc:
                    raw_result = {
                        "error": {
                            "code": "TOOL_CALL_FAILED",
                            "message": f"Tool '{tc.name}' failed: {exc}",
                            "rule": "tool_availability",
                            "next_step": "Tell the user the lookup failed and offer a retry or simpler filter.",
                        }
                    }
                trimmed = trim_tool_result_for_model(tc.name, raw_result)
                yield {
                    "type": "tool_result",
                    "name": tc.name,
                    "summary": _summarize_tool_result(tc.name, raw_result),
                    "result": trimmed,
                }

                cards = _extract_cards(tc.name, raw_result)
                if cards:
                    yield {"type": "cards", "source_tool": tc.name, "cards": cards}

                if tc.name in ("add_to_cart", "view_cart") and "error" not in raw_result:
                    yield {"type": "cart_update", "cart": raw_result}

                if tc.name == "preview_order" and "error" not in raw_result:
                    gate.user_id = user["id"]
                    gate.on_preview(raw_result)
                    yield {"type": "preview", "preview": raw_result}
                    yield {"type": "gate", "gate_state": gate.to_dict()}

                convo.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": trimmed,
                    }
                )
            else:
                continue
            break

        if not final_reply:
            final_reply = "I reached the tool-call limit for this turn. Tell me what dish or limit to try next."

        yield {"type": "gate", "gate_state": gate.to_dict()}
        yield {"type": "text", "delta": final_reply}
        yield {
            "type": "done",
            "reply": final_reply,
            "gate_state": gate.to_dict(),
            "tool_calls": tool_call_count,
            "input_tokens": total_in,
            "output_tokens": total_out,
            "model": used_model_name,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }

    async def run_turn(self, **kwargs: Any) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        done: dict[str, Any] = {}
        async for evt in self.stream_turn(**kwargs):
            events.append(evt)
            if evt.get("type") == "done":
                done = evt
        return {"events": events, **done}
