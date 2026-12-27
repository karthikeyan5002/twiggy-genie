from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from api.config import get_settings
from api.db import Database, get_db
from api.domain.commerce import _load_cart_in_tx, add_to_cart, search_dishes_and_restaurants
from api.domain.errors import DomainError
from api.domain.rules import (
    check_allergens,
    check_budget_warning,
    check_diet,
    check_quantity,
    check_restaurant_open,
    normalize_allergens,
    requires_high_value_ack,
)

ClockFn = Callable[[], datetime]
PREVIEW_TTL_MINUTES = 10

# Order lifecycle milestones in simulated minutes elapsed since placed_at.
ORDER_STAGES: list[tuple[float, str, str]] = [
    (0.0, "PLACED", "Order received by Twiggy."),
    (2.0, "ACCEPTED", "Restaurant accepted your order."),
    (5.0, "PREPARING", "Kitchen is preparing your dishes."),
    (18.0, "OUT_FOR_DELIVERY", "Rider picked up your order and is on the way."),
    (35.0, "DELIVERED", "Order delivered."),
]
CANCELLABLE_STATUSES = frozenset({"PLACED", "ACCEPTED"})


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def compute_cart_hash(cart: dict[str, Any]) -> str:
    canonical = {
        "restaurant_id": cart.get("restaurant_id"),
        "items": sorted(
            [
                {
                    "dish_id": item["dish_id"],
                    "quantity": int(item["quantity"]),
                    "unit_price": int(item["unit_price"]),
                }
                for item in cart.get("items", [])
            ],
            key=lambda x: x["dish_id"],
        ),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _revalidate_cart_against_profile(cart: dict[str, Any], user: dict[str, Any]) -> None:
    if not cart.get("items"):
        raise DomainError(
            code="EMPTY_CART",
            message="Your cart is empty.",
            rule="non_empty_cart",
            next_step="Add at least one dish to your cart before previewing or placing an order.",
            status_code=400,
        )
    check_restaurant_open(bool(cart.get("restaurant_is_open")), cart.get("restaurant_name") or "")
    for item in cart["items"]:
        check_diet(
            user.get("diet", "veg"),
            item["veg_type"],
            bool(item["jain_friendly"]),
            item["name"],
        )
        check_allergens(
            user.get("allergens") or [],
            item.get("allergens") or [],
            item["name"],
        )


def compute_order_status(
    placed_at_iso: str,
    cancelled_at_iso: str | None,
    *,
    now: datetime | None = None,
    sim_speed: float | None = None,
) -> tuple[str, float, list[dict[str, Any]]]:
    """Derive current order status deterministically from timestamps + SIM_SPEED."""
    current_time = now or _default_clock()
    speed = float(sim_speed if sim_speed is not None else get_settings().sim_speed)
    if speed <= 0:
        speed = 1.0
    placed_dt = _parse_iso(placed_at_iso)
    elapsed_real_min = max(0.0, (current_time - placed_dt).total_seconds() / 60.0)
    elapsed_sim_min = elapsed_real_min * speed

    if cancelled_at_iso:
        timeline = [
            {
                "status": "PLACED",
                "label": "Order placed",
                "reached": True,
                "at": placed_dt.isoformat(),
            },
            {
                "status": "CANCELLED",
                "label": "Order cancelled",
                "reached": True,
                "at": _parse_iso(cancelled_at_iso).isoformat(),
            },
        ]
        return "CANCELLED", round(elapsed_sim_min, 2), timeline

    status = "PLACED"
    timeline: list[dict[str, Any]] = []
    for threshold_min, stage, label in ORDER_STAGES:
        reached = elapsed_sim_min >= threshold_min
        if reached:
            status = stage
        stage_real_offset = threshold_min / speed
        stage_time = placed_dt + timedelta(minutes=stage_real_offset)
        timeline.append(
            {
                "status": stage,
                "label": label,
                "reached": reached,
                "at": stage_time.isoformat() if reached else None,
                "eta_at": stage_time.isoformat(),
            }
        )
    return status, round(elapsed_sim_min, 2), timeline


def preview_order(
    user: dict[str, Any],
    *,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
) -> dict[str, Any]:
    target_db = db or get_db()
    now_dt = clock()
    expires_dt = now_dt + timedelta(minutes=PREVIEW_TTL_MINUTES)

    with target_db.transaction(immediate=True) as tx:
        cart = _load_cart_in_tx(tx, user)
        _revalidate_cart_against_profile(cart, user)

        total = int(cart["total"])
        cart_hash = compute_cart_hash(cart)
        high_value = requires_high_value_ack(total)
        over_budget = check_budget_warning(total, user.get("budget"))
        preview_id = f"prv_{uuid.uuid4().hex[:16]}"
        profile_snapshot = {
            "diet": user.get("diet", "veg"),
            "allergens": user.get("allergens") or [],
            "budget": user.get("budget"),
            "city": user.get("city"),
            "address": user.get("address") or f"{user.get('city', 'Bengaluru')} city centre (default)",
        }

        tx.execute(
            """
            INSERT INTO previews
                (id, user_id, restaurant_id, cart_hash, items_snapshot_json, total, eta_minutes,
                 requires_high_value_ack, profile_snapshot_json, created_at, expires_at, used_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                preview_id,
                user["id"],
                cart["restaurant_id"],
                cart_hash,
                json.dumps(cart["items"]),
                total,
                int(cart["eta_minutes"]),
                1 if high_value else 0,
                json.dumps(profile_snapshot),
                now_dt.isoformat(),
                expires_dt.isoformat(),
            ),
        )

    warnings: list[str] = []
    if high_value:
        warnings.append(
            f"Order total ₹{total} exceeds ₹2,000. Explicit high-value confirmation is required before placing."
        )
    if over_budget:
        warnings.append(
            f"Order total ₹{total} exceeds your saved budget of ₹{user.get('budget')}."
        )

    return {
        "confirmation_id": preview_id,
        "restaurant_id": cart["restaurant_id"],
        "restaurant_name": cart["restaurant_name"],
        "items": cart["items"],
        "total": total,
        "delivery_fee": 0,
        "tax": 0,
        "eta_minutes": int(cart["eta_minutes"]),
        "delivery_address": profile_snapshot["address"],
        "delivery_city": profile_snapshot["city"],
        "cart_hash": cart_hash,
        "requires_high_value_ack": high_value,
        "over_budget": over_budget,
        "warnings": warnings,
        "expires_at": expires_dt.isoformat(),
        "next_step": (
            "Ask the user to confirm twice (total > ₹2,000), then call place_order with high_value_ack=true."
            if high_value
            else "Show this summary to the user and only call place_order after they explicitly say yes."
        ),
    }


def _serialize_order(
    row: dict[str, Any],
    restaurant_name: str | None,
    *,
    now: datetime,
    sim_speed: float | None = None,
) -> dict[str, Any]:
    status, elapsed_sim, timeline = compute_order_status(
        row["placed_at"], row.get("cancelled_at"), now=now, sim_speed=sim_speed
    )
    items = json.loads(row["items_snapshot_json"]) if isinstance(row["items_snapshot_json"], str) else row["items_snapshot_json"]
    return {
        "order_id": row["id"],
        "restaurant_id": row["restaurant_id"],
        "restaurant_name": restaurant_name,
        "items": items,
        "total": int(row["total"]),
        "eta_minutes": int(row["eta_minutes"]),
        "delivery_address": row["delivery_address"],
        "delivery_city": row["delivery_city"],
        "status": status,
        "elapsed_sim_minutes": elapsed_sim,
        "cancellable": status in CANCELLABLE_STATUSES,
        "high_value_acked": bool(row.get("high_value_acked")),
        "placed_at": row["placed_at"],
        "cancelled_at": row.get("cancelled_at"),
        "timeline": timeline,
    }


def place_order(
    user: dict[str, Any],
    confirmation_id: str | None,
    *,
    high_value_ack: bool = False,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
    sim_speed: float | None = None,
) -> dict[str, Any]:
    """Place an order by atomically consuming a valid, unused, unexpired confirmation_id."""
    if not confirmation_id or not str(confirmation_id).strip():
        raise DomainError(
            code="CONFIRMATION_REQUIRED",
            message="A valid confirmation_id from preview_order is required to place an order.",
            rule="confirmation_required",
            next_step="Call preview_order, show the summary to the user, and obtain explicit confirmation first.",
            status_code=400,
        )

    conf_id = str(confirmation_id).strip()
    target_db = db or get_db()
    now_dt = clock()
    now_iso = now_dt.isoformat()

    with target_db.transaction(immediate=True) as tx:
        # Always fetch the LATEST user profile from DB in case it changed after preview!
        fresh_user_row = tx.fetchone("SELECT * FROM users WHERE id = ?", (user["id"],))
        if not fresh_user_row:
            raise DomainError(
                code="USER_NOT_FOUND",
                message="Authenticated user no longer exists.",
                rule="auth_required",
                next_step="Sign in again.",
                status_code=401,
            )
        fresh_user = {
            **user,
            "diet": fresh_user_row["diet"],
            "allergens": json.loads(fresh_user_row["allergens_json"]),
            "budget": fresh_user_row["budget"],
            "city": fresh_user_row["city"],
            "address": fresh_user_row["address"] or f"{fresh_user_row['city']} city centre (default)",
            "lat": fresh_user_row["lat"],
            "lng": fresh_user_row["lng"],
        }

        cart = _load_cart_in_tx(tx, fresh_user)
        # Check preview existence/ownership FIRST so unauthorized/missing IDs never leak cart info.
        preview = tx.fetchone(
            "SELECT * FROM previews WHERE id = ? AND user_id = ?",
            (conf_id, user["id"]),
        )
        if not preview:
            raise DomainError(
                code="INVALID_CONFIRMATION",
                message="Confirmation ID was not found for your account.",
                rule="confirmation_ownership",
                next_step="Call preview_order to create a fresh confirmation ID.",
                status_code=400,
            )
        if preview.get("used_at") is not None:
            raise DomainError(
                code="CONFIRMATION_ALREADY_USED",
                message="This confirmation ID has already been used.",
                rule="confirmation_single_use",
                next_step="Call preview_order if you want to place a new order.",
                status_code=409,
            )
        if _parse_iso(preview["expires_at"]) <= now_dt:
            raise DomainError(
                code="CONFIRMATION_EXPIRED",
                message="This confirmation ID has expired (10 minute limit).",
                rule="confirmation_expiry",
                next_step="Call preview_order again to generate a fresh preview.",
                status_code=400,
            )

        # Re-validate current cart matches preview hash
        _revalidate_cart_against_profile(cart, fresh_user)
        current_hash = compute_cart_hash(cart)
        if current_hash != preview["cart_hash"]:
            raise DomainError(
                code="CART_CHANGED",
                message="Your cart changed after the preview was created.",
                rule="confirmation_cart_hash",
                next_step="Call preview_order again so the user confirms the updated cart.",
                status_code=409,
            )

        # High-value orders (> ₹2,000) require explicit acknowledgement
        if int(preview["total"]) > 2000 and not high_value_ack:
            raise DomainError(
                code="HIGH_VALUE_ACK_REQUIRED",
                message=f"Order total ₹{preview['total']} exceeds ₹2,000 and requires explicit high_value_ack=true.",
                rule="high_value_confirmation",
                next_step="Confirm with the user a second time before passing high_value_ack=true.",
                status_code=400,
            )

        # Single atomic consume update — guarantees exactly one concurrent caller wins!
        res = tx.execute(
            """
            UPDATE previews
            SET used_at = ?
            WHERE id = ?
              AND user_id = ?
              AND used_at IS NULL
              AND expires_at > ?
              AND cart_hash = ?
            """,
            (now_iso, conf_id, user["id"], now_iso, current_hash),
        )
        if res.rowcount != 1:
            raise DomainError(
                code="CONFIRMATION_ALREADY_USED",
                message="Confirmation ID could not be consumed because it was already used, expired, or superseded.",
                rule="confirmation_atomic_consume",
                next_step="Check your orders list or call preview_order for a new confirmation.",
                status_code=409,
            )

        order_id = f"ord_{uuid.uuid4().hex[:14]}"
        tx.execute(
            """
            INSERT INTO orders
                (id, user_id, restaurant_id, preview_id, items_snapshot_json, total, eta_minutes,
                 delivery_address, delivery_city, high_value_acked, placed_at, cancelled_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                order_id,
                user["id"],
                cart["restaurant_id"],
                conf_id,
                json.dumps(cart["items"]),
                int(cart["total"]),
                int(cart["eta_minutes"]),
                fresh_user["address"],
                fresh_user["city"],
                1 if high_value_ack else 0,
                now_iso,
            ),
        )
        tx.execute(
            """
            INSERT INTO order_events (id, order_id, user_id, event_type, message, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (f"evt_{uuid.uuid4().hex[:14]}", order_id, user["id"], "PLACED", "Order placed.", now_iso),
        )

        # Clear cart now that order is committed
        user_cart = tx.fetchone("SELECT id FROM carts WHERE user_id = ?", (user["id"],))
        if user_cart:
            tx.execute("DELETE FROM cart_items WHERE cart_id = ? AND user_id = ?", (user_cart["id"], user["id"]))
            tx.execute(
                "UPDATE carts SET restaurant_id = NULL, updated_at = ? WHERE id = ? AND user_id = ?",
                (now_iso, user_cart["id"], user["id"]),
            )

        order_row = tx.fetchone("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"]))
        assert order_row is not None
        return _serialize_order(order_row, cart["restaurant_name"], now=now_dt, sim_speed=sim_speed)


def list_orders(
    user: dict[str, Any],
    *,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
    sim_speed: float | None = None,
) -> list[dict[str, Any]]:
    target_db = db or get_db()
    now_dt = clock()
    with target_db.transaction() as tx:
        rows = tx.fetchall(
            """
            SELECT o.*, r.name AS restaurant_name
            FROM orders o
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.user_id = ?
            ORDER BY o.placed_at DESC
            """,
            (user["id"],),
        )
    return [_serialize_order(r, r.get("restaurant_name"), now=now_dt, sim_speed=sim_speed) for r in rows]


def track_order(
    user: dict[str, Any],
    order_id: str,
    *,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
    sim_speed: float | None = None,
) -> dict[str, Any]:
    target_db = db or get_db()
    now_dt = clock()
    with target_db.transaction() as tx:
        row = tx.fetchone(
            """
            SELECT o.*, r.name AS restaurant_name
            FROM orders o
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.id = ? AND o.user_id = ?
            """,
            (order_id.strip(), user["id"]),
        )
        if not row:
            raise DomainError(
                code="ORDER_NOT_FOUND",
                message=f"No order found with id '{order_id}' for your account.",
                rule="order_ownership",
                next_step="Verify the order_id from your orders list.",
                status_code=404,
            )
        events = tx.fetchall(
            "SELECT event_type, message, created_at FROM order_events WHERE order_id = ? AND user_id = ? ORDER BY created_at ASC",
            (row["id"], user["id"]),
        )
    payload = _serialize_order(row, row.get("restaurant_name"), now=now_dt, sim_speed=sim_speed)
    payload["events"] = events
    return payload


def cancel_order(
    user: dict[str, Any],
    order_id: str,
    *,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
    sim_speed: float | None = None,
) -> dict[str, Any]:
    target_db = db or get_db()
    now_dt = clock()
    now_iso = now_dt.isoformat()
    with target_db.transaction(immediate=True) as tx:
        row = tx.fetchone(
            """
            SELECT o.*, r.name AS restaurant_name
            FROM orders o
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.id = ? AND o.user_id = ?
            """,
            (order_id.strip(), user["id"]),
        )
        if not row:
            raise DomainError(
                code="ORDER_NOT_FOUND",
                message=f"No order found with id '{order_id}' for your account.",
                rule="order_ownership",
                next_step="Verify the order_id from your orders list.",
                status_code=404,
            )
        status, _, _ = compute_order_status(row["placed_at"], row.get("cancelled_at"), now=now_dt, sim_speed=sim_speed)
        if status == "CANCELLED":
            raise DomainError(
                code="ALREADY_CANCELLED",
                message="This order is already cancelled.",
                rule="cancel_idempotency",
                next_step="No further action is needed.",
                status_code=409,
            )
        if status not in CANCELLABLE_STATUSES:
            raise DomainError(
                code="CANCEL_NOT_ALLOWED",
                message=f"Cannot cancel an order that is already {status}.",
                rule="cancel_before_preparing",
                next_step="Orders can only be cancelled while PLACED or ACCEPTED.",
                status_code=409,
                details={"current_status": status},
            )
        tx.execute(
            "UPDATE orders SET cancelled_at = ? WHERE id = ? AND user_id = ?",
            (now_iso, row["id"], user["id"]),
        )
        tx.execute(
            """
            INSERT INTO order_events (id, order_id, user_id, event_type, message, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (f"evt_{uuid.uuid4().hex[:14]}", row["id"], user["id"], "CANCELLED", "Order cancelled by user.", now_iso),
        )
        updated = tx.fetchone("SELECT * FROM orders WHERE id = ? AND user_id = ?", (row["id"], user["id"]))
        assert updated is not None
        return _serialize_order(updated, row.get("restaurant_name"), now=now_dt, sim_speed=sim_speed)


def quick_order_preview(
    user: dict[str, Any],
    *,
    db: Database | None = None,
    clock: ClockFn = _default_clock,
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
    replace_quantity: bool = True,
) -> dict[str, Any]:
    """Safely search -> pick valid dish -> add_to_cart -> preview_order in one domain call.

    Reuses existing domain validators (diet, allergens, unverifiable allergens, is_open,
    single-restaurant cart, quantity bounds, cart hash, 10-min expiry, >₹2,000 flag).
    Never places an order.
    """
    check_quantity(quantity)
    norm_user_allergens = normalize_allergens(user.get("allergens") or [])
    if norm_user_allergens.unverifiable:
        unknown_list = sorted(norm_user_allergens.unverifiable)
        raise DomainError(
            code="UNVERIFIABLE_ALLERGEN",
            message=(
                f"Cannot verify dish safety for allergen(s): {', '.join(unknown_list)}. "
                "The menu dataset tracks only dairy, gluten, soy, peanut, tree_nut, egg, and shellfish."
            ),
            rule=f"allergen_unverifiable:{','.join(unknown_list)}",
            next_step="Remove the untracked allergen from your profile or confirm ingredients directly with the restaurant.",
            status_code=400,
            details={"unverifiable_allergens": unknown_list},
        )

    target_db = db or get_db()
    candidates = search_dishes_and_restaurants(
        user,
        db=target_db,
        query=query,
        city=city,
        cuisine=cuisine,
        veg_only=veg_only,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        min_spice=min_spice,
        max_spice=max_spice,
        open_only=True,
        respect_user_constraints=True,
        limit=8,
    )
    if not candidates:
        raise DomainError(
            code="NO_MATCHING_DISH",
            message="No safe open dish matched all requested filters.",
            rule="search_no_results",
            next_step="Widen the price limit, ETA, or keyword and try again.",
            status_code=404,
        )

    # Prefer candidate whose unit*qty stays within max_price if caller supplied max_price.
    selected = candidates[0]
    if max_price is not None and quantity > 1:
        within_total = [c for c in candidates if int(c["price"]) * int(quantity) <= int(max_price)]
        if within_total:
            selected = within_total[0]

    cart = add_to_cart(
        user,
        selected["dish_id"],
        quantity,
        db=target_db,
        clock=clock,
        replace_quantity=replace_quantity,
    )
    preview = preview_order(user, db=target_db, clock=clock)
    return {
        "selected": {
            "dish_id": selected["dish_id"],
            "dish_name": selected["dish_name"],
            "restaurant_id": selected["restaurant_id"],
            "restaurant_name": selected["restaurant_name"],
            "price": selected["price"],
            "eta_minutes": selected["eta_minutes"],
            "spice_level": selected["spice_level"],
            "veg_type": selected["veg_type"],
            "jain_friendly": selected["jain_friendly"],
            "allergens": selected["allergens"],
        },
        "alternatives_count": max(0, len(candidates) - 1),
        "cart": cart,
        "preview": preview,
    }
