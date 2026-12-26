from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any

import httpx

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from api.config import get_settings
from api.db import Database, get_db
from api.domain.errors import DomainError
from api.domain.eta import CITY_CENTRES, resolve_user_location
from api.domain.rules import normalize_allergens, normalize_diet

_ph = PasswordHasher()
_rate_lock = Lock()
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def hash_token(raw_token: str) -> str:
    pepper = get_settings().token_pepper
    return hmac.new(pepper.encode("utf-8"), raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_token() -> str:
    return f"tg_{secrets.token_urlsafe(32)}"


def _check_rate_limit(scope: str, key: str, limit: int, window_seconds: float = 60.0) -> None:
    now = time.monotonic()
    bucket_key = f"{scope}:{key or 'unknown'}"
    with _rate_lock:
        bucket = _rate_buckets[bucket_key]
        while bucket and now - bucket[0] > window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            raise DomainError(
                code="RATE_LIMITED",
                message=f"Too many {scope} requests (limit {limit}/minute).",
                rule=f"{scope}_rate_limit",
                next_step="Wait a minute and try again.",
                status_code=429,
            )
        bucket.append(now)


def reset_rate_limits() -> None:
    """Clear in-memory rate limit buckets (used by tests)."""
    with _rate_lock:
        _rate_buckets.clear()


def check_eval_rate_limit(client_ip: str) -> None:
    _check_rate_limit("eval_token", client_ip, get_settings().eval_token_rate_limit)


def check_auth_rate_limit(client_ip: str, action: str = "login") -> None:
    _check_rate_limit(f"auth_{action}", client_ip, get_settings().auth_rate_limit)


def _compute_token_expiry(is_eval: bool, now: datetime) -> str:
    settings = get_settings()
    hours = settings.eval_token_ttl_hours if is_eval else settings.session_token_ttl_hours
    hours = max(1, int(hours))
    return (now + timedelta(hours=hours)).isoformat()


def serialize_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "email": row.get("email"),
        "display_name": row.get("display_name") or "Guest",
        "city": row["city"],
        "address": row.get("address") or f"{row['city']} city centre (default)",
        "lat": row.get("lat"),
        "lng": row.get("lng"),
        "diet": row["diet"],
        "allergens": json.loads(row["allergens_json"]) if isinstance(row.get("allergens_json"), str) else (row.get("allergens") or []),
        "budget": row.get("budget"),
        "is_eval": bool(row.get("is_eval")),
        "created_at": row["created_at"],
    }


def _clean_city(city: str | None) -> str:
    if not city:
        return "Bengaluru"
    normalized = city.strip().lower()
    for canonical in CITY_CENTRES:
        if canonical.lower() == normalized:
            return canonical
    return city.strip()


def _validate_coords(lat: float | None, lng: float | None) -> tuple[float | None, float | None]:
    if lat is None and lng is None:
        return None, None
    if lat is None or lng is None:
        raise DomainError(
            code="INVALID_COORDINATES",
            message="Provide both latitude and longitude together.",
            rule="coordinate_validation",
            next_step="Send both lat (-90 to 90) and lng (-180 to 180), or omit both.",
            status_code=422,
        )
    if not (-90.0 <= float(lat) <= 90.0) or not (-180.0 <= float(lng) <= 180.0):
        raise DomainError(
            code="INVALID_COORDINATES",
            message="Coordinates are out of valid bounds.",
            rule="coordinate_validation",
            next_step="Latitude must be between -90 and 90; longitude between -180 and 180.",
            status_code=422,
        )
    return float(lat), float(lng)


def _clean_allergens_list(allergens: list[str] | None) -> list[str]:
    if not allergens:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in allergens:
        s = str(raw).strip().lower()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    normalize_allergens(out)
    return out


def _extract_raw_token(raw_header: str | None) -> str:
    if not raw_header or not raw_header.strip():
        raise DomainError(
            code="UNAUTHORIZED",
            message="Missing bearer token.",
            rule="auth_required",
            next_step="Include 'Authorization: Bearer <token>' in the request header.",
            status_code=401,
        )
    token = raw_header.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise DomainError(
            code="UNAUTHORIZED",
            message="Empty bearer token.",
            rule="auth_required",
            next_step="Provide a valid bearer token.",
            status_code=401,
        )
    return token


def create_user_and_token(
    *,
    db: Database | None = None,
    email: str | None = None,
    password: str | None = None,
    display_name: str = "Guest",
    city: str = "Bengaluru",
    address: str = "",
    lat: float | None = None,
    lng: float | None = None,
    diet: str = "veg",
    allergens: list[str] | None = None,
    budget: int | None = None,
    is_eval: bool = False,
    label: str = "session",
    expires_at: str | None = None,
) -> tuple[dict[str, Any], str]:
    target_db = db or get_db()
    clean_diet = normalize_diet(diet)
    clean_city = _clean_city(city)
    clean_allergens = _clean_allergens_list(allergens)
    v_lat, v_lng = _validate_coords(lat, lng)
    resolved_lat, resolved_lng = (
        (v_lat, v_lng) if (v_lat is not None and v_lng is not None) else resolve_user_location(clean_city)
    )
    clean_address = address.strip() if address and address.strip() else f"{clean_city} city centre (default)"

    if budget is not None and budget < 0:
        raise DomainError(
            code="INVALID_BUDGET",
            message="Budget cannot be negative.",
            rule="budget_validation",
            next_step="Pass a positive rupee budget or omit it.",
            status_code=422,
        )

    user_id = f"u_{uuid.uuid4().hex[:16]}"
    token_id = f"tok_{uuid.uuid4().hex[:16]}"
    raw_token = generate_token()
    tok_hash = hash_token(raw_token)
    now_dt = utc_now()
    now_iso = now_dt.isoformat()
    tok_expires = expires_at if expires_at is not None else _compute_token_expiry(is_eval, now_dt)
    pw_hash = hash_password(password) if password is not None else None
    norm_email = email.strip().lower() if email else None

    with target_db.transaction(immediate=True) as tx:
        if norm_email:
            existing = tx.fetchone("SELECT id FROM users WHERE email = ?", (norm_email,))
            if existing:
                raise DomainError(
                    code="EMAIL_EXISTS",
                    message="An account with that email already exists.",
                    rule="unique_email",
                    next_step="Sign in with your password instead.",
                    status_code=409,
                )
        tx.execute(
            """
            INSERT INTO users
                (id, email, password_hash, display_name, city, address, lat, lng, diet, allergens_json, budget, is_eval, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                norm_email,
                pw_hash,
                display_name.strip() or "Guest",
                clean_city,
                clean_address,
                resolved_lat,
                resolved_lng,
                clean_diet,
                json.dumps(clean_allergens),
                budget,
                1 if is_eval else 0,
                now_iso,
            ),
        )
        tx.execute(
            """
            INSERT INTO tokens (id, user_id, token_hash, label, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (token_id, user_id, tok_hash, label, now_iso, tok_expires),
        )
        row = tx.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
    assert row is not None
    return serialize_user(row), raw_token


def authenticate_password(
    email: str,
    password: str,
    db: Database | None = None,
    *,
    expires_at: str | None = None,
) -> tuple[dict[str, Any], str]:
    target_db = db or get_db()
    norm_email = email.strip().lower()
    now_dt = utc_now()
    tok_expires = expires_at if expires_at is not None else _compute_token_expiry(False, now_dt)
    with target_db.transaction(immediate=True) as tx:
        row = tx.fetchone("SELECT * FROM users WHERE email = ?", (norm_email,))
        if not row or not row.get("password_hash") or not verify_password(password, row["password_hash"]):
            raise DomainError(
                code="INVALID_CREDENTIALS",
                message="Email or password is incorrect.",
                rule="auth_login",
                next_step="Double-check your email and password, or create a new account.",
                status_code=401,
            )
        token_id = f"tok_{uuid.uuid4().hex[:16]}"
        raw_token = generate_token()
        tx.execute(
            """
            INSERT INTO tokens (id, user_id, token_hash, label, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (token_id, row["id"], hash_token(raw_token), "login", now_dt.isoformat(), tok_expires),
        )
    return serialize_user(row), raw_token


def revoke_bearer_token(raw_token: str | None, user_id: str | None = None, db: Database | None = None) -> bool:
    """Revoke a session token from the DB (scoped by user_id when provided)."""
    token = _extract_raw_token(raw_token)
    tok_hash = hash_token(token)
    target_db = db or get_db()
    with target_db.transaction(immediate=True) as tx:
        if user_id:
            res = tx.execute(
                "DELETE FROM tokens WHERE token_hash = ? AND user_id = ?",
                (tok_hash, user_id),
            )
        else:
            res = tx.execute("DELETE FROM tokens WHERE token_hash = ?", (tok_hash,))
        return res.rowcount > 0


def resolve_bearer_token(
    raw_token: str | None,
    db: Database | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    token = _extract_raw_token(raw_token)
    target_db = db or get_db()
    current_time = now or utc_now()

    # Supabase Auth access tokens are verified by the Auth server before their
    # subject is used as the local user id. Existing signed Twiggy tokens remain
    # supported for evals and already-issued sessions.
    if token.count(".") == 2:
        settings = get_settings()
        if settings.supabase_url and settings.supabase_publishable_key:
            try:
                response = httpx.get(
                    f"{settings.supabase_url.rstrip('/')}/auth/v1/user",
                    headers={
                        "apikey": settings.supabase_publishable_key,
                        "Authorization": f"Bearer {token}",
                    },
                    timeout=5.0,
                )
            except httpx.HTTPError as exc:
                raise DomainError(
                    code="AUTH_UNAVAILABLE",
                    message="Authentication could not be verified right now.",
                    rule="auth_required",
                    next_step="Try again in a moment.",
                    status_code=503,
                ) from exc
            if response.status_code == 429 or response.status_code >= 500:
                raise DomainError(
                    code="AUTH_UNAVAILABLE",
                    message="Authentication could not be verified right now.",
                    rule="auth_required",
                    next_step="Try again in a moment.",
                    status_code=503,
                )
            if response.is_success:
                auth_user = response.json()
                auth_id = str(auth_user.get("id") or "")
                if auth_id:
                    metadata = auth_user.get("user_metadata") or {}
                    email = auth_user.get("email")
                    created_at = auth_user.get("created_at") or current_time.isoformat()
                    profile_city = _clean_city(str(metadata.get("city") or "Bengaluru"))
                    profile_address = str(metadata.get("address") or "")
                    try:
                        profile_diet = normalize_diet(metadata.get("diet"))
                    except DomainError:
                        profile_diet = "veg"
                    raw_allergens = metadata.get("allergens")
                    normalized_allergens = normalize_allergens(
                        raw_allergens if isinstance(raw_allergens, list) else []
                    )
                    try:
                        raw_budget = metadata.get("budget")
                        profile_budget = int(raw_budget) if raw_budget is not None else None
                        if profile_budget is not None and profile_budget < 0:
                            profile_budget = None
                    except (TypeError, ValueError):
                        profile_budget = None
                    with target_db.transaction(immediate=True) as tx:
                        existing = tx.fetchone("SELECT * FROM users WHERE id = ?", (auth_id,))
                        if not existing and email:
                            existing = tx.fetchone(
                                "SELECT * FROM users WHERE lower(email) = ?",
                                (str(email).strip().lower(),),
                            )
                            if existing and not (
                                auth_user.get("email_confirmed_at") or auth_user.get("confirmed_at")
                            ):
                                raise DomainError(
                                    code="EMAIL_CONFIRMATION_REQUIRED",
                                    message="Confirm this email address before linking your existing profile.",
                                    rule="email_verification",
                                    next_step="Use the confirmation link sent by Supabase, then sign in again.",
                                    status_code=403,
                                )
                        if existing:
                            return serialize_user(existing)
                        tx.execute(
                            """
                            INSERT INTO users (id, email, display_name, city, address, diet,
                                allergens_json, budget, is_eval, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                            ON CONFLICT (id) DO NOTHING
                            """,
                            (
                                auth_id,
                                email,
                                str(metadata.get("display_name") or "Guest"),
                                profile_city,
                                profile_address,
                                profile_diet,
                                json.dumps(
                                    sorted(
                                        normalized_allergens.canonical
                                        | normalized_allergens.unverifiable
                                    )
                                ),
                                profile_budget,
                                created_at,
                            ),
                        )
                        row = tx.fetchone("SELECT * FROM users WHERE id = ?", (auth_id,))
                    if row:
                        return serialize_user(row)

    tok_hash = hash_token(token)
    with target_db.transaction() as tx:
        row = tx.fetchone(
            """
            SELECT u.*, t.expires_at AS token_expires_at, t.id AS token_id
            FROM tokens t
            JOIN users u ON u.id = t.user_id
            WHERE t.token_hash = ?
            """,
            (tok_hash,),
        )
    if not row:
        raise DomainError(
            code="UNAUTHORIZED",
            message="Invalid or revoked bearer token.",
            rule="auth_required",
            next_step="Sign in again or mint a fresh token via POST /api/eval/token.",
            status_code=401,
        )
    expires_raw = row.get("token_expires_at")
    if expires_raw and _parse_iso(str(expires_raw)) <= current_time:
        # Clean up expired token on sight
        with target_db.transaction(immediate=True) as tx:
            tx.execute("DELETE FROM tokens WHERE id = ?", (row["token_id"],))
        raise DomainError(
            code="TOKEN_EXPIRED",
            message="Your session has expired.",
            rule="token_expiry",
            next_step="Sign in again to start a fresh session.",
            status_code=401,
        )
    return serialize_user(row)


def update_user_profile(
    user_id: str,
    *,
    display_name: str | None = None,
    city: str | None = None,
    address: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    budget: int | None = None,
    clear_budget: bool = False,
    db: Database | None = None,
) -> dict[str, Any]:
    target_db = db or get_db()
    v_lat, v_lng = _validate_coords(lat, lng)
    with target_db.transaction(immediate=True) as tx:
        row = tx.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
        if not row:
            raise DomainError(
                code="USER_NOT_FOUND",
                message="Account not found.",
                rule="auth_required",
                next_step="Sign in again.",
                status_code=404,
            )
        new_name = display_name.strip() if display_name is not None and display_name.strip() else row["display_name"]
        new_city = _clean_city(city) if city is not None else row["city"]
        if v_lat is not None and v_lng is not None:
            new_lat, new_lng = v_lat, v_lng
        elif city is not None and new_city.lower() != str(row["city"]).lower():
            new_lat, new_lng = resolve_user_location(new_city)
        else:
            existing_lat, existing_lng = row.get("lat"), row.get("lng")
            if existing_lat is not None and existing_lng is not None:
                new_lat, new_lng = float(existing_lat), float(existing_lng)
            else:
                new_lat, new_lng = resolve_user_location(new_city)
        new_address = address.strip() if address is not None else row["address"]
        if not new_address:
            new_address = f"{new_city} city centre (default)"
        new_diet = normalize_diet(diet) if diet is not None else row["diet"]
        new_allergens = (
            _clean_allergens_list(allergens) if allergens is not None else json.loads(row["allergens_json"])
        )
        if clear_budget:
            new_budget = None
        elif budget is not None:
            if budget < 0:
                raise DomainError(
                    code="INVALID_BUDGET",
                    message="Budget cannot be negative.",
                    rule="budget_validation",
                    next_step="Enter 0 or a positive rupee amount, or leave blank.",
                    status_code=422,
                )
            new_budget = int(budget)
        else:
            new_budget = row["budget"]

        tx.execute(
            """
            UPDATE users
            SET display_name = ?, city = ?, address = ?, lat = ?, lng = ?,
                diet = ?, allergens_json = ?, budget = ?
            WHERE id = ?
            """,
            (new_name, new_city, new_address, new_lat, new_lng, new_diet, json.dumps(new_allergens), new_budget, user_id),
        )
        updated = tx.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
    assert updated is not None
    return serialize_user(updated)
