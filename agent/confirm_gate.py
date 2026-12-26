from __future__ import annotations

import re
import hashlib
import hmac
import json
from dataclasses import asdict, dataclass
from typing import Any, Literal

from api.config import get_settings

GateStatus = Literal["idle", "previewed", "placed"]

# Strict explicit affirmation phrases — anything else clears the preview and goes back to the model.
EXPLICIT_YES_SET: frozenset[str] = frozenset(
    {
        "yes",
        "y",
        "yeah",
        "yep",
        "yup",
        "confirm",
        "confirm order",
        "confirmed",
        "order it",
        "place it",
        "place order",
        "place the order",
        "go ahead",
        "do it",
        "sure",
        "ok",
        "okay",
        "yes confirm",
        "yes please",
        "yes order it",
        "yes place it",
        "yes place the order",
        "yes go ahead",
        "haan",
        "ha",
        "haanji",
        "kar do",
        "order kar do",
        "confirm kar do",
    }
)


def is_explicit_yes(message: str | None) -> bool:
    if not message:
        return False
    cleaned = re.sub(r"[^a-z0-9\s]", "", message.strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned in EXPLICIT_YES_SET


@dataclass
class ConfirmGateState:
    status: GateStatus = "idle"
    confirmation_id: str | None = None
    cart_hash: str | None = None
    total: int = 0
    requires_high_value_ack: bool = False
    yes_count: int = 0
    restaurant_name: str | None = None
    eta_minutes: int = 0
    signature: str | None = None
    user_id: str | None = None

    def _payload(self) -> bytes:
        values = {
            "status": self.status, "confirmation_id": self.confirmation_id,
            "cart_hash": self.cart_hash, "total": self.total,
            "requires_high_value_ack": self.requires_high_value_ack,
            "yes_count": self.yes_count, "restaurant_name": self.restaurant_name,
            "eta_minutes": self.eta_minutes, "user_id": self.user_id,
        }
        return json.dumps(values, sort_keys=True, separators=(",", ":")).encode()

    def _sign(self) -> str:
        return hmac.new(get_settings().token_pepper.encode(), self._payload(), hashlib.sha256).hexdigest()

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None, user_id: str) -> "ConfirmGateState":
        if not raw:
            return cls()
        status = raw.get("status", "idle")
        if status not in ("idle", "previewed", "placed"):
            status = "idle"
        state = cls(
            status=status,
            confirmation_id=raw.get("confirmation_id"),
            cart_hash=raw.get("cart_hash"),
            total=int(raw.get("total") or 0),
            requires_high_value_ack=bool(raw.get("requires_high_value_ack")),
            yes_count=int(raw.get("yes_count") or 0),
            restaurant_name=raw.get("restaurant_name"),
            eta_minutes=int(raw.get("eta_minutes") or 0),
            signature=raw.get("signature"),
            user_id=user_id,
        )
        if raw.get("user_id") != user_id or not state.signature or not hmac.compare_digest(state.signature, state._sign()):
            return cls(user_id=user_id)
        return state

    def to_dict(self) -> dict[str, Any]:
        self.signature = self._sign()
        return asdict(self)

    def on_preview(self, preview: dict[str, Any]) -> None:
        self.status = "previewed"
        self.confirmation_id = preview.get("confirmation_id")
        self.cart_hash = preview.get("cart_hash")
        self.total = int(preview.get("total") or 0)
        self.requires_high_value_ack = bool(preview.get("requires_high_value_ack"))
        self.yes_count = 0
        self.restaurant_name = preview.get("restaurant_name")
        self.eta_minutes = int(preview.get("eta_minutes") or 0)

    def clear(self) -> None:
        self.status = "idle"
        self.confirmation_id = None
        self.cart_hash = None
        self.total = 0
        self.requires_high_value_ack = False
        self.yes_count = 0
        self.restaurant_name = None
        self.eta_minutes = 0

    def on_placed(self) -> None:
        self.status = "placed"
        self.confirmation_id = None
        self.cart_hash = None
        self.yes_count = 0


def evaluate_user_reply(
    state: ConfirmGateState,
    message: str,
    action: str | None = None,
) -> Literal["pass_to_model", "need_second_yes", "place_order"]:
    """Deterministic transition check before calling any model.

    - Only fires when state.status == 'previewed' and confirmation_id exists.
    - Explicit 'change' action always clears preview and goes back to the model.
    - Explicit 'confirm' action or message in EXPLICIT_YES_SET advances approval.
    - Totals > ₹2,000 require TWO distinct approvals (yes_count == 2) before placing.
    - Anything else clears the preview and returns control to the model.
    """
    if state.status != "previewed" or not state.confirmation_id:
        return "pass_to_model"

    if action == "change":
        state.clear()
        return "pass_to_model"

    approved = (action == "confirm") or is_explicit_yes(message)
    if not approved:
        state.clear()
        return "pass_to_model"

    state.yes_count += 1
    if state.requires_high_value_ack and state.yes_count < 2:
        return "need_second_yes"
    return "place_order"
