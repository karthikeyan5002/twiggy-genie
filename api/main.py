from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from agent.confirm_gate import ConfirmGateState

from api.auth import (
    authenticate_password,
    check_auth_rate_limit,
    check_eval_rate_limit,
    create_user_and_token,
    resolve_bearer_token,
    revoke_bearer_token,
    update_user_profile,
)
from api.config import get_settings
from api.db import get_db
from api.domain.commerce import (
    add_to_cart,
    clear_cart,
    get_restaurant_menu,
    list_restaurants,
    remove_from_cart,
    search_dishes_and_restaurants,
    view_cart,
)
from api.domain.errors import DomainError
from api.domain.eta import AVERAGE_SPEED_KMH, CITY_CENTRES
from api.domain.orders import (
    cancel_order,
    list_orders,
    place_order,
    preview_order,
    track_order,
)
from api.domain.places import find_nearby_places, geocode_area
from api.domain.recommendations import recommend_dishes
from api.mcp_server import DynamicMCPMount
from api.seed import seed_database

mcp_mount = DynamicMCPMount()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    db = get_db()
    supabase_managed = db.is_postgres and bool(get_settings().supabase_url)
    # Supabase's production schema is migration-managed; the runtime database
    # role only needs data access and must not need CREATE/ALTER privileges.
    if not supabase_managed:
        db.init_schema()
    with db.transaction() as tx:
        count = tx.fetchone("SELECT COUNT(*) AS n FROM restaurants")["n"]
    if int(count) == 0:
        seed_database(db, initialize_schema=not supabase_managed)
    server = mcp_mount.reset()
    async with server.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy Genie API",
    version="0.1.0",
    description="Safe food ordering commerce API, MCP server (/mcp), and Genie agent backend.",
    lifespan=lifespan,
)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(DomainError)
async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": exc.to_dict()})


def require_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    return resolve_bearer_token(authorization)


# ---- Request Schemas ----


class EvalTokenRequest(BaseModel):
    diet: str = Field(default="veg", description="veg | jain | eggetarian | nonveg")
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(default="Bengaluru")
    budget: int | None = Field(default=None, ge=0)
    address: str | None = Field(default=None)


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="Guest", max_length=80)
    city: str = Field(default="Bengaluru")
    address: str = Field(default="")
    diet: str = Field(default="veg")
    allergens: list[str] = Field(default_factory=list)
    budget: int | None = Field(default=None, ge=0)


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    city: str | None = None
    address: str | None = Field(default=None, max_length=240)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    diet: str | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, ge=0)
    clear_budget: bool = False


class AddCartItemRequest(BaseModel):
    dish_id: str
    quantity: int = 1
    replace_quantity: bool = False


class PlaceOrderRequest(BaseModel):
    confirmation_id: str | None = None
    high_value_ack: bool = False


class ChatRequest(BaseModel):
    message: str = Field(default="")
    action: str | None = Field(default=None, description="confirm | change | null")
    history: list[dict[str, Any]] = Field(default_factory=list)
    gate_state: dict[str, Any] = Field(default_factory=dict)


# ---- Health & Meta ----


@app.get("/health")
def health() -> dict[str, Any]:
    db = get_db()
    with db.transaction() as tx:
        rest_count = tx.fetchone("SELECT COUNT(*) AS n FROM restaurants")["n"]
        dish_count = tx.fetchone("SELECT COUNT(*) AS n FROM dishes")["n"]
    return {
        "status": "ok",
        "restaurants": int(rest_count),
        "dishes": int(dish_count),
        "sim_speed": get_settings().sim_speed,
        "eta_speed_kmh": AVERAGE_SPEED_KMH,
        "driver": "postgres" if db.is_postgres else "sqlite",
    }


@app.get("/api/meta")
def meta() -> dict[str, Any]:
    return {
        "cities": list(CITY_CENTRES.keys()),
        "diets": ["veg", "jain", "eggetarian", "nonveg"],
        "canonical_allergens": ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"],
        "eta_speed_kmh": AVERAGE_SPEED_KMH,
        "high_value_threshold": 2000,
    }


# ---- Auth & Eval Token ----


@app.post("/api/eval/token")
def eval_token(body: EvalTokenRequest, request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    check_eval_rate_limit(client_ip)
    user, token = create_user_and_token(
        display_name="Eval User",
        city=body.city,
        address=body.address or "",
        diet=body.diet,
        allergens=body.allergens,
        budget=body.budget,
        is_eval=True,
        label="eval",
    )
    return {"token": token, "user": user}


@app.post("/api/auth/signup")
def signup(body: SignupRequest, request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    check_auth_rate_limit(client_ip, "signup")
    user, token = create_user_and_token(
        email=body.email,
        password=body.password,
        display_name=body.display_name,
        city=body.city,
        address=body.address,
        diet=body.diet,
        allergens=body.allergens,
        budget=body.budget,
        is_eval=False,
        label="signup",
    )
    return {"token": token, "user": user}


@app.post("/api/auth/login")
def login(body: LoginRequest, request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    check_auth_rate_limit(client_ip, "login")
    user, token = authenticate_password(body.email, body.password)
    return {"token": token, "user": user}


@app.post("/api/auth/logout")
def logout(
    authorization: str | None = Header(default=None),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    revoked = revoke_bearer_token(authorization, user_id=user["id"])
    return {"ok": True, "revoked": revoked}


@app.get("/api/profile")
def get_profile(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return user


@app.patch("/api/profile")
def patch_profile(
    body: ProfileUpdateRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return update_user_profile(
        user["id"],
        display_name=body.display_name,
        city=body.city,
        address=body.address,
        lat=body.lat,
        lng=body.lng,
        diet=body.diet,
        allergens=body.allergens,
        budget=body.budget,
        clear_budget=body.clear_budget,
    )


# ---- Commerce ----


@app.get("/api/restaurants")
def api_restaurants(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    open_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=120),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    rows = list_restaurants(user, city=city, cuisine=cuisine, open_only=open_only, limit=limit)
    return {"count": len(rows), "restaurants": rows}


@app.get("/api/places/geocode")
def api_geocode_place(
    q: str = Query(..., min_length=2, max_length=140),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    _ = user
    return geocode_area(q)


@app.get("/api/places/nearby")
def api_nearby_places(
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    radius_m: int = Query(default=3000, ge=500, le=8000),
    include_osm: bool = Query(default=True),
    include_demo: bool = Query(default=True),
    limit: int = Query(default=24, ge=1, le=60),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return find_nearby_places(
        user,
        lat=lat,
        lng=lng,
        city=city,
        cuisine=cuisine,
        radius_m=radius_m,
        include_osm=include_osm,
        include_demo=include_demo,
        limit=limit,
    )


@app.get("/api/search")
def api_search(
    q: str | None = Query(default=None),
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    veg: bool | None = Query(default=None),
    max_price: int | None = Query(default=None, ge=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta: int | None = Query(default=None, ge=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    open_only: bool = Query(default=True),
    limit: int = Query(default=20, ge=1, le=50),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    rows = search_dishes_and_restaurants(
        user,
        query=q,
        city=city,
        cuisine=cuisine,
        veg_only=veg,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        min_spice=min_spice,
        max_spice=max_spice,
        open_only=open_only,
        respect_user_constraints=True,
        limit=limit,
    )
    return {"count": len(rows), "results": rows}


@app.get("/api/recommendations")
def api_recommendations(
    q: str | None = Query(default=None),
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    max_price: int | None = Query(default=None, ge=0),
    max_eta: int | None = Query(default=None, ge=0),
    limit: int = Query(default=8, ge=1, le=20),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return recommend_dishes(
        user,
        query=q,
        city=city,
        cuisine=cuisine,
        max_price=max_price,
        max_eta=max_eta,
        limit=limit,
    )


@app.get("/api/restaurants/{restaurant_id}/menu")
def api_menu(
    restaurant_id: str,
    safe_only: bool = Query(default=False),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return get_restaurant_menu(user, restaurant_id, safe_only=safe_only)


# ---- Cart ----


@app.get("/api/cart")
def api_get_cart(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return view_cart(user)


@app.post("/api/cart/items")
def api_add_cart_item(
    body: AddCartItemRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return add_to_cart(user, body.dish_id, body.quantity, replace_quantity=body.replace_quantity)


@app.delete("/api/cart/items/{dish_id}")
def api_remove_cart_item(
    dish_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return remove_from_cart(user, dish_id)


@app.delete("/api/cart")
def api_clear_cart(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return clear_cart(user)


# ---- Orders & SSE Tracking ----


@app.post("/api/orders/preview")
def api_preview_order(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    preview = preview_order(user)
    gate = ConfirmGateState(user_id=user["id"])
    gate.on_preview(preview)
    preview["gate_state"] = gate.to_dict()
    return preview


@app.post("/api/orders/place")
def api_place_order(
    body: PlaceOrderRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return place_order(
        user,
        body.confirmation_id,
        high_value_ack=body.high_value_ack,
        sim_speed=get_settings().sim_speed,
    )


@app.get("/api/orders")
def api_list_orders(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    rows = list_orders(user, sim_speed=get_settings().sim_speed)
    return {"count": len(rows), "orders": rows}


@app.get("/api/orders/{order_id}")
def api_get_order(order_id: str, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return track_order(user, order_id, sim_speed=get_settings().sim_speed)


@app.post("/api/orders/{order_id}/cancel")
def api_cancel_order(order_id: str, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return cancel_order(user, order_id, sim_speed=get_settings().sim_speed)


@app.get("/api/orders/{order_id}/stream")
async def api_stream_order(
    order_id: str,
    token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
) -> StreamingResponse:
    # Support both Authorization header and ?token= query param for browser EventSource.
    user = resolve_bearer_token(authorization or token)
    # Validate ownership before opening stream
    initial = track_order(user, order_id, sim_speed=get_settings().sim_speed)

    async def event_generator() -> AsyncIterator[str]:
        last_status: str | None = None
        current = initial
        for _ in range(120):
            if current["status"] != last_status:
                last_status = current["status"]
                yield f"event: status\ndata: {json.dumps(current, ensure_ascii=False)}\n\n"
            else:
                yield f"event: heartbeat\ndata: {json.dumps({'status': current['status'], 'elapsed_sim_minutes': current['elapsed_sim_minutes']})}\n\n"
            if current["status"] in ("DELIVERED", "CANCELLED"):
                break
            await asyncio.sleep(2.0)
            current = track_order(user, order_id, sim_speed=get_settings().sim_speed)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---- Genie Agent SSE Chat ----


@app.post("/api/chat")
async def api_chat(
    body: ChatRequest,
    authorization: str | None = Header(default=None),
) -> StreamingResponse:
    user = resolve_bearer_token(authorization)
    raw_token = authorization.strip() if authorization else ""
    if raw_token.lower().startswith("bearer "):
        raw_token = raw_token[7:].strip()

    from agent.genie import GenieAgent
    from agent.models import build_default_model

    model = build_default_model()
    agent = GenieAgent(model=model)

    async def stream_events() -> AsyncIterator[str]:
        async for evt in agent.stream_turn(
            user=user,
            bearer_token=raw_token,
            message=body.message,
            action=body.action,
            history=body.history,
            gate_state=body.gate_state,
        ):
            event_name = evt.get("type", "message")
            yield f"event: {event_name}\ndata: {json.dumps(evt, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Mount the authenticated MCP Streamable HTTP server at /mcp
app.mount("/mcp", mcp_mount)
