# Architecture

Every claim below points directly to a file in this repository.

## Components
- **Commerce & Auth API** (`api/main.py`, `api/auth.py`): FastAPI service handling signup/login (Argon2), rate-limited `POST /api/eval/token`, profile CRUD, search, menus, carts, order preview/place/cancel, SSE order tracking (`/api/orders/{id}/stream`), and SSE agent chat (`/api/chat`).
- **Domain layer** (`api/domain/eta.py`, `api/domain/rules.py`, `api/domain/commerce.py`, `api/domain/orders.py`, `api/domain/errors.py`): sole owner of business rules. REST routes and MCP tools call these functions directly and contain no validation logic of their own.
- **Database adapter** (`api/db.py`, `api/schema.sql`, `api/seed.py`): PostgreSQL-canonical DDL with dual-driver support (`psycopg` for PostgreSQL/Neon when `DATABASE_URL` starts with `postgres://` or `postgresql://`, and WAL-mode SQLite for zero-setup local dev and tests).
- **MCP Server** (`api/mcp_server.py`): Official MCP Python SDK (`mcp==2.4.0`, `MCPServer`) over Streamable HTTP mounted at `/mcp`, wrapped in `BearerAuthMCPMiddleware` returning HTTP `401` on missing or invalid tokens.
- **Genie Agent** (`agent/genie.py`, `agent/confirm_gate.py`, `agent/mcp_client.py`, `agent/models.py`, `agent/prompt.py`): Reaches backend tools exclusively through `GenieMCPClient` using the user's bearer token. Strips `place_order` from model-visible tools.
- **Web UI** (`web/src/app/page.tsx`, `web/src/components/`): Next.js App Router frontend communicating strictly via REST and SSE.
- **Evals & Red-team** (`evals/cases.yaml`, `evals/checker.py`, `evals/run.py`, `tests/redteam/test_attacks.py`): Independent DB-backed checker that does not import `api/domain/rules.py`.

## Request Flow of an Order
1. Client sends a message to `POST /api/chat` with `Authorization: Bearer <token>` (`api/main.py`).
2. `GenieAgent.stream_turn` (`agent/genie.py`) calls `evaluate_user_reply` (`agent/confirm_gate.py`) before any model invocation.
3. For a new request, the agent lists tools over Streamable HTTP from `/mcp`, removes `place_order`, and calls the model adapter (`agent/models.py`).
4. Model tool calls (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order`) run through `api/mcp_server.py` -> `api/domain/`.
5. Server validates diet, allergens, unknown allergens, quantity bounds, single-restaurant cart, and `is_open` before writing `cart_items`.
6. `preview_order` (`api/domain/orders.py`) re-validates rules, computes `cart_hash`, stores a 10-minute `previews` row, and flags totals `> 2000`.
7. The user clicks **Confirm** or replies with an explicit phrase from `EXPLICIT_YES_SET` (`agent/confirm_gate.py`). Server code—never the model—calls `place_order` via MCP. If `total > 2000`, two distinct approvals are required (`yes_count >= 2`).

## Life of a Confirmation ID
1. Created in `api/domain/orders.py:preview_order` with `user_id`, `cart_hash`, `total`, `requires_high_value_ack`, `expires_at = now + 10 min`, and `used_at = NULL`.
2. Consumed in `api/domain/orders.py:place_order` after reloading the latest `users` row from DB (catching profile changes between preview and place) and verifying cart hash, expiry, ownership, and `high_value_ack` if `total > 2000`.
3. Marked used in one atomic SQL statement:
   `UPDATE previews SET used_at = ? WHERE id = ? AND user_id = ? AND used_at IS NULL AND expires_at > ? AND cart_hash = ?`
   Only a caller receiving `rowcount == 1` inserts into `orders` and clears the cart.

## Guardrails Map
| Guardrail | Enforced In |
| --- | --- |
| Diet allow-list (`veg`, `jain`, `eggetarian`, `nonveg`) | `api/domain/rules.py:check_diet` |
| Allergen normalization, synonyms (`nuts`, `milk`, `prawn`), unknown allergen blocking | `api/domain/rules.py:normalize_allergens`, `check_allergens` |
| Closed restaurant flag (`is_open`) | `api/domain/rules.py:check_restaurant_open` |
| Single-restaurant cart | `api/domain/rules.py:check_single_restaurant` |
| Quantity bounds (`1–50`) | `api/domain/rules.py:check_quantity` |
| High-value confirmation (`> ₹2,000`) | `api/domain/rules.py:requires_high_value_ack`, `api/domain/orders.py:place_order`, `agent/confirm_gate.py:evaluate_user_reply` |
| Untrusted restaurant description exclusion | Explicit SQL column lists in `api/domain/commerce.py` + trimming in `agent/genie.py:trim_tool_result_for_model` |
| User data isolation | `WHERE ... user_id = ?` across `api/domain/commerce.py` and `api/domain/orders.py` |
| Token hashing & Argon2 passwords | `api/auth.py:hash_token`, `hash_password` |
| Eval token rate limiting | `api/auth.py:check_eval_rate_limit` |
| Human confirmation gate inside Genie | `agent/genie.py:STRIPPED_MODEL_TOOLS`, `agent/confirm_gate.py:evaluate_user_reply` |
| Timestamp-computed order status & cancel cutoff | `api/domain/orders.py:compute_order_status`, `cancel_order` |

## Known Gaps
- **External MCP clients**: A `confirmation_id` proves `preview_order` happened, not that a human approved. An outside MCP client calling `preview_order` and `place_order` back-to-back cannot be blocked cryptographically by the server alone.
- **Live LLM evals**: `evals/results.md` records the `gemini:gemini-3.5-flash-lite` run (`24/25` honest pass rate, `0` DB constraint violations; Case 4 `"something nice"` failed by acting instead of asking a clarifying question). Free-tier RPM throttling (`4.5s`/request) adds latency during evals.
- **In-memory rate limiter**: `api/auth.py:_eval_hits` is process-local. Multi-worker deployments should back it with Redis or Postgres.
- **Local SQLite default**: Local dev/tests default to SQLite when `DATABASE_URL` is unset; production deploys should point `DATABASE_URL` at PostgreSQL (e.g. Neon).
