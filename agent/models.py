from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from api.config import get_settings


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_part: dict[str, Any] | None = None


@dataclass
class ModelTurnResponse:
    text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model_name: str = "unknown"


class ModelAdapter(ABC):
    name: str = "base"

    @abstractmethod
    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelTurnResponse:
        raise NotImplementedError


class FakeModel(ModelAdapter):
    """Scripted model adapter for zero-token deterministic tests."""

    def __init__(self, responses: list[ModelTurnResponse]) -> None:
        self._responses = list(responses)
        self._idx = 0
        self.name = "fake-model"
        self.seen_tools: list[list[str]] = []
        self.seen_messages: list[list[dict[str, Any]]] = []

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelTurnResponse:
        self.seen_tools.append([t["name"] for t in tools])
        self.seen_messages.append(json.loads(json.dumps(messages)))
        if self._idx >= len(self._responses):
            return ModelTurnResponse(text="Done.", model_name=self.name)
        resp = self._responses[self._idx]
        self._idx += 1
        return resp


def _convert_schema_for_gemini(schema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {"type": "OBJECT", "properties": {}}
    props = {}
    for key, val in (schema.get("properties") or {}).items():
        t = val.get("type")
        if not t and "anyOf" in val:
            non_null = [a for a in val["anyOf"] if a.get("type") != "null"]
            t = non_null[0].get("type", "string") if non_null else "string"
        g_type = {
            "string": "STRING",
            "integer": "INTEGER",
            "number": "NUMBER",
            "boolean": "BOOLEAN",
            "array": "ARRAY",
            "object": "OBJECT",
        }.get(str(t).lower(), "STRING")
        prop: dict[str, Any] = {"type": g_type}
        if val.get("description"):
            prop["description"] = val["description"]
        props[key] = prop
    required = [r for r in (schema.get("required") or []) if r in props]
    out: dict[str, Any] = {"type": "OBJECT", "properties": props}
    if required:
        out["required"] = required
    return out


class GeminiAdapter(ModelAdapter):
    """Calls Gemini generateContent REST API with function calling."""

    def __init__(self, api_key: str, model: str = "gemini-3.5-flash-lite") -> None:
        self.api_key = api_key
        self.model = model
        self.name = f"gemini:{model}"

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelTurnResponse:
        contents: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role")
            if role == "user":
                contents.append({"role": "user", "parts": [{"text": str(m.get("content", ""))}]})
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                if m.get("content"):
                    parts.append({"text": str(m["content"])})
                for tc in m.get("tool_calls") or []:
                    if tc.get("raw_part"):
                        parts.append(tc["raw_part"])
                    else:
                        parts.append(
                            {"functionCall": {"name": tc["name"], "args": tc.get("arguments") or {}}}
                        )
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": m["name"],
                                    "response": {"result": m.get("content")},
                                }
                            }
                        ],
                    }
                )

        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 600},
        }
        if tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t["name"],
                            "description": t.get("description", ""),
                            "parameters": _convert_schema_for_gemini(t.get("parameters") or {}),
                        }
                        for t in tools
                    ]
                }
            ]

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers={"x-goog-api-key": self.api_key}, json=body)
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content", {}).get("parts") or []) if candidates else []
        text_parts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        for idx, p in enumerate(parts):
            if "text" in p and p["text"] and not p.get("thought"):
                text_parts.append(p["text"])
            if "functionCall" in p:
                fc = p["functionCall"]
                tool_calls.append(
                    ToolCallRequest(
                        id=f"gem_{idx}_{fc.get('name', 'tool')}",
                        name=fc.get("name", ""),
                        arguments=fc.get("args") or {},
                        raw_part=p,
                    )
                )
        usage = data.get("usageMetadata") or {}
        return ModelTurnResponse(
            text=" ".join(text_parts).strip(),
            tool_calls=tool_calls,
            input_tokens=int(usage.get("promptTokenCount") or 0),
            output_tokens=int(usage.get("candidatesTokenCount") or 0),
            model_name=self.name,
        )


class GroqAdapter(ModelAdapter):
    """Calls Groq OpenAI-compatible Chat Completions endpoint."""

    def __init__(self, api_key: str, model: str = "llama-3.3-70b-versatile") -> None:
        self.api_key = api_key
        self.model = model
        self.name = f"groq:{model}"

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelTurnResponse:
        oai_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for m in messages:
            role = m.get("role")
            if role == "tool":
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": m.get("tool_call_id", "call_0"),
                        "name": m.get("name", ""),
                        "content": json.dumps(m.get("content"), ensure_ascii=False),
                    }
                )
            elif role == "assistant" and m.get("tool_calls"):
                oai_messages.append(
                    {
                        "role": "assistant",
                        "content": m.get("content") or "",
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc.get("arguments") or {}),
                                },
                            }
                            for tc in m["tool_calls"]
                        ],
                    }
                )
            else:
                oai_messages.append({"role": role, "content": str(m.get("content", ""))})

        body: dict[str, Any] = {
            "model": self.model,
            "messages": oai_messages,
            "temperature": 0.2,
            "max_tokens": 600,
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                    },
                }
                for t in tools
            ]
            body["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls: list[ToolCallRequest] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                parsed_args = {}
            tool_calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"groq_{idx}",
                    name=fn.get("name", ""),
                    arguments=parsed_args if isinstance(parsed_args, dict) else {},
                )
            )
        usage = data.get("usage") or {}
        return ModelTurnResponse(
            text=(msg.get("content") or "").strip(),
            tool_calls=tool_calls,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            model_name=self.name,
        )


class LocalPlannerAdapter(ModelAdapter):
    """Deterministic local planner used when no GEMINI_API_KEY or GROQ_API_KEY is configured.

    It drives the exact same MCP tool loop (never touching place_order) so the full UI
    stays responsive and error-free out of the box before API keys are added.
    """

    def __init__(self) -> None:
        self.name = "local-planner"

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelTurnResponse:
        # Check what happened so far in this turn
        last_user = ""
        last_user_idx = -1
        for i, m in enumerate(messages):
            if m.get("role") == "user":
                last_user = str(m.get("content", "")).strip()
                last_user_idx = i
        turn_tools = [m for m in messages[last_user_idx + 1 :] if m.get("role") == "tool"]
        text_lower = last_user.lower()

        # The local model should still behave like a conversational assistant when
        # no paid model key is configured. Keep general questions away from the
        # commerce tools; only dish/order intents enter the planner below.
        if not turn_tools:
            greetings = {"hi", "hello", "hey", "good morning", "good afternoon", "good evening"}
            if text_lower.rstrip(".!?") in greetings:
                return ModelTurnResponse(
                    text="Hi, I’m Genie. I can chat, answer questions about Twiggy Genie, or help find a meal. What’s on your mind?",
                    model_name=self.name,
                )
            if any(
                phrase in text_lower
                for phrase in ("how should i cook", "how do i cook", "how to cook", "recipe for", "how to prepare")
            ):
                if "rice" in text_lower:
                    cooking_reply = "For plain rice, rinse it until the water runs mostly clear, then simmer it covered with water until tender. Let it rest covered for a few minutes before fluffing."
                elif "chicken" in text_lower and "curry" in text_lower:
                    cooking_reply = "For chicken curry, soften onion with ginger and garlic, stir in your spices, then brown the chicken. Add tomato or coconut milk and simmer until the chicken is fully cooked. Adjust the seasoning to taste."
                else:
                    cooking_reply = "Which dish are you cooking, and what ingredients do you have? I can suggest a simple way to prepare it."
                return ModelTurnResponse(
                    text=cooking_reply,
                    model_name=self.name,
                )
            if "eta" in text_lower or "arrival time" in text_lower or "delivery time" in text_lower:
                return ModelTurnResponse(
                    text="Delivery ETA is shown in minutes: the dish’s preparation time plus estimated travel minutes. Travel is estimated at 30 km/h from your saved location, or your city centre if you haven’t added a location.",
                    model_name=self.name,
                )
            if "allergen" in text_lower or "allergy" in text_lower:
                return ModelTurnResponse(
                    text="Twiggy checks dairy, gluten, soy, peanut, tree nut, egg, and shellfish flags. Other ingredients can’t be verified from this menu, so I won’t treat them as safe. You can manage your avoid list in Profile.",
                    model_name=self.name,
                )
            if any(phrase in text_lower for phrase in ("what can you do", "how does twiggy", "what is twiggy", "who are you")):
                return ModelTurnResponse(
                    text="I’m Genie, Twiggy’s food companion. I can talk with you, explain how the app works, help explore nearby places, and find meals that fit your saved preferences.",
                    model_name=self.name,
                )

        # Vague food requests -> ask one crisp clarifying question
        vague_phrases = {"something nice", "dinner", "lunch", "food", "hungry", "help", "hi", "hello", "hey"}
        if not turn_tools:
            food_terms = (
                "biryani", "dosa", "paneer", "dessert", "chinese", "curry", "rice", "spicy",
                "jain", "pizza", "burger", "momos", "noodles", "chicken", "prawn", "restaurant",
                "menu", "dish", "meal", "food", "order", "cart", "recommend", "suggest",
                "find", "search", "add", "nearby", "cuisine", "vegan", "veg", "nonveg", "dinner",
                "lunch", "hungry", "something nice",
            )
            food_intent = any(
                re.search(rf"\b{re.escape(term)}\b", text_lower) is not None
                for term in food_terms
            )
            if not food_intent:
                return ModelTurnResponse(
                    text="I can talk through that with you. I don’t have live web access for outside facts, but I can answer questions about Twiggy Genie, food, and meal planning. What would you like to explore?",
                    model_name=self.name,
                )
            if text_lower in vague_phrases or len(text_lower.split()) <= 2 and not any(
                k in text_lower for k in ("biryani", "dosa", "paneer", "dessert", "chinese", "curry", "rice", "spicy", "jain", "pizza", "burger")
            ):
                if "two" in text_lower or "double" in text_lower:
                    return ModelTurnResponse(
                        text="Your cart is empty right now. Which dish would you like two of?",
                        model_name=self.name,
                    )
                return ModelTurnResponse(
                    text="What are you in the mood for, and do you have a price limit for this order?",
                    model_name=self.name,
                )

            # Parse constraints from plain English
            args: dict[str, Any] = {"limit": 8}
            price_match = re.search(r"(?:under|below|max|budget|rs\.?|₹)\s*(\d{2,5})", text_lower)
            if price_match:
                args["max_price"] = int(price_match.group(1))
            eta_match = re.search(r"(?:in|within|under)\s*(\d{1,3})\s*(?:min|mins|minutes)", text_lower)
            if eta_match:
                args["max_eta"] = int(eta_match.group(1))
            if "spicy" in text_lower and "less spicy" not in text_lower and "mild" not in text_lower:
                args["min_spice"] = 3
            elif "less spicy" in text_lower or "mild" in text_lower or "light" in text_lower:
                args["max_spice"] = 2
            if "veg" in text_lower and "non" not in text_lower:
                args["veg_only"] = True

            for cuisine in ("south indian", "north indian", "chinese", "italian", "thai", "mexican", "bakery", "desserts"):
                if cuisine in text_lower:
                    args["cuisine"] = cuisine.title()
                    break

            for kw in ("biryani", "paneer", "dosa", "prawn", "egg fried rice", "fried rice", "rice", "curry", "dessert", "gulab", "cake", "momos", "noodles", "chicken"):
                if kw in text_lower:
                    args["query"] = kw
                    break

            return ModelTurnResponse(
                tool_calls=[ToolCallRequest(id="loc_search", name="search_restaurants", arguments=args)],
                model_name=self.name,
            )

        # After search_restaurants
        last_tool = turn_tools[-1]
        payload = last_tool.get("content") or {}
        if last_tool["name"] == "search_restaurants":
            results = payload.get("results") or []
            if not results:
                return ModelTurnResponse(
                    text="No safe open dishes matched every filter in your city. Try widening the budget, ETA, or dish keyword.",
                    model_name=self.name,
                )
            qty_match = re.search(r"\b(\d{1,2})\b", text_lower)
            qty = 1
            if "for two" in text_lower or "make it two" in text_lower:
                qty = 2
            elif qty_match and int(qty_match.group(1)) <= 20 and "under" not in text_lower[: qty_match.start() + 6]:
                candidate = int(qty_match.group(1))
                if not re.search(rf"(?:under|below|max|₹|rs\.?)\s*{candidate}", text_lower) and not re.search(rf"{candidate}\s*min", text_lower):
                    qty = max(1, candidate)

            pick = results[0]
            return ModelTurnResponse(
                tool_calls=[
                    ToolCallRequest(
                        id="loc_add",
                        name="add_to_cart",
                        arguments={"dish_id": pick["dish_id"], "quantity": qty, "replace_quantity": True},
                    )
                ],
                model_name=self.name,
            )

        if last_tool["name"] == "add_to_cart":
            if "error" in payload:
                err = payload["error"]
                return ModelTurnResponse(
                    text=f"Blocked by server rule: {err.get('message', 'Unable to add dish.')} {err.get('next_step', '')}".strip(),
                    model_name=self.name,
                )
            return ModelTurnResponse(
                tool_calls=[ToolCallRequest(id="loc_preview", name="preview_order", arguments={})],
                model_name=self.name,
            )

        if last_tool["name"] == "preview_order":
            if "error" in payload:
                err = payload["error"]
                return ModelTurnResponse(
                    text=f"{err.get('message', 'Could not preview order.')}",
                    model_name=self.name,
                )
            items = payload.get("items") or []
            item_desc = ", ".join(f"{it['quantity']}x {it['name']}" for it in items)
            rest = payload.get("restaurant_name", "the restaurant")
            total = payload.get("total", 0)
            eta = payload.get("eta_minutes", 0)
            hv = payload.get("requires_high_value_ack", False)
            warn = " This exceeds ₹2,000, so confirm twice to place it." if hv else ""
            if payload.get("over_budget"):
                warn += " Note: this is above your saved budget."
            return ModelTurnResponse(
                text=f"{item_desc} from {rest}, ₹{total} total (no fees or tax), about {eta} min at 30 km/h.{warn} Order it?",
                model_name=self.name,
            )

        return ModelTurnResponse(text="Ready when you are.", model_name=self.name)


def build_default_model() -> ModelAdapter:
    s = get_settings()
    if s.gemini_api_key:
        return GeminiAdapter(s.gemini_api_key, s.gemini_model)
    if s.groq_api_key:
        return GroqAdapter(s.groq_api_key, s.groq_model)
    return LocalPlannerAdapter()
