from __future__ import annotations

import asyncio
import re
import time
import weakref
from contextlib import AsyncExitStack
from typing import Any, AsyncIterator

import httpx

_http_pools: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()


def _get_pooled_http_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _http_pools.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=45.0,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
        _http_pools[loop] = client
    return client

from agent.confirm_gate import ConfirmGateState, evaluate_user_reply
from agent.mcp_client import GenieMCPClient, peek_cached_tools
from agent.models import ModelAdapter
from agent.prompt import build_system_prompt

_HARD_BLOCK_ERROR_CODES = frozenset(
    {
        "ALLERGEN_CONFLICT",
        "DIET_CONFLICT",
        "UNVERIFIABLE_ALLERGEN",
        "RESTAURANT_CLOSED",
        "HIGH_VALUE_ACK_REQUIRED",
        "INVALID_QUANTITY",
        "NO_MATCHING_DISH",
        "SERVICE_UNAVAILABLE",
        "TOOL_CALL_FAILED",
    }
)

MAX_TOOL_CALLS_PER_TURN = 6
MAX_RESULT_ROWS = 8
MAX_CARDS_PER_EVENT = 6
MAX_HISTORY_MESSAGES = 6
MAX_HISTORY_CHARS = 400
STRIPPED_MODEL_TOOLS = frozenset({"place_order"})

# Explicit allow-list of side-effect-free operations eligible for concurrent asyncio.gather.
READ_ONLY_TOOLS = frozenset(
    {
        "search_restaurants",
        "search_nearby_places",
        "recommend",
        "get_menu",
        "view_cart",
        "track_order",
    }
)


def _deterministic_fast_reply(message: str, gate: ConfirmGateState) -> str | None:
    """Handle trivial zero-LLM turns in code (< 1 ms) when not in a preview flow."""
    if gate.status == "previewed":
        return None
    cleaned = re.sub(r"[!?.,]+$", "", (message or "").strip().lower()).strip()
    if not cleaned:
        return None
    if cleaned in {"hi", "hello", "hey", "good morning", "good afternoon", "good evening"}:
        return "Hi, I'm Genie. Ask for a meal, nearby places, recommendations, or anything about how Twiggy works."
    if cleaned in {"how do you calculate delivery time", "how does eta work", "how is eta calculated"}:
        return "ETA is dish prep time plus travel time at 30 km/h from your saved location or city centre."
    if cleaned in {"something nice", "surprise me"}:
        return "What cuisine or type of food are you in the mood for?"
    return None


def _synthesize_direct_reply(name: str, result: dict[str, Any]) -> str | None:
    """Format verified tool outputs directly in code, eliminating the 2nd LLM round trip."""
    if "error" in result:
        err = result["error"] or {}
        code = err.get("code")
        if code in ("SERVICE_UNAVAILABLE", "TOOL_CALL_FAILED"):
            msg = str(err.get("message") or f"Tool '{name}' is temporarily unavailable.").strip()
            nxt = str(err.get("next_step") or "Please try again shortly.").strip()
            return f"{msg} {nxt}".strip()
        if name in ("quick_order_preview", "add_to_cart") and code in _HARD_BLOCK_ERROR_CODES:
            msg = str(err.get("message") or "Blocked by server rule.").strip()
            nxt = str(err.get("next_step") or "").strip()
            return f"{msg} {nxt}".strip()
        return None
    if name == "quick_order_preview":
        prv = result.get("preview") or {}
        items = prv.get("items") or []
        if not items:
            return None
        item_desc = ", ".join(f"{it['quantity']}x {it['name']}" for it in items)
        rest = prv.get("restaurant_name") or "the restaurant"
        total = prv.get("total", 0)
        eta = prv.get("eta_minutes", 0)
        notes: list[str] = []
        if prv.get("requires_high_value_ack"):
            notes.append("This exceeds ₹2,000, so confirm twice to place it.")
        if prv.get("over_budget"):
            notes.append("This is above your saved budget.")
        extra = (" " + " ".join(notes)) if notes else ""
        return f"{item_desc} from {rest}, ₹{total} total (no fees or tax), about {eta} min at 30 km/h.{extra} Confirm to order?"
    if name == "preview_order":
        items = result.get("items") or []
        if not items:
            return None
        item_desc = ", ".join(f"{it['quantity']}x {it['name']}" for it in items)
        rest = result.get("restaurant_name") or "the restaurant"
        total = result.get("total", 0)
        eta = result.get("eta_minutes", 0)
        hv = " This exceeds ₹2,000, so confirm twice to place it." if result.get("requires_high_value_ack") else ""
        if result.get("over_budget"):
            hv += " This is above your saved budget."
        return f"{item_desc} from {rest}, ₹{total} total (no fees or tax), about {eta} min at 30 km/h.{hv} Confirm to order?"
    if name == "recommend":
        recs = result.get("recommendations") or []
        if not recs:
            return result.get("notice") or "No safe open dishes matched your profile right now."
        lines = [
            f"- {r.get('dish_name')} ({r.get('restaurant_name')}): {r.get('badge', 'suggestion')}, ₹{r.get('price')}, ~{r.get('eta_minutes')} min — {r.get('reason')}"
            for r in recs[:5]
        ]
        return "\n".join(lines)
    if name == "search_nearby_places":
        places = result.get("places") or []
        if not places:
            return result.get("warning") or "No nearby places found for this area."
        lines = []
        for p in places[:6]:
            cuisine = f"{p['cuisine']}, " if p.get("cuisine") else ""
            lines.append(f"- {p.get('name')} ({p.get('label')}): {cuisine}{p.get('distance_km')} km")
        warn = f"\n{result['warning']}" if result.get("warning") else ""
        return "\n".join(lines) + warn
    if name == "track_order":
        oid = result.get("order_id") or "order"
        status = result.get("status") or "UNKNOWN"
        rest = result.get("restaurant_name") or "the restaurant"
        eta = result.get("eta_minutes")
        eta_part = f", ETA ~{eta} min" if eta is not None else ""
        cancel_part = " Cancellable." if result.get("cancellable") else ""
        return f"Order {oid} from {rest} is {status}{eta_part}.{cancel_part}"
    if name == "cancel_order":
        oid = result.get("order_id") or "order"
        status = result.get("status") or "CANCELLED"
        return f"Order {oid} is now {status}."
    if name == "view_cart":
        items = result.get("items") or []
        if not items:
            return "Your cart is empty."
        item_desc = ", ".join(f"{it.get('quantity', 1)}x {it.get('name', 'item')}" for it in items)
        rest = result.get("restaurant_name") or "the restaurant"
        total = result.get("total", 0)
        eta = result.get("eta_minutes", 0)
        return f"Cart ({rest}): {item_desc}, ₹{total} total, about {eta} min."
    if name == "search_restaurants":
        if not (result.get("results") or []):
            return "No safe open dishes matched your filters. Try widening the budget, ETA, or dish keyword."
    return None


def _extract_direct_order_args(message: str, user: dict[str, Any], gate: ConfirmGateState) -> dict[str, Any] | None:
    """Match unambiguous single-intent order requests for zero-LLM quick_order_preview execution.

    Still executes through MCP -> api/domain/orders.py:quick_order_preview, preserving
    every diet, allergen, is_open, quantity, cart-hash, and human-confirmation rule.
    """
    if gate.status == "previewed":
        return None
    text = (message or "").strip().lower()
    if not text or "?" in text or len(text) > 120:
        return None
    if re.search(
        r"\b(?:allergic|allergy|without|instead|swap|change|cancel|recommend|suggest|nearby|how|what|why|when|where|from|prawn|milder|or|maybe|skip)\b"
        r"|real places|egg fried rice|less spicy",
        text,
    ):
        return None

    args: dict[str, Any] = {"quantity": 1}
    has_constraint = False

    price_m = re.search(r"(?:under|below|max|₹|rs\.?)\s*(\d{2,5})", text)
    if price_m:
        args["max_price"] = int(price_m.group(1))
        has_constraint = True
    eta_m = re.search(r"(?:in|within|under)\s*(\d{1,3})\s*(?:min|mins|minutes)", text)
    if eta_m:
        args["max_eta"] = int(eta_m.group(1))
        has_constraint = True
    if re.search(r"\bspicy\b", text):
        args["min_spice"] = 3
        has_constraint = True
    elif re.search(r"\b(?:mild|light)\b", text):
        args["max_spice"] = 2
        has_constraint = True
    if re.search(r"\b(?:veg|vegetarian)\b", text) and "non" not in text:
        args["veg_only"] = True
        has_constraint = True
    if "for two" in text:
        args["quantity"] = 2
        has_constraint = True
    else:
        qty_m = re.search(r"\b(?:order|get|want)\s+(\d{1,2})\b", text)
        if qty_m:
            args["quantity"] = int(qty_m.group(1))
            has_constraint = True

    for kw in (
        "chicken biryani", "paneer biryani", "veg biryani", "biryani",
        "masala dosa", "mysore masala dosa", "dosa", "kadai paneer",
        "paneer", "gulab jamun", "dessert", "noodles", "momos", "fried rice",
    ):
        if kw in text:
            args["query"] = kw
            has_constraint = True
            break

    explicit_order_cue = bool(re.search(r"\b(?:order|place|something spicy|find me)\b", text))
    if not has_constraint or (not explicit_order_cue and "query" not in args):
        return None
    if user.get("allergens") and "peanut" in text and "no peanut" not in text:
        return None
    return args


def _extract_direct_tool_call(
    message: str, user: dict[str, Any], gate: ConfirmGateState
) -> tuple[str, dict[str, Any]] | None:
    """Route unambiguous single-intent requests directly through MCP -> api/domain (0 LLM tokens).

    Nuanced, multi-clause, negation, allergy, or injection-like phrasing always stays on Gemini.
    """
    if gate.status == "previewed":
        return None
    raw = (message or "").strip()
    if not raw or len(raw) > 120:
        return None
    text = raw.lower()
    cleaned = re.sub(r"[!?.,]+$", "", text).strip()

    # Never bypass Gemini when extra constraints, negations, or allergen nuances appear
    if re.search(
        r"\b(?:allergic|allergy|without|instead|swap|change|cancel|no|not|skip|prawn|milder|or|maybe|and|because|why|how)\b"
        r"|egg fried rice|less spicy",
        text,
    ):
        pass
    else:
        if cleaned in {"view cart", "show cart", "show my cart", "what's in my cart", "whats in my cart", "my cart", "cart"}:
            return ("view_cart", {})
        if re.fullmatch(
            r"(?:what (?:real )?places are near me(?: right now)?|places near me|nearby places|show nearby places|restaurants near me)",
            cleaned,
        ):
            return ("search_nearby_places", {})
        rec_m = re.fullmatch(
            r"(?:what do you recommend|recommend(?: me)?(?: something| dishes| food)?|suggest(?: me)?(?: something| dishes| food)?)"
            r"(?: right now)?(?: (?:under|below|max|₹|rs\.?)\s*(\d{2,5}))?",
            cleaned,
        )
        if rec_m:
            args: dict[str, Any] = {}
            if rec_m.group(1):
                args["max_price"] = int(rec_m.group(1))
            return ("recommend", args)

    order_args = _extract_direct_order_args(message, user, gate)
    if order_args is not None:
        return ("quick_order_preview", order_args)
    return None


def _summarize_tool_call(name: str, args: dict[str, Any]) -> str:
    if name == "quick_order_preview":
        parts = []
        if args.get("query"):
            parts.append(str(args["query"]))
        if args.get("max_price") is not None:
            parts.append(f"<= ₹{args['max_price']}")
        if args.get("max_eta") is not None:
            parts.append(f"<= {args['max_eta']} min")
        suffix = f" ({', '.join(parts)})" if parts else ""
        return f"searched, added & previewed{suffix}"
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
    if name == "quick_order_preview":
        prv = result.get("preview") or {}
        hv = " · 2x confirm needed" if prv.get("requires_high_value_ack") else ""
        return f"preview ready: ₹{prv.get('total', 0)}, ~{prv.get('eta_minutes', 0)} min{hv}"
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
    if name == "quick_order_preview":
        sel = result.get("selected") or {}
        prv = result.get("preview") or {}
        return {
            "selected": {
                "dish_id": sel.get("dish_id"),
                "dish_name": sel.get("dish_name"),
                "restaurant_name": sel.get("restaurant_name"),
                "price": sel.get("price"),
                "eta_minutes": sel.get("eta_minutes"),
            },
            "alternatives_count": result.get("alternatives_count", 0),
            "preview": {
                "confirmation_id": prv.get("confirmation_id"),
                "total": prv.get("total"),
                "eta_minutes": prv.get("eta_minutes"),
                "requires_high_value_ack": prv.get("requires_high_value_ack"),
                "over_budget": prv.get("over_budget"),
                "items": prv.get("items"),
                "warnings": prv.get("warnings"),
            },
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


async def _safe_call_tool(client: Any, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], float]:
    t0 = time.perf_counter()
    try:
        raw_result = await client.call_tool(name, arguments)
    except Exception as exc:
        raw_result = {
            "error": {
                "code": "TOOL_CALL_FAILED",
                "message": f"Tool '{name}' failed: {exc}",
                "rule": "tool_availability",
                "next_step": "Tell the user the lookup failed and offer a retry or simpler filter.",
            }
        }
    return raw_result, round((time.perf_counter() - t0) * 1000.0, 2)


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
        auth_ms: float = 0.0,
    ) -> AsyncIterator[dict[str, Any]]:
        started = time.perf_counter()
        gate = ConfirmGateState.from_dict(gate_state, user["id"])
        total_in = 0
        total_out = 0
        tool_call_count = 0
        ttft_ms: float | None = None
        timings: dict[str, Any] = {
            "auth_ms": auth_ms,
            "mcp_connect_ms": 0.0,
            "mcp_connect_overlapped": False,
            "list_tools_ms": 0.0,
            "model_calls_ms": [],
            "tool_calls_ms": [],
            "parallel_batches": 0,
            "ttft_ms": None,
            "total_ms": 0.0,
        }

        def _mark_ttft() -> None:
            nonlocal ttft_ms
            if ttft_ms is None:
                ttft_ms = round((time.perf_counter() - started) * 1000.0, 2)
                timings["ttft_ms"] = ttft_ms

        def _finalize_timings() -> dict[str, Any]:
            timings["total_ms"] = round((time.perf_counter() - started) * 1000.0, 2)
            return timings

        # 1. Deterministic confirm gate BEFORE touching MCP or any LLM.
        decision = evaluate_user_reply(gate, message=message, action=action)

        if decision == "need_second_yes":
            reply = (
                f"This order is ₹{gate.total} (over ₹2,000). "
                "Please confirm once more to place it, or say what you want to change."
            )
            _mark_ttft()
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
                "timings": _finalize_timings(),
            }
            return

        # 2. Deterministic zero-LLM fast-path for trivial greetings / ETA FAQ / bare ambiguity.
        if decision == "pass_to_model" and not action:
            fast_reply = _deterministic_fast_reply(message, gate)
            if fast_reply is not None:
                _mark_ttft()
                yield {"type": "gate", "gate_state": gate.to_dict()}
                yield {"type": "text", "delta": fast_reply}
                yield {
                    "type": "done",
                    "reply": fast_reply,
                    "gate_state": gate.to_dict(),
                    "tool_calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "model": "fast-path",
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "timings": _finalize_timings(),
                }
                return

        # 3. Open ONE shared MCP session + ONE pooled HTTPX AsyncClient for the entire turn.
        # When tool schemas are already cached and we're heading to Gemini, overlap MCP connect()
        # with the first model call so general chat pays 0 ms and tool turns hide connect latency.
        async with AsyncExitStack() as stack:
            client = mcp_client or GenieMCPClient(bearer_token=bearer_token)
            connect_task: asyncio.Task[None] | None = None
            cached_tools: list[dict[str, Any]] | None = None
            direct_call = (
                _extract_direct_tool_call(message, user, gate)
                if (decision == "pass_to_model" and not action and self.model.name not in ("fake-model", "local-planner"))
                else None
            )

            if (
                decision == "pass_to_model"
                and direct_call is None
                and hasattr(client, "connect")
                and hasattr(client, "aclose")
                and hasattr(client, "mcp_url")
            ):
                cached_tools = peek_cached_tools(str(client.mcp_url))
                if cached_tools is not None:
                    ready_evt = asyncio.Event()
                    close_evt = asyncio.Event()
                    owner_err: list[BaseException] = []

                    async def _mcp_owner() -> None:
                        try:
                            await client.connect()
                            ready_evt.set()
                            await close_evt.wait()
                        except BaseException as exc:
                            owner_err.append(exc)
                            ready_evt.set()
                        finally:
                            try:
                                await client.aclose()
                            except Exception:
                                pass

                    owner_task = asyncio.create_task(_mcp_owner())
                    connect_task = owner_task
                    timings["mcp_connect_overlapped"] = True

                    async def _cleanup_overlapped() -> None:
                        close_evt.set()
                        if not ready_evt.is_set() and not owner_task.done():
                            owner_task.cancel()
                        try:
                            await owner_task
                        except (asyncio.CancelledError, Exception):
                            pass

                    stack.push_async_callback(_cleanup_overlapped)

            async def _ensure_connected() -> None:
                nonlocal connect_task
                if connect_task is not None:
                    t_wait = time.perf_counter()
                    await ready_evt.wait()
                    if owner_err:
                        raise owner_err[0]
                    timings["mcp_connect_ms"] = getattr(client, "connect_ms", None) or round(
                        (time.perf_counter() - t_wait) * 1000.0, 2
                    )
                    connect_task = None

            if connect_task is None and hasattr(client, "__aenter__") and hasattr(client, "__aexit__"):
                t_conn = time.perf_counter()
                client = await stack.enter_async_context(client)
                timings["mcp_connect_ms"] = getattr(client, "connect_ms", None) or round(
                    (time.perf_counter() - t_conn) * 1000.0, 2
                )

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
                result, call_ms = await _safe_call_tool(client, "place_order", args)
                timings["tool_calls_ms"].append({"name": "place_order", "ms": call_ms})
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

                _mark_ttft()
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
                    "timings": _finalize_timings(),
                }
                return

            # 3b. Direct zero-LLM path for unambiguous single-intent requests
            # (still executes strictly through MCP -> api/domain rules; orders stop at preview).
            if direct_call is not None:
                d_name, d_args = direct_call
                yield {
                    "type": "tool_call",
                    "name": d_name,
                    "summary": _summarize_tool_call(d_name, d_args),
                    "arguments": d_args,
                }
                tool_call_count += 1
                raw_res, call_ms = await _safe_call_tool(client, d_name, d_args)
                timings["tool_calls_ms"].append({"name": d_name, "ms": call_ms})
                trimmed = trim_tool_result_for_model(d_name, raw_res)
                yield {
                    "type": "tool_result",
                    "name": d_name,
                    "summary": _summarize_tool_result(d_name, raw_res),
                    "result": trimmed,
                }
                cards = _extract_cards(d_name, raw_res)
                if cards:
                    yield {"type": "cards", "source_tool": d_name, "cards": cards}
                direct_reply = _synthesize_direct_reply(d_name, raw_res)
                if direct_reply is not None:
                    if d_name == "quick_order_preview" and "error" not in raw_res:
                        if raw_res.get("cart"):
                            yield {"type": "cart_update", "cart": raw_res["cart"]}
                        prv = raw_res.get("preview")
                        if prv:
                            gate.user_id = user["id"]
                            gate.on_preview(prv)
                            yield {"type": "preview", "preview": prv}
                            yield {"type": "gate", "gate_state": gate.to_dict()}
                    elif d_name == "view_cart" and "error" not in raw_res:
                        yield {"type": "cart_update", "cart": raw_res}
                    _mark_ttft()
                    yield {"type": "text", "delta": direct_reply}
                    yield {
                        "type": "done",
                        "reply": direct_reply,
                        "gate_state": gate.to_dict(),
                        "tool_calls": tool_call_count,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "model": "direct-mcp",
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "timings": _finalize_timings(),
                    }
                    return
                # If direct MCP call returned a non-hard-block error, fall through to Gemini safely!

            pooled_http = _get_pooled_http_client()

            if cached_tools is not None:
                all_tools = cached_tools
                timings["list_tools_ms"] = 0.0
            else:
                t_list = time.perf_counter()
                all_tools = await client.list_tools()
                timings["list_tools_ms"] = round((time.perf_counter() - t_list) * 1000.0, 2)
            model_tools = [t for t in all_tools if t.get("name") not in STRIPPED_MODEL_TOOLS]

            system_prompt = build_system_prompt(user)
            convo: list[dict[str, Any]] = []
            for h in (history or [])[-MAX_HISTORY_MESSAGES:]:
                role = h.get("role")
                content = str(h.get("content") or "").strip()
                if role in ("user", "assistant") and content:
                    convo.append({"role": role, "content": content[:MAX_HISTORY_CHARS]})
            user_text = message.strip() if message.strip() else "I want to change the order."
            convo.append({"role": "user", "content": user_text})

            final_reply = ""
            streamed_any_text = False
            used_model_name = self.model.name

            for _step in range(MAX_TOOL_CALLS_PER_TURN + 1):
                t_model = time.perf_counter()
                resp = None
                step_text_emitted = False

                async for ev in self.model.generate_stream(
                    system_prompt=system_prompt,
                    messages=convo,
                    tools=model_tools,
                    http_client=pooled_http,
                ):
                    if ev.kind == "text_delta" and ev.delta:
                        _mark_ttft()
                        step_text_emitted = True
                        streamed_any_text = True
                        yield {"type": "text", "delta": ev.delta}
                    elif ev.kind == "response":
                        resp = ev.response

                timings["model_calls_ms"].append(round((time.perf_counter() - t_model) * 1000.0, 2))
                if resp is None:
                    final_reply = "Model returned an empty response. Please try again."
                    break

                used_model_name = resp.model_name
                total_in += resp.input_tokens
                total_out += resp.output_tokens

                if not resp.tool_calls:
                    final_reply = resp.text.strip() or "Tell me what you'd like to order."
                    if not step_text_emitted and final_reply:
                        _mark_ttft()
                        streamed_any_text = True
                        yield {"type": "text", "delta": final_reply}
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

                # Separate allowed calls (checking stripped place_order and tool cap first)
                runnable: list[Any] = []
                hit_cap = False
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
                        hit_cap = True
                        break
                    tool_call_count += 1
                    runnable.append(tc)

                if hit_cap and not runnable:
                    break

                # Announce tool progress immediately
                for tc in runnable:
                    yield {
                        "type": "tool_call",
                        "name": tc.name,
                        "summary": _summarize_tool_call(tc.name, tc.arguments),
                        "arguments": tc.arguments,
                    }

                # Ensure overlapped MCP session finished connecting before invoking any tool.
                await _ensure_connected()

                # Execute concurrently ONLY when every call is in the explicit READ_ONLY_TOOLS allow-list.
                can_parallel = len(runnable) > 1 and all(tc.name in READ_ONLY_TOOLS for tc in runnable)
                if can_parallel:
                    timings["parallel_batches"] += 1
                    outcomes = await asyncio.gather(
                        *[_safe_call_tool(client, tc.name, tc.arguments) for tc in runnable]
                    )
                else:
                    outcomes = []
                    for tc in runnable:
                        outcomes.append(await _safe_call_tool(client, tc.name, tc.arguments))

                # Preserve exact tool result ordering
                for tc, (raw_result, call_ms) in zip(runnable, outcomes):
                    timings["tool_calls_ms"].append({"name": tc.name, "ms": call_ms})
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

                    if tc.name == "quick_order_preview" and "error" not in raw_result:
                        if raw_result.get("cart"):
                            yield {"type": "cart_update", "cart": raw_result["cart"]}
                        prv = raw_result.get("preview")
                        if prv:
                            gate.user_id = user["id"]
                            gate.on_preview(prv)
                            yield {"type": "preview", "preview": prv}
                            yield {"type": "gate", "gate_state": gate.to_dict()}

                    convo.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "name": tc.name,
                            "content": trimmed,
                        }
                    )

                if hit_cap:
                    break

                # Eliminate the 2nd LLM synthesis round trip for single deterministic tool calls
                # (happy paths and hard safety blocks) where the verified payload has everything needed.
                if (
                    self.model.name != "fake-model"
                    and len(runnable) == 1
                ):
                    synthesized = _synthesize_direct_reply(runnable[0].name, outcomes[0][0])
                    if synthesized is not None:
                        final_reply = synthesized
                        break

            if not final_reply:
                final_reply = "I reached the tool-call limit for this turn. Tell me what dish or limit to try next."

            if not streamed_any_text:
                _mark_ttft()
                yield {"type": "text", "delta": final_reply}

            yield {"type": "gate", "gate_state": gate.to_dict()}
            yield {
                "type": "done",
                "reply": final_reply,
                "gate_state": gate.to_dict(),
                "tool_calls": tool_call_count,
                "input_tokens": total_in,
                "output_tokens": total_out,
                "model": used_model_name,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "timings": _finalize_timings(),
            }

    async def run_turn(self, **kwargs: Any) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        done: dict[str, Any] = {}
        async for evt in self.stream_turn(**kwargs):
            events.append(evt)
            if evt.get("type") == "done":
                done = evt
        return {"events": events, **done}
