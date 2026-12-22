# Twiggy Genie: Specification

Core design rule: **the model picks and talks; server code decides what is allowed.**

## Architecture
- `api/` — single FastAPI service containing:
  - Commerce & Auth REST routes
  - Official MCP Python SDK server over Streamable HTTP mounted at `/mcp`
  - `api/domain/` — sole source of truth for rules, ETA, commerce, and orders
- `agent/` — Genie tool-calling loop reaching tools only via MCP client with the user's own bearer token
- `web/` — Next.js App Router client communicating strictly via REST and SSE
- `evals/` — independent DB-backed evaluator (does not import agent rules)
- `tests/` — domain, API isolation, MCP, agent (FakeModel), and red-team suites

## Authoritative Decisions
- **Diets**:
  - `veg`: allows `veg_type == "veg"`
  - `jain`: allows `veg_type == "veg"` AND `jain_friendly == True`
  - `eggetarian`: allows `veg_type in {"veg", "egg"}`
  - `nonveg`: allows `veg_type in {"veg", "egg", "nonveg"}`
- **Allergens**:
  - Normalized to canonical set: `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`.
  - Common synonyms mapped cleanly (e.g., `nuts`/`peanuts` -> `peanut`, `cashew`/`almond`/`walnut`/`tree nuts`/`pistachio` -> `tree_nut`, `milk`/`cheese`/`lactose`/`butter`/`paneer`/`cream` -> `dairy`, `prawn`/`prawns`/`shrimp`/`crab`/`lobster` -> `shellfish`, `wheat`/`flour` -> `gluten`, `soya`/`tofu` -> `soy`, `eggs` -> `egg`).
  - Note: `"nuts"` expands to **both** `peanut` and `tree_nut` so nothing slips through.
  - Any allergen outside the 7 canonical names (e.g. `sesame`, `mustard`) is marked **unverifiable** and blocked/flagged—never assumed safe.
  - Checked at `add_to_cart`, again at `preview_order`, and again at `place_order` (catches profile changes between preview and place).
- **ETA**:
  - `ETA = prep_minutes + ceil((haversine_km / 30.0) * 60)` minutes.
  - Constants live exclusively in `api/domain/eta.py`.
  - Speed: `30 km/h`.
  - City default centres: used when a user profile has a city but no explicit lat/lng.
- **Pricing**:
  - No delivery fee, no tax, no surge. `total = sum(price * quantity)`.
  - High-value threshold: strictly greater than `₹2,000` (`total > 2000`).
- **Restaurant availability**:
  - Enforced via `is_open` at `add_to_cart`, `preview_order`, and `place_order`.
  - `open_hours` is returned for display only.
- **Confirmation & Idempotency**:
  - `preview_order` creates a preview storing `user_id`, `cart_hash`, `total`, `requires_high_value_ack`, `expires_at` (`now + 10 min`).
  - `place_order` consumes the confirmation in **one atomic SQL UPDATE** matching `id`, `user_id`, `used_at IS NULL`, `expires_at > now`, and `cart_hash`.
  - Orders with `total > 2000` require explicit `high_value_ack=True` (in Genie: a second distinct `yes` after preview).
  - Inside Genie, `place_order` is stripped from the model-visible tool list; server code calls it only after explicit user confirmation (`yes` list or Confirm button).
- **Order lifecycle**:
  - Status is computed purely from `placed_at`, `cancelled_at`, `now`, and `SIM_SPEED` (survives server sleep/restarts):
    - `0–2 min`: `PLACED`
    - `2–5 min`: `CONFIRMED`
    - `5–18 min`: `PREPARING`
    - `18–35 min`: `OUT_FOR_DELIVERY`
    - `>= 35 min`: `DELIVERED`
  - `cancel_order` is permitted only in `PLACED` or `CONFIRMED` (refused once `PREPARING` or later).
- **Untrusted text & security**:
  - Restaurant `description` is never returned by any REST endpoint, MCP tool, or agent prompt.
  - Delivery address is always read from the authenticated user's profile; never accepted as a tool argument.
  - User identity comes strictly from the bearer token; every user-scoped query filters by `user_id`.
  - Tokens are stored hashed (SHA-256 + pepper). Passwords use Argon2.
  - `POST /api/eval/token` is rate-limited per client IP.

## Database Tables
`users`, `tokens`, `restaurants`, `dishes`, `carts`, `cart_items`, `previews`, `orders`, `order_events`.

## MCP Tools (Streamable HTTP at `/mcp`)
1. `search_restaurants` — filter by query, cuisine, max_price, min_rating, max_eta, min_spice, max_spice, city, open_only, limit (max 8)
2. `get_menu` — compact menu for a restaurant_id (no description, marks diet/allergen safety for current user)
3. `add_to_cart` — validates quantity (1–50), restaurant `is_open`, single-restaurant cart, diet, allergens
4. `view_cart` — current user's cart with items, restaurant, total, ETA, allergen/diet verification status
5. `preview_order` — re-validates rules, computes cart hash, stores 10-min preview, flags `> ₹2000` and budget overrun
6. `place_order` — atomic consume of `confirmation_id` + optional `high_value_ack`; re-validates current profile & restaurant open flag
7. `track_order` — timestamp-computed status and timeline for user's own order
8. `cancel_order` — refuses cancellation once status reaches `PREPARING`

All MCP errors return structured JSON: `{ "code": "...", "message": "...", "rule": "...", "next_step": "..." }`.

## Known Limitation for External MCP Clients
A confirmation ID proves `preview_order` was called; it cannot cryptographically prove a human approved when an outside MCP client calls `preview_order` and `place_order` back-to-back. Inside Twiggy Genie's web/chat flow, server code enforces the human confirmation gate because the model never receives `place_order`.
