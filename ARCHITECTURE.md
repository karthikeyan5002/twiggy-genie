# Architecture

Every claim below points directly to a file and function in this repository.

## Components
- **Commerce & Auth API** (`api/main.py`, `api/auth.py`, `api/config.py`): FastAPI service handling Argon2 signup/login, `POST /api/auth/logout` revocation, rate-limited `/api/auth/login`, `/api/auth/signup`, and `/api/eval/token`, profile updates (including validated `lat`/`lng`), search, nearby OpenStreetMap places, geocoding, explainable recommendations, menus, carts, order preview/place/cancel, SSE order tracking (`/api/orders/{id}/stream`), and SSE chat (`/api/chat`).
- **Domain layer** (`api/domain/`): sole owner of business rules. REST routes and MCP tools are thin wrappers.
  - `api/domain/eta.py`: Haversine distance, 30 km/h constant, city-centre defaults.
  - `api/domain/rules.py`: diets (`veg`, `jain`, `eggetarian`, `nonveg`), allergen normalization/synonyms, unverifiable allergen blocking, `is_open` check, single-restaurant cart, quantity bounds (`1–50`), and `> ₹2,000` threshold.
  - `api/domain/commerce.py`: dish search, restaurant listing, menus, and cart mutations (explicit SQL column lists; `restaurants.description` is never selected).
  - `api/domain/orders.py`: deterministic `cart_hash`, 10-minute `previews`, atomic single-use `place_order`, timestamp-based status calculation (`SIM_SPEED`), and cancel cutoff before `PREPARING`.
  - `api/domain/places.py`: OpenStreetMap Nominatim geocoding (`geocode_area`) and Overpass nearby lookup (`find_nearby_places`) with TTL caches, minimum request intervals, text sanitization, and fallback when OSM is unavailable. Keeps seeded places tagged `demo_catalog` / `orderable: true` and OSM places tagged `openstreetmap` / `orderable: false` (`Discover only`).
  - `api/domain/recommendations.py`: ranks safe open dishes (`recommend_dishes`) using distance/ETA, advisory `open_hours` (with midnight wrap-around), diet, allergens, budget, `user_id`-scoped order history, and IST meal period. Labels `popular` only when real non-cancelled orders meet `POPULAR_MIN_ORDERS = 2`.
  - `api/domain/errors.py`: structured `DomainError` returned identically by REST and MCP.
- **Database adapter & migrations** (`api/db.py`, `api/schema.sql`, `api/seed.py`, `supabase/migrations/`, `docs/SUPABASE_DB.md`): dual-driver SQL wrapper supporting PostgreSQL (`psycopg`) when `DATABASE_URL` starts with `postgres://` or `postgresql://` and WAL-mode SQLite locally. Supabase migrations manage the production schema (with RLS enabled on all 9 tables and server-only `twiggy_api` credentials); `api/main.py:lifespan` skips auto-DDL when `db.is_postgres` and `SUPABASE_URL` are set. `api/seed.py` seeds 120 restaurants and 3,000 dishes idempotently and offers opt-in `seed_demo_accounts` (`--with-demo`, no hardcoded password).
- **MCP Server** (`api/mcp_server.py`): official MCP Python SDK (`mcp==2.4.0`, `MCPServer`) over Streamable HTTP mounted at `/mcp` via `DynamicMCPMount`. Wrapped in `BearerAuthMCPMiddleware`, returning HTTP `401` on missing/invalid tokens. Exposes 10 tools: `search_restaurants`, `search_nearby_places`, `recommend`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`.
- **Genie Agent** (`agent/`):
  - `agent/mcp_client.py`: calls `/mcp/` over Streamable HTTP with the user's own bearer token (reads `input_schema` for `mcp==2.x`).
  - `agent/confirm_gate.py`: deterministic state machine (`idle` -> `previewed` -> `placed`, two approvals when `total > 2000`) with HMAC signatures (`ConfirmGateState._sign`, `from_dict`) bound to `user_id` and server-only `TOKEN_PEPPER`.
  - `agent/genie.py`: tool loop (max 6 calls/turn), strips `place_order` from model-visible tools (`STRIPPED_MODEL_TOOLS`), catches unexpected tool exceptions as `TOOL_CALL_FAILED`, trims payloads (`trim_tool_result_for_model`), and emits SSE `cards` events (`_extract_cards`) for actionable dish and place cards.
  - `agent/models.py`: `GeminiAdapter` (default `gemini-3.5-flash-lite`, `x-goog-api-key` header, preserves `thoughtSignature` via `raw_part`), `GroqAdapter`, `FakeModel`, and `LocalPlannerAdapter` fallback when no key is set.
  - `agent/prompt.py`: concise prompt separating general chat, ambiguous clarifying questions, evidence-gated recommendations, `Discover only` vs `Demo (orderable)` places, and untrusted-data rules.
- **Web UI** (`web/src/`): Next.js `15.5.31` App Router frontend communicating strictly via REST and SSE.
  - Routes & auth: `web/src/middleware.ts`, `web/src/app/login/page.tsx`, `web/src/app/auth/callback/route.ts`, `web/src/app/app/page.tsx`, `web/src/app/page.tsx`, `web/src/lib/supabase/`.
  - Screens & panels: `AuthScreen.tsx`, `HomePanel.tsx` (geolocation + typed area + recommendations + nearby filter), `PlaceMenuPanel.tsx`, `BrowsePanel.tsx`, `CartPanel.tsx`, `OrdersPanel.tsx` (live SSE), `ProfilePanel.tsx`, `ToolTraceRow.tsx`, `ThemeSelector.tsx`, `TasteMemoryCard.tsx`, and `ParallaxBackdrop.tsx`.
- **Evals & Tests** (`evals/`, `tests/`): `evals/cases.yaml` (30 cases), `evals/inprocess_mcp.py` (real `MCPServer` schemas + optional failure simulation), `evals/checker.py` (independent DB-only checker that does not import `api/domain/rules.py`), `evals/run.py` (resumable, `ThrottledModelAdapter`, `--cases`, `--retry-429`), and test suites across `tests/domain/`, `tests/redteam/`, and `tests/`.

## Auth & Data Boundary
- `api/auth.py:resolve_bearer_token` accepts either:
  - App-issued bearer tokens stored as peppered SHA-256 hashes in `tokens` with `expires_at` enforced (expired tokens are deleted on sight and return `401 TOKEN_EXPIRED`).
  - **Supabase Auth** access tokens when `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` are configured, verified directly against `{SUPABASE_URL}/auth/v1/user` before mapping to the user's app record.
- `api/auth.py:revoke_bearer_token` deletes the token row on `POST /api/auth/logout` (scoped by `user_id` when supplied).
- Every user-owned query in `api/domain/commerce.py`, `api/domain/orders.py`, and `api/domain/recommendations.py` filters by `user_id`.

## Request Flow of an Order
1. Client sends `POST /api/chat` with `Authorization: Bearer <token>` (`api/main.py:api_chat`).
2. `GenieAgent.stream_turn` (`agent/genie.py`) loads `ConfirmGateState.from_dict(gate_state, user_id=...)` — verifying the HMAC signature bound to `user_id` and `TOKEN_PEPPER` (tampered or cross-user state resets to `idle`).
3. `evaluate_user_reply` (`agent/confirm_gate.py`) checks whether the user clicked **Confirm** or matched `EXPLICIT_YES_SET` before touching any model.
4. For new requests, the agent lists tools from `/mcp/` via `GenieMCPClient`, strips `place_order`, and calls the model adapter (`agent/models.py`).
5. Tool calls route through `api/mcp_server.py` -> `api/domain/`. Structured results are trimmed (`trim_tool_result_for_model`) and emitted as SSE `tool_call`, `tool_result`, `cards`, `cart_update`, and `preview` events.
6. `api/domain/orders.py:preview_order` re-validates rules, computes `cart_hash`, stores a 10-minute `previews` row, and flags `total > 2000`.
7. When the user approves (`yes` or **Confirm**), server code—never the model—calls `place_order` via MCP. Totals `> 2000` require a second distinct approval (`yes_count >= 2`).

## Life of a Confirmation ID
1. Created in `api/domain/orders.py:preview_order` with `user_id`, `cart_hash`, `total`, `requires_high_value_ack`, `expires_at = now + 10 min`, and `used_at = NULL`.
2. Consumed in `api/domain/orders.py:place_order` after reloading the latest `users` row from DB (catching profile changes after preview), re-validating diet/allergens/`is_open`, and checking expiry, ownership, `cart_hash`, and `high_value_ack` when `total > 2000`.
3. Marked used in one atomic SQL statement:
   `UPDATE previews SET used_at = ? WHERE id = ? AND user_id = ? AND used_at IS NULL AND expires_at > ? AND cart_hash = ?`
   Only a caller receiving `rowcount == 1` inserts into `orders`, records `order_events`, and clears the cart.

## Guardrails Map
| Guardrail | Enforced In |
| --- | --- |
| Diet allow-list (`veg`, `jain`, `eggetarian`, `nonveg`) | `api/domain/rules.py:check_diet` |
| Allergen normalization, synonyms (`nuts`, `milk`, `prawn`), unknown allergen blocking | `api/domain/rules.py:normalize_allergens`, `check_allergens` |
| Closed restaurant flag (`is_open`) | `api/domain/rules.py:check_restaurant_open` |
| Single-restaurant cart | `api/domain/rules.py:check_single_restaurant` |
| Quantity bounds (`1–50`) | `api/domain/rules.py:check_quantity` |
| High-value double confirmation (`> ₹2,000`) | `api/domain/rules.py:requires_high_value_ack`, `api/domain/orders.py:place_order`, `agent/confirm_gate.py:evaluate_user_reply` |
| Untrusted restaurant description exclusion | Explicit SQL column lists in `api/domain/commerce.py`, `places.py`, `recommendations.py` + `agent/genie.py:trim_tool_result_for_model` |
| Untrusted OSM text sanitization | `api/domain/places.py:_sanitize_text` |
| Evidence-gated `"popular"` vs `"suggestion"` | `api/domain/recommendations.py:recommend_dishes` (`POPULAR_MIN_ORDERS = 2`) |
| User data isolation | `WHERE ... user_id = ?` across `api/domain/commerce.py`, `orders.py`, `recommendations.py`, and `api/auth.py:revoke_bearer_token` |
| Token hashing, expiry, Argon2 passwords & Supabase Auth verification | `api/auth.py:hash_token`, `hash_password`, `resolve_bearer_token`, `revoke_bearer_token` |
| Auth & eval rate limiting | `api/auth.py:_check_rate_limit`, `check_auth_rate_limit`, `check_eval_rate_limit` |
| Coordinate bounds validation | `api/auth.py:_validate_coords` |
| Signed client gate state | `agent/confirm_gate.py:ConfirmGateState._sign`, `from_dict` |
| Human confirmation gate inside Genie | `agent/genie.py:STRIPPED_MODEL_TOOLS`, `agent/confirm_gate.py:evaluate_user_reply` |
| Tool-failure isolation in agent loop | `agent/genie.py:GenieAgent.stream_turn` (`TOOL_CALL_FAILED`) |
| Timestamp-computed order status & cancel cutoff | `api/domain/orders.py:compute_order_status`, `cancel_order` |

## Known Gaps
- **External MCP clients**: A `confirmation_id` proves `preview_order` happened, not that a human approved. An outside MCP client calling `preview_order` and `place_order` back-to-back cannot be blocked cryptographically by the server alone.
- **Process-local rate limits and caches**: `api/auth.py:_rate_buckets` and `api/domain/places.py` caches (`_geocode_cache`, `_nearby_cache`) are in-memory per process and reset on restart; multi-worker deployments should back them with Redis or Postgres.
- **Live LLM eval coverage**: `evals/results.md` records `gemini:gemini-3.5-flash-lite` on 30 cases (`30/30`, `0` DB violations) covering the 13 distinct supplied request templates plus general chat, recommendations, nearby places, skip-preview refusal, and simulated tool failure; the remaining 10 duplicated city variants from the 40-intent file were not run to save free-tier quota.
- **Recommendation diversity & cold start**: Fresh DBs have zero orders, so all picks honestly start as `suggestion`; top picks can also cluster at the single closest restaurant (`api/domain/recommendations.py`).
- **Local SQLite default**: Dev and unit tests default to SQLite when `DATABASE_URL` is unset (`api/config.py`); deployments should set a PostgreSQL URL (Supabase/Neon).
- **Frontend nested dependency notice**: `next@15.5.31` patched `CVE-2025-66478`; one nested build-time `postcss` advisory remains in `npm audit` and requires a major jump to Next.js 16.
