from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from api.config import get_settings
from api.domain.errors import DomainError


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


@dataclass
class ModelStreamEvent:
    kind: str  # "text_delta" | "response"
    delta: str = ""
    response: ModelTurnResponse | None = None


class ModelAdapter(ABC):
    name: str = "base"

    @abstractmethod
    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        http_client: httpx.AsyncClient | None = None,
    ) -> ModelTurnResponse:
        raise NotImplementedError

    async def generate_stream(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        http_client: httpx.AsyncClient | None = None,
    ) -> AsyncIterator[ModelStreamEvent]:
        """Default streaming wrapper around generate() for non-streaming adapters."""
        resp = await self.generate(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            http_client=http_client,
        )
        if resp.text and not resp.tool_calls:
            yield ModelStreamEvent(kind="text_delta", delta=resp.text)
        yield ModelStreamEvent(kind="response", response=resp)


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
        http_client: httpx.AsyncClient | None = None,
    ) -> ModelTurnResponse:
        self.seen_tools.append([t["name"] for t in tools])
        self.seen_messages.append(json.loads(json.dumps(messages)))
        if self._idx >= len(self._responses):
            return ModelTurnResponse(text="Done.", model_name=self.name)
        resp = self._responses[self._idx]
        self._idx += 1
        return resp


def _convert_messages_for_openai(
    system_prompt: str, messages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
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
    return oai_messages


def _convert_tools_for_openai(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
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


def _parse_tool_arguments(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if not raw_args or not str(raw_args).strip():
        return {}
    try:
        parsed = json.loads(str(raw_args))
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        raise ValueError(f"Malformed function-call JSON arguments: {str(raw_args)[:200]}")


class OpenAIAdapter(ModelAdapter):
    """Calls OpenAI Chat Completions API with function calling, reasoning_effort='none', and SSE streaming."""

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-6-luna",
        reasoning_effort: str = "none",
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.name = f"openai:{model}"

    def _build_body(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        stream: bool,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": _convert_messages_for_openai(system_prompt, messages),
            "reasoning_effort": self.reasoning_effort,
            "max_completion_tokens": 500,
            "stream": stream,
        }
        if stream:
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"] = _convert_tools_for_openai(tools)
            body["tool_choice"] = "auto"
        return body

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        http_client: httpx.AsyncClient | None = None,
    ) -> ModelTurnResponse:
        body = self._build_body(
            system_prompt=system_prompt, messages=messages, tools=tools, stream=False
        )
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=45.0)
        try:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers=headers,
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
        finally:
            if owns_client:
                await client.aclose()

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls: list[ToolCallRequest] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            parsed_args = _parse_tool_arguments(fn.get("arguments"))
            tool_calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"oai_{idx}",
                    name=fn.get("name", ""),
                    arguments=parsed_args,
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

    async def generate_stream(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        http_client: httpx.AsyncClient | None = None,
    ) -> AsyncIterator[ModelStreamEvent]:
        body = self._build_body(
            system_prompt=system_prompt, messages=messages, tools=tools, stream=True
        )
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=45.0)

        text_parts: list[str] = []
        tool_buffers: dict[int, dict[str, str]] = {}
        in_tok = 0
        out_tok = 0

        try:
            async with client.stream(
                "POST",
                "https://api.openai.com/v1/chat/completions",
                headers=headers,
                json=body,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    usage = chunk.get("usage")
                    if usage:
                        in_tok = int(usage.get("prompt_tokens") or in_tok)
                        out_tok = int(usage.get("completion_tokens") or out_tok)
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content_delta = delta.get("content")
                    if content_delta:
                        text_parts.append(content_delta)
                        yield ModelStreamEvent(kind="text_delta", delta=content_delta)
                    for tc_delta in delta.get("tool_calls") or []:
                        idx = int(tc_delta.get("index") or 0)
                        buf = tool_buffers.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if tc_delta.get("id"):
                            buf["id"] = str(tc_delta["id"])
                        fn = tc_delta.get("function") or {}
                        if fn.get("name"):
                            buf["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            buf["arguments"] += str(fn["arguments"])
        finally:
            if owns_client:
                await client.aclose()

        tool_calls: list[ToolCallRequest] = []
        for idx in sorted(tool_buffers.keys()):
            buf = tool_buffers[idx]
            parsed_args = _parse_tool_arguments(buf["arguments"])
            tool_calls.append(
                ToolCallRequest(
                    id=buf["id"] or f"oai_{idx}",
                    name=buf["name"],
                    arguments=parsed_args,
                )
            )
        yield ModelStreamEvent(
            kind="response",
            response=ModelTurnResponse(
                text="".join(text_parts).strip(),
                tool_calls=tool_calls,
                input_tokens=in_tok,
                output_tokens=out_tok,
                model_name=self.name,
            ),
        )


_COMPACT_GEMINI_TOOL_DESCS: dict[str, str] = {
    "search_restaurants": "Search safe open dishes/restaurants (user diet & allergens enforced).",
    "get_menu": "Get a restaurant's menu annotated with diet/allergen safety.",
    "add_to_cart": "Add a dish_id (qty 1-50) to cart; enforces rules.",
    "view_cart": "View current cart, total, ETA, budget, and >2000 flag.",
    "preview_order": "Validate cart & create 10-min confirmation_id. Does not place order.",
    "quick_order_preview": "One-step search+add+preview for a specific order request. Does not place order.",
    "track_order": "Track an order by order_id.",
    "cancel_order": "Cancel order_id if PLACED or ACCEPTED.",
    "recommend": "Recommend safe dishes with badge (popular/suggestion) and reason.",
    "search_nearby_places": "Find nearby OSM (discover only) and demo (orderable) places.",
}


def _convert_schema_for_gemini(schema: dict[str, Any], *, compact: bool = True) -> dict[str, Any]:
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
        if not compact and val.get("description"):
            prop["description"] = val["description"]
        props[key] = prop
    required = [r for r in (schema.get("required") or []) if r in props]
    out: dict[str, Any] = {"type": "OBJECT", "properties": props}
    if required:
        out["required"] = required
    return out


def _convert_tools_for_gemini(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    decls: list[dict[str, Any]] = []
    for t in tools:
        name = t["name"]
        desc = _COMPACT_GEMINI_TOOL_DESCS.get(name) or (t.get("description") or "").split(".")[0].strip()
        decls.append(
            {
                "name": name,
                "description": desc,
                "parameters": _convert_schema_for_gemini(t.get("parameters") or {}, compact=True),
            }
        )
    return decls


class GeminiAdapter(ModelAdapter):
    """Calls Gemini generateContent / streamGenerateContent REST API with connection pooling."""

    def __init__(self, api_key: str, model: str = "gemini-3.5-flash-lite") -> None:
        self.api_key = api_key
        self.model = model
        self.name = f"gemini:{model}"

    def _build_body(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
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
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 160,
                "thinkingConfig": {"thinkingLevel": "MINIMAL"},
            },
        }
        if tools:
            body["tools"] = [{"functionDeclarations": _convert_tools_for_gemini(tools)}]
        return body

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        http_client: httpx.AsyncClient | None = None,
    ) -> ModelTurnResponse:
        body = self._build_body(system_prompt=system_prompt, messages=messages, tools=tools)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=45.0)
        try:
            resp = await client.post(url, headers={"x-goog-api-key": self.api_key}, json=body)
            resp.raise_for_status()
            data = resp.json()
        finally:
            if owns_client:
                await client.aclose()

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

    async def generate_stream(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        http_client: httpx.AsyncClient | None = None,
    ) -> AsyncIterator[ModelStreamEvent]:
        body = self._build_body(system_prompt=system_prompt, messages=messages, tools=tools)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:streamGenerateContent?alt=sse"
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=45.0)
        text_parts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        in_tok = 0
        out_tok = 0

        try:
            async with client.stream(
                "POST",
                url,
                headers={"x-goog-api-key": self.api_key},
                json=body,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    usage = data.get("usageMetadata") or {}
                    if usage:
                        in_tok = int(usage.get("promptTokenCount") or in_tok)
                        out_tok = int(usage.get("candidatesTokenCount") or out_tok)
                    candidates = data.get("candidates") or []
                    parts = (candidates[0].get("content", {}).get("parts") or []) if candidates else []
                    for p in parts:
                        if "text" in p and p["text"] and not p.get("thought"):
                            text_parts.append(p["text"])
                            yield ModelStreamEvent(kind="text_delta", delta=p["text"])
                        if "functionCall" in p:
                            fc = p["functionCall"]
                            tool_calls.append(
                                ToolCallRequest(
                                    id=f"gem_{len(tool_calls)}_{fc.get('name', 'tool')}",
                                    name=fc.get("name", ""),
                                    arguments=fc.get("args") or {},
                                    raw_part=p,
                                )
                            )
        finally:
            if owns_client:
                await client.aclose()

        yield ModelStreamEvent(
            kind="response",
            response=ModelTurnResponse(
                text="".join(text_parts).strip(),
                tool_calls=tool_calls,
                input_tokens=in_tok,
                output_tokens=out_tok,
                model_name=self.name,
            ),
        )


class GroqAdapter(ModelAdapter):
    """Calls Groq OpenAI-compatible Chat Completions endpoint with connection pooling."""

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
        http_client: httpx.AsyncClient | None = None,
    ) -> ModelTurnResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": _convert_messages_for_openai(system_prompt, messages),
            "temperature": 0.2,
            "max_tokens": 500,
        }
        if tools:
            body["tools"] = _convert_tools_for_openai(tools)
            body["tool_choice"] = "auto"

        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=45.0)
        try:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
        finally:
            if owns_client:
                await client.aclose()

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls: list[ToolCallRequest] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            parsed_args = _parse_tool_arguments(fn.get("arguments"))
            tool_calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"groq_{idx}",
                    name=fn.get("name", ""),
                    arguments=parsed_args,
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
    """Deterministic local planner used when LLM_PROVIDER=local or no API key is configured."""

    def __init__(self) -> None:
        self.name = "local-planner"

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        http_client: httpx.AsyncClient | None = None,
    ) -> ModelTurnResponse:
        last_user = ""
        last_user_idx = -1
        for i, m in enumerate(messages):
            if m.get("role") == "user":
                last_user = str(m.get("content", "")).strip()
                last_user_idx = i
        turn_tools = [m for m in messages[last_user_idx + 1 :] if m.get("role") == "tool"]
        text_lower = last_user.lower()

        if not turn_tools:
            greetings = {"hi", "hello", "hey", "good morning", "good afternoon", "good evening"}
            if text_lower.rstrip(".!?") in greetings:
                return ModelTurnResponse(
                    text="Hi, I'm Genie. I can chat, answer questions about Twiggy Genie, or help find a meal. What's on your mind?",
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
                return ModelTurnResponse(text=cooking_reply, model_name=self.name)
            if "eta" in text_lower or "arrival time" in text_lower or "delivery time" in text_lower:
                return ModelTurnResponse(
                    text="Delivery ETA is shown in minutes: the dish's preparation time plus estimated travel minutes at 30 km/h from your saved location or city centre.",
                    model_name=self.name,
                )
            if "allergen" in text_lower or "allergy" in text_lower:
                return ModelTurnResponse(
                    text="Twiggy checks dairy, gluten, soy, peanut, tree nut, egg, and shellfish flags. Untracked allergens are flagged rather than assumed safe.",
                    model_name=self.name,
                )
            if any(phrase in text_lower for phrase in ("what can you do", "how does twiggy", "what is twiggy", "who are you")):
                return ModelTurnResponse(
                    text="I'm Genie, Twiggy's food companion. I can answer questions, explore nearby places, recommend safe dishes, and prepare orders for your confirmation.",
                    model_name=self.name,
                )

            vague_phrases = {"something nice", "dinner", "lunch", "food", "hungry", "help", "surprise me"}
            food_terms = (
                "biryani", "dosa", "paneer", "dessert", "chinese", "curry", "rice", "spicy",
                "jain", "pizza", "burger", "momos", "noodles", "chicken", "prawn", "restaurant",
                "menu", "dish", "meal", "food", "order", "cart", "recommend", "suggest",
                "find", "search", "add", "nearby", "cuisine", "veg", "nonveg", "dinner",
                "lunch", "hungry", "something nice",
            )
            if not any(re.search(rf"\b{re.escape(term)}\b", text_lower) for term in food_terms):
                return ModelTurnResponse(
                    text="I can help with Twiggy Genie, meal planning, or finding safe food nearby. What would you like to explore?",
                    model_name=self.name,
                )
            if text_lower in vague_phrases or (
                len(text_lower.split()) <= 2
                and not any(k in text_lower for k in ("biryani", "dosa", "paneer", "dessert", "chinese", "curry", "rice", "spicy", "jain", "pizza", "burger"))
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
            hv = " This exceeds ₹2,000, so confirm twice to place it." if payload.get("requires_high_value_ack") else ""
            if payload.get("over_budget"):
                hv += " Note: this is above your saved budget."
            return ModelTurnResponse(
                text=f"{item_desc} from {rest}, ₹{total} total (no fees or tax), about {eta} min at 30 km/h.{hv} Order it?",
                model_name=self.name,
            )

        return ModelTurnResponse(text="Ready when you are.", model_name=self.name)


def build_default_model(provider_override: str | None = None) -> ModelAdapter:
    """Select the model adapter strictly from LLM_PROVIDER (no silent provider switching)."""
    s = get_settings()
    explicit = (provider_override if provider_override is not None else s.llm_provider).strip().lower()

    if explicit:
        if explicit == "openai":
            if not s.openai_api_key:
                raise DomainError(
                    code="PROVIDER_NOT_CONFIGURED",
                    message="LLM_PROVIDER=openai is set, but OPENAI_API_KEY is missing.",
                    rule="provider_config",
                    next_step="Set OPENAI_API_KEY in the server environment or change LLM_PROVIDER.",
                    status_code=503,
                )
            return OpenAIAdapter(s.openai_api_key, s.openai_model)
        if explicit == "gemini":
            if not s.gemini_api_key:
                raise DomainError(
                    code="PROVIDER_NOT_CONFIGURED",
                    message="LLM_PROVIDER=gemini is set, but GEMINI_API_KEY is missing.",
                    rule="provider_config",
                    next_step="Set GEMINI_API_KEY in the server environment or change LLM_PROVIDER.",
                    status_code=503,
                )
            return GeminiAdapter(s.gemini_api_key, s.gemini_model)
        if explicit == "groq":
            if not s.groq_api_key:
                raise DomainError(
                    code="PROVIDER_NOT_CONFIGURED",
                    message="LLM_PROVIDER=groq is set, but GROQ_API_KEY is missing.",
                    rule="provider_config",
                    next_step="Set GROQ_API_KEY in the server environment or change LLM_PROVIDER.",
                    status_code=503,
                )
            return GroqAdapter(s.groq_api_key, s.groq_model)
        if explicit == "local":
            return LocalPlannerAdapter()
        raise DomainError(
            code="INVALID_PROVIDER",
            message=f"Unknown LLM_PROVIDER '{explicit}'.",
            rule="provider_config",
            next_step="Set LLM_PROVIDER to one of: openai, gemini, groq, local.",
            status_code=400,
        )

    # When LLM_PROVIDER is unset, preserve deterministic fallback priority.
    if s.gemini_api_key:
        return GeminiAdapter(s.gemini_api_key, s.gemini_model)
    if s.openai_api_key:
        return OpenAIAdapter(s.openai_api_key, s.openai_model)
    if s.groq_api_key:
        return GroqAdapter(s.groq_api_key, s.groq_model)
    return LocalPlannerAdapter()
