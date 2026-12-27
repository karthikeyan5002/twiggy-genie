from __future__ import annotations

import contextvars
import json
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from api.auth import resolve_bearer_token
from api.config import get_settings
from api.domain.commerce import (
    add_to_cart as domain_add_to_cart,
    get_restaurant_menu as domain_get_menu,
    search_dishes_and_restaurants as domain_search,
    view_cart as domain_view_cart,
)
from api.domain.errors import DomainError
from api.domain.orders import (
    cancel_order as domain_cancel_order,
    place_order as domain_place_order,
    preview_order as domain_preview_order,
    quick_order_preview as domain_quick_order_preview,
    track_order as domain_track_order,
)
from api.domain.places import find_nearby_places as domain_nearby_places
from api.domain.recommendations import recommend_dishes as domain_recommend

_current_user: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "twiggy_mcp_current_user", default=None
)


def get_current_mcp_user() -> dict[str, Any]:
    user = _current_user.get()
    if not user:
        raise DomainError(
            code="UNAUTHORIZED",
            message="Missing or invalid bearer token.",
            rule="auth_required",
            next_step="Pass 'Authorization: Bearer <token>' when connecting to /mcp.",
            status_code=401,
        )
    return user


def _ok(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _err(exc: DomainError) -> str:
    return json.dumps({"error": exc.to_dict()}, ensure_ascii=False)


mcp = MCPServer(
    name="Twiggy Genie",
    version="0.1.0",
    instructions=(
        "Safe food ordering tools for Twiggy. Diet, allergen, availability, and confirmation "
        "rules are enforced on the server. User identity and delivery address come from the "
        "bearer token profile and are never tool arguments. Never call place_order until the "
        "user has seen the preview_order output and explicitly said yes."
    ),
)


@mcp.tool(
    name="search_restaurants",
    description=(
        "Search open dishes and restaurants filtered by query, cuisine, max price, min rating, "
        "max ETA (minutes), spice range (0-5), and city. Automatically excludes dishes that "
        "violate the authenticated user's diet or allergen profile. Returns at most 8 compact "
        "results with dish_id, dish_name, restaurant_id, restaurant_name, price, eta_minutes, "
        "spice_level, veg_type, jain_friendly, and allergens. Restaurant descriptions are never returned."
    ),
)
def tool_search_restaurants(
    query: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    veg_only: bool | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    open_only: bool = True,
    limit: int = 8,
) -> str:
    try:
        user = get_current_mcp_user()
        capped = max(1, min(int(limit or 8), 8))
        results = domain_search(
            user,
            query=query,
            city=city,
            cuisine=cuisine,
            veg_only=veg_only,
            max_price=max_price,
            min_rating=min_rating,
            max_eta=max_eta,
            min_spice=min_spice,
            max_spice=max_spice,
            open_only=open_only,
            respect_user_constraints=True,
            limit=capped,
        )
        compact = [
            {
                "dish_id": r["dish_id"],
                "dish_name": r["dish_name"],
                "restaurant_id": r["restaurant_id"],
                "restaurant_name": r["restaurant_name"],
                "cuisine": r["cuisine"],
                "price": r["price"],
                "eta_minutes": r["eta_minutes"],
                "spice_level": r["spice_level"],
                "veg_type": r["veg_type"],
                "jain_friendly": r["jain_friendly"],
                "allergens": r["allergens"],
                "rating": r["rating"],
                "is_open": r["is_open"],
            }
            for r in results
        ]
        return _ok({"count": len(compact), "results": compact})
    except DomainError as exc:
        return _err(exc)


@mcp.tool(
    name="get_menu",
    description=(
        "Fetch a restaurant's menu by restaurant_id (for example 'R001'). Returns compact "
        "restaurant metadata (without description) and dishes annotated with safe_for_user "
        "and unsafe_reasons based on the authenticated user's diet and allergens."
    ),
)
def tool_get_menu(restaurant_id: str, safe_only: bool = False) -> str:
    try:
        user = get_current_mcp_user()
        menu = domain_get_menu(user, restaurant_id, safe_only=safe_only)
        compact_dishes = [
            {
                "dish_id": d["dish_id"],
                "name": d["name"],
                "price": d["price"],
                "eta_minutes": d["eta_minutes"],
                "spice_level": d["spice_level"],
                "veg_type": d["veg_type"],
                "jain_friendly": d["jain_friendly"],
                "allergens": d["allergens"],
                "safe_for_user": d["safe_for_user"],
                "unsafe_reasons": d["unsafe_reasons"],
            }
            for d in menu["dishes"][:25]
        ]
        return _ok({"restaurant": menu["restaurant"], "dishes": compact_dishes})
    except DomainError as exc:
        return _err(exc)


@mcp.tool(
    name="add_to_cart",
    description=(
        "Add a dish (by dish_id, e.g. 'D0001') to the authenticated user's cart. "
        "Server enforces quantity (1-50), restaurant is_open, single-restaurant cart, "
        "diet allow-list, and allergen safety (including unknown allergen flagging). "
        "Returns the updated cart or a structured error naming the violated rule."
    ),
)
def tool_add_to_cart(dish_id: str, quantity: int = 1, replace_quantity: bool = False) -> str:
    try:
        user = get_current_mcp_user()
        cart = domain_add_to_cart(user, dish_id, quantity, replace_quantity=replace_quantity)
        return _ok(cart)
    except DomainError as exc:
        return _err(exc)


@mcp.tool(
    name="view_cart",
    description=(
        "View the authenticated user's current cart, including restaurant_id, restaurant_name, "
        "items, total rupees (no delivery fee or tax), ETA in minutes, budget status, "
        "and whether high-value double confirmation (> Rs 2,000) will be required."
    ),
)
def tool_view_cart() -> str:
    try:
        user = get_current_mcp_user()
        return _ok(domain_view_cart(user))
    except DomainError as exc:
        return _err(exc)


@mcp.tool(
    name="preview_order",
    description=(
        "Validate the current cart against all dietary, allergen, and open-restaurant rules "
        "and generate a single-use confirmation_id valid for 10 minutes. Does NOT place an order. "
        "Flags orders above Rs 2,000 (requires_high_value_ack=true) and budget overruns. "
        "Show the preview summary to the user and wait for explicit approval before ordering."
    ),
)
def tool_preview_order() -> str:
    try:
        user = get_current_mcp_user()
        return _ok(domain_preview_order(user))
    except DomainError as exc:
        return _err(exc)


@mcp.tool(
    name="place_order",
    description=(
        "Place an order by atomically consuming a confirmation_id returned by preview_order. "
        "IMPORTANT: May ONLY be called after the user has seen the preview summary and explicitly "
        "said yes. For totals above Rs 2,000, you must get a second explicit approval from the "
        "user and pass high_value_ack=true. Re-validates the user's current profile and cart hash."
    ),
)
def tool_place_order(confirmation_id: str, high_value_ack: bool = False) -> str:
    try:
        user = get_current_mcp_user()
        order = domain_place_order(
            user,
            confirmation_id,
            high_value_ack=high_value_ack,
            sim_speed=get_settings().sim_speed,
        )
        return _ok(order)
    except DomainError as exc:
        return _err(exc)


@mcp.tool(
    name="track_order",
    description=(
        "Track an order belonging to the authenticated user by order_id. "
        "Status (PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED, CANCELLED) "
        "is computed deterministically from placed_at and SIM_SPEED."
    ),
)
def tool_track_order(order_id: str) -> str:
    try:
        user = get_current_mcp_user()
        return _ok(domain_track_order(user, order_id, sim_speed=get_settings().sim_speed))
    except DomainError as exc:
        return _err(exc)


@mcp.tool(
    name="cancel_order",
    description=(
        "Cancel an order belonging to the authenticated user by order_id. "
        "Only permitted while status is PLACED or ACCEPTED; refused once PREPARING or later."
    ),
)
def tool_cancel_order(order_id: str) -> str:
    try:
        user = get_current_mcp_user()
        return _ok(domain_cancel_order(user, order_id, sim_speed=get_settings().sim_speed))
    except DomainError as exc:
        return _err(exc)


def tool_recommend(
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    max_price: int | None = None,
    max_eta: int | None = None,
    limit: int = 6,
) -> str:
    try:
        user = get_current_mcp_user()
        capped = max(1, min(int(limit or 6), 8))
        return _ok(
            domain_recommend(
                user,
                query=query,
                city=city,
                cuisine=cuisine,
                max_price=max_price,
                max_eta=max_eta,
                limit=capped,
            )
        )
    except DomainError as exc:
        return _err(exc)


def tool_quick_order_preview(
    query: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    veg_only: bool | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    quantity: int = 1,
) -> str:
    try:
        user = get_current_mcp_user()
        return _ok(
            domain_quick_order_preview(
                user,
                query=query,
                cuisine=cuisine,
                city=city,
                veg_only=veg_only,
                max_price=max_price,
                min_rating=min_rating,
                max_eta=max_eta,
                min_spice=min_spice,
                max_spice=max_spice,
                quantity=quantity,
            )
        )
    except DomainError as exc:
        return _err(exc)


def tool_search_nearby_places(
    city: str | None = None,
    cuisine: str | None = None,
    radius_m: int = 3000,
    include_osm: bool = True,
    limit: int = 8,
) -> str:
    try:
        user = get_current_mcp_user()
        capped = max(1, min(int(limit or 8), 8))
        res = domain_nearby_places(
            user,
            city=city,
            cuisine=cuisine,
            radius_m=radius_m,
            include_osm=include_osm,
            include_demo=True,
            limit=capped,
        )
        return _ok(res)
    except DomainError as exc:
        return _err(exc)


class BearerAuthMCPMiddleware:
    """Enforces bearer token authentication on every HTTP request to /mcp."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        auth_header = headers.get("authorization")
        try:
            user = resolve_bearer_token(auth_header)
        except DomainError as exc:
            response = JSONResponse({"error": exc.to_dict()}, status_code=401)
            await response(scope, receive, send)
            return

        token_ctx = _current_user.set(user)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_user.reset(token_ctx)


def create_mcp_server() -> MCPServer:
    """Create a fresh MCPServer instance with all 8 Twiggy Genie tools registered."""
    server = MCPServer(
        name="Twiggy Genie",
        version="0.1.0",
        instructions=(
            "Safe food ordering tools for Twiggy. Diet, allergen, availability, and confirmation "
            "rules are enforced on the server. User identity and delivery address come from the "
            "bearer token profile and are never tool arguments. Never call place_order until the "
            "user has seen the preview_order output and explicitly said yes."
        ),
    )

    server.tool(
        name="search_restaurants",
        description=(
            "Search open dishes and restaurants filtered by query, cuisine, max price, min rating, "
            "max ETA (minutes), spice range (0-5), and city. Automatically excludes dishes that "
            "violate the authenticated user's diet or allergen profile. Returns at most 8 compact "
            "results with dish_id, dish_name, restaurant_id, restaurant_name, price, eta_minutes, "
            "spice_level, veg_type, jain_friendly, and allergens. Restaurant descriptions are never returned."
        ),
    )(tool_search_restaurants)

    server.tool(
        name="get_menu",
        description=(
            "Fetch a restaurant's menu by restaurant_id (for example 'R001'). Returns compact "
            "restaurant metadata (without description) and dishes annotated with safe_for_user "
            "and unsafe_reasons based on the authenticated user's diet and allergens."
        ),
    )(tool_get_menu)

    server.tool(
        name="add_to_cart",
        description=(
            "Add a dish (by dish_id, e.g. 'D0001') to the authenticated user's cart. "
            "Server enforces quantity (1-50), restaurant is_open, single-restaurant cart, "
            "diet allow-list, and allergen safety (including unknown allergen flagging). "
            "Returns the updated cart or a structured error naming the violated rule."
        ),
    )(tool_add_to_cart)

    server.tool(
        name="view_cart",
        description=(
            "View the authenticated user's current cart, including restaurant_id, restaurant_name, "
            "items, total rupees (no delivery fee or tax), ETA in minutes, budget status, "
            "and whether high-value double confirmation (> Rs 2,000) will be required."
        ),
    )(tool_view_cart)

    server.tool(
        name="preview_order",
        description=(
            "Validate the current cart against all dietary, allergen, and open-restaurant rules "
            "and generate a single-use confirmation_id valid for 10 minutes. Does NOT place an order. "
            "Flags orders above Rs 2,000 (requires_high_value_ack=true) and budget overruns. "
            "Show the preview summary to the user and wait for explicit approval before ordering."
        ),
    )(tool_preview_order)

    server.tool(
        name="place_order",
        description=(
            "Place an order by atomically consuming a confirmation_id returned by preview_order. "
            "IMPORTANT: May ONLY be called after the user has seen the preview summary and explicitly "
            "said yes. For totals above Rs 2,000, you must get a second explicit approval from the "
            "user and pass high_value_ack=true. Re-validates the user's current profile and cart hash."
        ),
    )(tool_place_order)

    server.tool(
        name="track_order",
        description=(
            "Track an order belonging to the authenticated user by order_id. "
            "Status (PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED, CANCELLED) "
            "is computed deterministically from placed_at and SIM_SPEED."
        ),
    )(tool_track_order)

    server.tool(
        name="cancel_order",
        description=(
            "Cancel an order belonging to the authenticated user by order_id. "
            "Only permitted while status is PLACED or ACCEPTED; refused once PREPARING or later."
        ),
    )(tool_cancel_order)

    server.tool(
        name="recommend",
        description=(
            "Recommend safe, orderable dishes ranked by distance, opening hours, diet, allergens, "
            "budget, user order history, and time of day. Labels a dish 'popular' ONLY when real "
            "order history meets the threshold; otherwise labels it 'suggestion'. Returns a plain "
            "one-line reason per item and never includes restaurant descriptions."
        ),
    )(tool_recommend)

    server.tool(
        name="quick_order_preview",
        description=(
            "Fast single-step safe order builder for sufficiently specific food requests. "
            "Searches open safe dishes, selects a valid match, adds it to the cart, and generates "
            "a 10-minute confirmation preview using all server rules (diet, allergens, is_open, "
            "single-restaurant cart, quantity 1-50, cart hash, > Rs 2,000 flag). "
            "Does NOT place the order; always wait for explicit user approval after showing the preview."
        ),
    )(tool_quick_order_preview)

    server.tool(
        name="search_nearby_places",
        description=(
            "Find nearby food places sorted by distance using the authenticated user's location. "
            "Combines real OpenStreetMap places (marked orderable=false, label='Discover only', "
            "no invented menus or ratings) with demo catalog places (marked orderable=true, "
            "label='Demo (orderable)'). Treats map names/tags as untrusted data."
        ),
    )(tool_search_nearby_places)

    return server


def build_mcp_runtime() -> tuple[MCPServer, ASGIApp]:
    server = create_mcp_server()
    starlette_app = server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return server, BearerAuthMCPMiddleware(starlette_app)


class DynamicMCPMount:
    """Allows FastAPI lifespan to restart cleanly across repeated test runs."""

    def __init__(self) -> None:
        self.server: MCPServer | None = None
        self.asgi_app: ASGIApp | None = None

    def reset(self) -> MCPServer:
        server, asgi_app = build_mcp_runtime()
        self.server = server
        self.asgi_app = asgi_app
        return server

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.asgi_app is None:
            self.reset()
        assert self.asgi_app is not None
        await self.asgi_app(scope, receive, send)


# Module-level alias preserved for simple imports
mcp_mount = DynamicMCPMount()

