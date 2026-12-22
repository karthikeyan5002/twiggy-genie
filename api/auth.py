from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from threading import Lock
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from api.config import get_settings
from api.db import Database, get_db
from api.domain.errors import DomainError
from api.domain.eta import CITY_CENTRES, resolve_user_location
from api.domain.rules import normalize_allergens, normalize_diet

_ph = PasswordHasher()
_rate_lock = Lock()
_eval_hits: dict[str, deque[float]] = defaultdict(deque)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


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


def check_eval_rate_limit(client_ip: str) -> None:
    limit = get_settings().eval_token_rate_limit
    window = 60.0
    now = time.monotonic()
    with _rate_lock:
        bucket = _eval_hits[client_ip or "unknown"]
        while bucket and now - bucket[0] > window:
            bucket.popleft()
        if len(bucket) >= limit:
            raise DomainError(
                code="RATE_LIMITED",
                message=f"Too many eval token requests (limit {limit}/minute).",
                rule="eval_token_rate_limit",
                next_step="Wait a minute and try again.",
                status_code=429,
            )
        bucket.append(now)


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


def _clean_allergens_list(allergens: list[str] | None) -> list[str]:
    if not allergens:
        return []
    # Preserve raw unknown tokens normalized as lowercase slugs so server still refuses them safely!
    out: list[str] = []
    seen: set[str] = set()
    for raw in allergens:
        s = str(raw).strip().lower()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    # Touch normalize_allergens to keep consistency check warm
    normalize_allergens(out)
    return out


def create_user_and_token(
    *,
    db: Database | None = None,
    email: str | None = None,
    password: str | None = None,
    display_name: str = "Guest",
    city: str = "Bengaluru",
    address: str = "",
    diet: str = "veg",
    allergens: list[str] | None = None,
    budget: int | None = None,
    is_eval: bool = False,
    label: str = "session",
) -> tuple[dict[str, Any], str]:
    target_db = db or get_db()
    clean_diet = normalize_diet(diet)
    clean_city = _clean_city(city)
    clean_allergens = _clean_allergens_list(allergens)
    lat, lng = resolve_user_location(clean_city)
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
    now = utc_now().isoformat()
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
                lat,
                lng,
                clean_diet,
                json.dumps(clean_allergens),
                budget,
                1 if is_eval else 0,
                now,
            ),
        )
        tx.execute(
            """
            INSERT INTO tokens (id, user_id, token_hash, label, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (token_id, user_id, tok_hash, label, now),
        )
        row = tx.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
    assert row is not None
    return serialize_user(row), raw_token


def authenticate_password(email: str, password: str, db: Database | None = None) -> tuple[dict[str, Any], str]:
    target_db = db or get_db()
    norm_email = email.strip().lower()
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
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (token_id, row["id"], hash_token(raw_token), "login", utc_now().isoformat()),
        )
    return serialize_user(row), raw_token


def resolve_bearer_token(raw_token: str | None, db: Database | None = None) -> dict[str, Any]:
    if not raw_token or not raw_token.strip():
        raise DomainError(
            code="UNAUTHORIZED",
            message="Missing bearer token.",
            rule="auth_required",
            next_step="Include 'Authorization: Bearer <token>' in the request header.",
            status_code=401,
        )
    token = raw_token.strip()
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
    tok_hash = hash_token(token)
    target_db = db or get_db()
    with target_db.transaction() as tx:
        row = tx.fetchone(
            """
            SELECT u.* FROM tokens t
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
    return serialize_user(row)


def update_user_profile(
    user_id: str,
    *,
    display_name: str | None = None,
    city: str | None = None,
    address: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    budget: int | None = None,
    clear_budget: bool = False,
    db: Database | None = None,
) -> dict[str, Any]:
    target_db = db or get_db()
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
        lat, lng = resolve_user_location(new_city)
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
            (new_name, new_city, new_address, lat, lng, new_diet, json.dumps(new_allergens), new_budget, user_id),
        )
        updated = tx.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
    assert updated is not None
    return serialize_user(updated)
