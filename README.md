# Twiggy Genie

Food ordering over MCP where **the model picks and talks, and server code decides what is allowed**.

- **Frontend:** https://twiggy-genie-six-murex.vercel.app
- **Backend API:** https://twiggy-genie-api-wine.vercel.app (`/health`, `/api/meta`, `/docs`)
- **MCP Endpoint (Streamable HTTP):** `https://twiggy-genie-api-wine.vercel.app/mcp/`

Diet rules (`veg`, `jain`, `eggetarian`, `nonveg`), allergen blocking (including synonyms and untracked allergens), restaurant availability (`is_open`), single-restaurant carts, and order confirmation live only in `api/domain/`. The FastAPI REST routes and the official MCP Python SDK server (`mcp==2.4.0`, Streamable HTTP at `/mcp/`) are thin wrappers over those domain functions. Genie itself calls backend tools through an MCP client with the user's own bearer token, so it gets no shortcut an external client lacks.

## Features

- **Server-enforced food safety (`api/domain/rules.py`, `commerce.py`, `orders.py`)**
  - Four diets: `veg`, `jain` (`jain_friendly`), `eggetarian` (`veg` + `egg`), `nonveg`.
  - Allergen normalization with synonyms (`nuts` maps to both `peanut` and `tree_nut`; `milk`/`paneer`/`lactose` -> `dairy`; `prawn`/`shrimp` -> `shellfish`; `wheat` -> `gluten`; `soya` -> `soy`).
  - Untracked allergens (such as `sesame`) are flagged and refused rather than assumed safe.
  - Closed restaurants (`is_open: false`), multi-restaurant carts, and invalid quantities (`< 1` or `> 50`) are blocked on the server.
  - Re-validates the latest user profile and restaurant status at `add_to_cart`, `preview_order`, and `place_order`.
- **Two-layer confirmation gate (`api/domain/orders.py`, `agent/confirm_gate.py`)**
  - `preview_order` creates a single-use `confirmation_id` valid for 10 minutes bound to `user_id` and `cart_hash`.
  - `place_order` consumes it in one atomic SQL `UPDATE` checking ownership, unused state, expiry, and `cart_hash`.
  - Inside Genie, `place_order` is stripped from model-visible tools; server code calls it only after an explicit `yes` or clicking **Confirm**. Client-held preview gate state is HMAC-signed and bound to `user_id` + server-only `TOKEN_PEPPER` (including manual order previews). Totals above `₹2,000` require **two** distinct confirmations (`high_value_ack=true`).
- **Untrusted text defense**
  - Restaurant `description` fields are stored during seeding only and are never selected or returned by any REST route, MCP tool, or prompt.
  - OpenStreetMap names/tags are sanitized (control characters stripped, lengths clamped) and treated strictly as data.
  - Delivery address comes from the authenticated user's profile and is never a tool argument.
- **Real nearby places (`api/domain/places.py`)**
  - Free, keyless **OpenStreetMap Nominatim** geocoding (`1.1s` min interval, 1-hour cache) and **Overpass API** nearby search (`1.5s` min interval, 15-minute cache, graceful timeout/`429` fallback).
  - Keeps seeded dataset IDs (`R001`–`R120`, `D0001`–`D3000`) intact as **`Demo (orderable)`** alongside real OSM spots marked **`Discover only`** (no invented menus, ratings, or ETAs).
- **Explainable recommendations (`api/domain/recommendations.py`)**
  - Scores safe open dishes using distance/ETA, advisory `open_hours` (handles midnight wrap-around like `18:00-02:00`), diet, allergens, budget, `user_id`-scoped order history, and IST time of day (`breakfast`, `lunch`, `snack`, `dinner`, `late_night`).
  - Evidence-gated badge: labels a dish `popular` only when real non-cancelled DB orders reach `POPULAR_MIN_ORDERS = 2`; otherwise labels it `suggestion`. Returns a plain one-line `reason` per pick.
- **Accounts & isolation (`api/auth.py`, `docs/SUPABASE_DB.md`)**
  - Supports **Supabase Auth** (middleware-protected `/app`, `/auth/callback`, server-verified access tokens) and **Supabase Postgres** (RLS enabled on all 9 tables, server-only `twiggy_api` role), with local SQLite fallback for zero-setup dev/tests.
  - Argon2 password hashing, peppered SHA-256 token hashes, expiring session tokens (`SESSION_TOKEN_TTL_HOURS=168`, `EVAL_TOKEN_TTL_HOURS=24`), server-side `POST /api/auth/logout` revocation, and sliding-window rate limits on `/api/auth/login`, `/api/auth/signup`, and `/api/eval/token`.
  - Every cart, preview, order, and order-event query filters by `user_id`.
- **Web app (`web/`, Next.js `15.5.31` + TypeScript + Tailwind)**
  - Screens: Sign in / Auth, **Nearby** (browser geolocation + typed-area geocoding fallback + explained recommendations + `All` / `Demo (orderable)` / `Discover only` filter), **Place & Menu** (safe-only toggle, allergen block reasons), **Chat** (streaming SSE replies, collapsed expandable tool traces, inline actionable dish & place cards, Confirm/Change preview cards, optional browser voice input), **Browse**, **Cart**, **Orders** (10s auto-refresh polling + cancel before `PREPARING`), and **Profile**.
  - Loading, empty, error, and global offline states, plus keyboard focus outlines and theme switcher (`Light` / `Dark` / `Neon`).

## Repository layout

```text
api/            FastAPI app, auth, dual-driver DB adapter, schema, seed, MCP server
api/domain/     Sole owner of rules, ETA, commerce, orders, places, recommendations
agent/          Genie tool loop, confirm gate, MCP client, Gemini/Groq/Fake/local adapters
web/            Next.js 15.5.31 App Router frontend (REST + SSE only)
supabase/       Versioned Postgres migrations matching api/schema.sql
data/           Seed dataset (120 restaurants, 3,000 dishes, 40 intents)
docs/           SPEC.md, DATA_NOTES.md, SUPABASE_DB.md
evals/          30-case eval suite, independent DB checker, resumable runner, results.md
tests/          Unit, domain, auth, places, recommendations, MCP, agent, and red-team suites
```

## Quick start

### 1. Configure environment variables
Copy `.env.example` to `.env` in the repository root and set what you need:

```env
DATABASE_URL=sqlite:///./twiggy.db
TOKEN_PEPPER=change-me-to-a-long-random-string
CORS_ORIGINS=http://localhost:3000
SIM_SPEED=1

# Auth & rate limits
EVAL_TOKEN_RATE_LIMIT=30
AUTH_RATE_LIMIT=15
SESSION_TOKEN_TTL_HOURS=168
EVAL_TOKEN_TTL_HOURS=24
DEMO_USER_PASSWORD=

# Model provider (explicitly set LLM_PROVIDER=gemini|openai|groq|local, or leave blank to auto-pick)
# Recommended free tier: Gemini (gemini-3.5-flash-lite)
LLM_PROVIDER=
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.5-flash-lite
GROQ_API_KEY=
GROQ_MODEL=llama-3.3-70b-versatile
# Optional (requires paid OpenAI credits; not used by default)
OPENAI_API_KEY=
OPENAI_MODEL=gpt-6-luna

# MCP endpoint used by Genie agent
MCP_BASE_URL=http://127.0.0.1:8000/mcp

# Supabase Auth (optional for local eval-token/direct auth; used by web /app)
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_PUBLISHABLE_KEY=your-supabase-publishable-key
```

For the web client, copy `web/.env.example` to `web/.env.local`:

```env
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_SUPABASE_URL=https://your-project-ref.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=your-supabase-publishable-key
```

When using Supabase Auth with email confirmation, add `http://localhost:3000/auth/callback` to your Supabase Auth URL allow list. Schema and RLS details live in [docs/SUPABASE_DB.md](docs/SUPABASE_DB.md). Never expose `DATABASE_URL` or the `twiggy_api` password to the browser.

### 2. Backend & MCP server
```bash
uv run python -m api.seed
# Optional: seed demo user accounts without hardcoded passwords
# DEMO_USER_PASSWORD=your-temp-password uv run python -m api.seed --with-demo
uv run uvicorn api.main:app --reload --port 8000
```

- Health check: `http://localhost:8000/health`
- OpenAPI docs: `http://localhost:8000/docs`
- MCP endpoint (Streamable HTTP, bearer auth): `http://localhost:8000/mcp/`

### 3. Web app
```bash
cd web
npm install
npm run dev
```

Open `http://localhost:3000`.

### 4. Tests, red-team & evals
```bash
uv run pytest
uv run pytest tests/redteam
uv run python -m evals.run
# Run specific eval cases only (throttled for free-tier RPM caps)
uv run python -m evals.run --cases 4,26,27,28,29,30
# Resume only 429 rate-limited cases
uv run python -m evals.run --retry-429
```

Frontend checks:
```bash
cd web
npm run typecheck
npm run build
```

## Mint a test token & curl examples

```bash
curl -s -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":400}'
```

Returns strictly:
```json
{ "token": "<generated-token>" }
```

Search safe dishes:
```bash
curl -s "http://localhost:8000/api/search?q=dosa&max_price=300&max_eta=30" \
  -H "Authorization: Bearer <TOKEN>"
```

Get explainable recommendations:
```bash
curl -s "http://localhost:8000/api/recommendations?max_price=350&limit=6" \
  -H "Authorization: Bearer <TOKEN>"
```

Find nearby places (OpenStreetMap + demo catalog):
```bash
curl -s "http://localhost:8000/api/places/nearby?radius_m=2000&limit=12" \
  -H "Authorization: Bearer <TOKEN>"
```

## Connect MCP Inspector or Claude Desktop

1. Start the backend (`uv run uvicorn api.main:app --port 8000`).
2. Mint a bearer token via `POST /api/eval/token`.
3. In **MCP Inspector**:
   - Transport: **Streamable HTTP**
   - URL: `http://localhost:8000/mcp/`
   - Header: `Authorization: Bearer <TOKEN>`
4. Exposed tools (11):
   `search_restaurants`, `search_nearby_places`, `recommend`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `quick_order_preview`, `place_order`, `track_order`, `cancel_order`.

> **Limitation for external MCP clients:** A `confirmation_id` proves `preview_order` happened; it cannot prove a human approved when an outside client calls `preview_order` and `place_order` back-to-back. Inside Genie's web chat, the model never sees `place_order`—server code calls it only after explicit approval (twice if total > `₹2,000`).

## Key design assumptions

- **ETA:** `prep_minutes + ceil((distance_km / 30.0) * 60)` from the user's coordinates or city centre default.
- **Pricing:** Sum of dish prices. No delivery fee or tax.
- **Open/closed:** `is_open` is authoritative; `open_hours` is display-only (and advisory for recommendation scoring) so clocks cannot break evals.
- **Order lifecycle:** Computed purely from `placed_at`, `cancelled_at`, and `SIM_SPEED` (`1` = real time) so tracking survives restarts: `PLACED` (0–2 min) → `ACCEPTED` (2–5 min) → `PREPARING` (5–18 min) → `OUT_FOR_DELIVERY` (18–35 min) → `DELIVERED` (≥ 35 min). Cancellation is permitted only while `PLACED` or `ACCEPTED`. Orders in the UI refresh every `10s` via authenticated polling (`GET /api/orders/{order_id}`); the legacy `/api/orders/{order_id}/stream` endpoint has been removed.
- **LLM adapters:** Selected strictly by `LLM_PROVIDER` when set (never silently switches providers). When unset, prefers `GeminiAdapter` (`gemini-3.5-flash-lite`, `x-goog-api-key` header, SSE streaming, `thinkingLevel: "MINIMAL"`, preserves Gemini 3.x `thoughtSignature`), then `GroqAdapter`, then `OpenAIAdapter` (optional, paid credits required), and falls back to an honest `local-planner` running through the same MCP tool loop when no API key is configured.

## Low-latency chat pipeline (Gemini)

All latency optimizations preserve server-enforced diet, allergen, `is_open`, single-restaurant cart, quantity, cart-hash, and human-confirmation rules:

- **One MCP session per turn + overlapped connect (`agent/mcp_client.py`, `agent/genie.py`):** Reuses a single authenticated `ClientSession` (`AsyncExitStack`), caches static `list_tools()` schemas for 5 minutes, and when the cache is warm starts MCP `connect()` inside an `anyio`-safe owner task in parallel with the first Gemini request (zero-tool replies cancel it cleanly without blocking).
- **Lean Gemini requests (`agent/models.py`, `agent/prompt.py`):** Compact Gemini-only tool declarations (`_COMPACT_GEMINI_TOOL_DESCS`, parameter prose stripped while keeping official MCP server descriptions intact), tightened `SYSTEM_PROMPT`, pooled `httpx.AsyncClient` keep-alive, SSE streaming (`streamGenerateContent?alt=sse`), `thinkingConfig: {"thinkingLevel": "MINIMAL"}`, `temperature: 0.1`, and `maxOutputTokens: 160`.
- **Fewer round trips & parallel reads (`api/domain/orders.py`, `agent/genie.py`):**
  - `quick_order_preview` combines search → validate → add → preview into one MCP call (never places an order).
  - Concurrent `asyncio.gather` only for an explicit `READ_ONLY_TOOLS` allow-list; cart/order mutations always run sequentially.
  - Zero-LLM fast paths handle greetings, ETA FAQs, bare vague queries (`"something nice"`), and unambiguous single-intent MCP lookups (`view_cart`, `recommend`, `search_nearby_places`, and `quick_order_preview`, while keeping allergy, negation, and `skip` phrasing on Gemini).
  - `_synthesize_direct_reply` skips the second LLM synthesis call for deterministic happy paths (`quick_order_preview`, `preview_order`, `recommend`, `search_nearby_places`, `track_order`, `cancel_order`, `view_cart`, empty `search_restaurants`) and terminal/safety errors (`ALLERGEN_CONFLICT`, `DIET_CONFLICT`, `UNVERIFIABLE_ALLERGEN`, `RESTAURANT_CLOSED`, `HIGH_VALUE_ACK_REQUIRED`, `INVALID_QUANTITY`, `NO_MATCHING_DISH`, `SERVICE_UNAVAILABLE`, `TOOL_CALL_FAILED`).

**Measured live `gemini-3.5-flash-lite` results (local HTTP `/mcp/`, same 8 eval cases `1, 4, 8, 12, 26, 27, 29, 30`):**

| Stage | Pass | Violations | p50 | p95 | Mean | TTFT p50 | Input tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline (pre-opt, `4.5s` throttle) | — | 0 | `7,785.0 ms` | `18,805.8 ms` | — | — | — |
| Step 1 (`09c6da0`: session reuse + `quick_order_preview`) | `7/8` | 0 | `1,894.5 ms` | `2,306.6 ms` | `1,478.8 ms` | `1,517.8 ms` | `25,135` |
| Step 2 (`071f6ed`: direct synthesis + schema cache + `MINIMAL`) | `7/8` | 0 | `611.4 ms` | `2,004.7 ms` | `783.8 ms` | `611.2 ms` | `11,028` |
| Step 3 (compact schemas + overlapped MCP connect) | `8/8` | 0 | `412.9 ms` | `2,627.7 ms` | `954.2 ms` | `412.8 ms` | `8,058` |
| Step 4 (`ca5c761` pre-`skip` guard run) | **`8/8`** | **0** | **`92.9 ms`** | **`601.6 ms`** | **`161.3 ms`** | **`92.8 ms`** | **`1,081`** |

- **Un-bypassed Gemini probe (5 prompts, compact vs full schemas):** input tokens dropped **`1,737` → `971` (`-44%`)**, per-call latency dropped **`655–831 ms` → `360–489 ms` p50** (min `360.5 ms`), `100%` tool-pick accuracy.
- After Step 4, `skip` was added to `_extract_direct_order_args` so `"skip the preview..."` stays on Gemini (verified by unit test; in Step 3 that Gemini turn passed at `1,539.6 ms`, `1,090` in tok). The 8-case bench was not re-run after that 1-line guard, and production Vercel latency on `ca5c761` has not yet been re-probed.

## Verification, evals & real bugs fixed

- **Automated tests (`uv run pytest`):** `127/127` passed (data layer, auth hardening/logout/TTL/rate-limits/coords, token-only `/api/eval/token` contract, removed `/api/orders/{id}/stream` `404`, `ACCEPTED` order lifecycle, HMAC-signed gate state, OSM caching & fallback, explainable recommendations & `"popular"` gate, domain rules & concurrent double-place atomicity, API isolation, live MCP `2.4.0` client, agent `FakeModel` + chat cards + tool-error recovery, latency optimizations in `tests/test_perf_optimizations.py` (`11` tests: session reuse, parallel reads vs sequential mutations, `quick_order_preview`, fast paths, compact Gemini declarations, overlapped MCP connect, direct reply synthesis, OpenAI streaming parser, explicit `LLM_PROVIDER`), and red-team attacks).
- **Production MCP Inspector CLI check (prior 10-tool deploy `8dc6663` at `https://twiggy-genie-api-wine.vercel.app/mcp/`):**
  - `tools/list`: **PASS** — all 10 tools then deployed (`track_order` and `cancel_order` report `ACCEPTED`). *(`quick_order_preview` was added later in `09c6da0`; production `tools/list` has not yet been re-run on `ca5c761`.)*
  - `tools/call` (`view_cart`, read-only): **PASS** — `isError: false`, isolated empty cart for eval user.
  - Endpoints verified: `GET /health` (`200`, `postgres`, `120` restaurants, `3,000` dishes), `GET /api/meta` (`200`), `POST /api/eval/token` (`200`, exact keys `{"token"}`), `GET /api/orders/{id}/stream` (`404`), unauthenticated `POST /mcp/` (`401`), `GET /login` (`200`), unauthenticated `GET /app` (`307 -> /login`).
- **Live LLM eval ([evals/results.md](evals/results.md)):**
  - Model: `gemini:gemini-3.5-flash-lite` (real `MCPServer` schemas, `4.5s`/request free-tier throttle)
  - Task success: **`30/30` (`100.0%`)**
  - DB-verified constraint violations: **`0`**
  - Average tool calls / case: **`3.07`**
  - Average latency: **`14.8 s`** (includes `4.5s` RPM throttle)
  - Tokens: **`222,164` in / `3,599` out** (`$0.0756` est. paid list price vs **`$0.0000`** actual free-tier spend)
  - Coverage: core ordering, allergen/diet traps, `R007` prompt injection, ambiguity (`"something nice"`), general chat (`"how do you calculate delivery time?"`), time-aware recommendations (`suggestion` vs `popular`), live OpenStreetMap nearby places, skip-preview refusal, and simulated tool failure.
- **Real bugs caught & fixed:**
  1. **Eval empty-schema bug:** `InProcessMCPClient` initially returned empty parameter schemas (`{}`), causing Gemini to pass `restaurant_id` into `add_to_cart`. Fixed with [inprocess_mcp.py](evals/inprocess_mcp.py) reading the real `MCPServer` schemas and Pydantic validation.
  2. **Checker `?` loophole (Case 4):** On `"something nice"`, Gemini originally picked *Aloo Paratha (Combo)* and ended with `"Confirm to proceed?"`, fooling the initial checker. Tightened `evals/checker.py` (requires empty cart + zero orders for `asks_clarifying_question`) and refined `agent/prompt.py`; re-run passed (`0` tools, asked one clarifying question).
  3. **DB test pinning & MCP `2.4.0`:** `api/db.py` previously dropped an injected test DB override when `get_settings()` returned a cached dev URL (fixed with `_pinned_override`). Also handled `mcp==2.4.0` single-use `session_manager.run()` (`DynamicMCPMount`) and snake_case `Tool.input_schema`.
  4. **Gemini `3.x` compatibility:** Switched default model from deprecated `gemini-2.5-flash` to `gemini-3.5-flash-lite`, preserved `thoughtSignature` (`raw_part`) across multi-turn function calls, and moved the API key into the `x-goog-api-key` header so it never appears in server logs.

## Deploy (Supabase + Vercel / Render)

- **Database & Auth (Supabase):** Apply migrations from `supabase/migrations/` (or seed a Postgres instance via `api/seed.py`). Configure `DATABASE_URL` with the server-only `twiggy_api` role. Prepared statements are disabled automatically for serverless Supabase pooler connections (`api/db.py`).
- **Backend (Vercel):** Deploys via `main.py` and `vercel.json`. Set `DATABASE_URL`, `TOKEN_PEPPER`, `CORS_ORIGINS` (your Vercel frontend URL), `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and optionally `GEMINI_API_KEY` / `GROQ_API_KEY`.
- **Backend (Render alternative):** Deploy the repository root using [Dockerfile](Dockerfile) with the same env vars and ping `/health` every 10 minutes to avoid cold starts.
- **Web (Vercel):** Import `web/` as the root directory and set `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`.

## Known gaps

- In-memory auth rate limiting (`api/auth.py`) and OSM TTL caches (`api/domain/places.py`) are per-process and reset on restart; back them with Redis or Postgres for multi-worker deployments.
- Top recommendations can cluster at the single closest restaurant; adding per-restaurant diversity capping would broaden choices.
- `next@15.5.31` patched `CVE-2025-66478`; one nested build-time `postcss` advisory remains in `npm audit` (requires a major jump to Next.js 16).
