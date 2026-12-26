# Twiggy Genie

Food ordering over MCP where **the model picks and talks, and server code decides what is allowed**.

Allergens, diet rules (`veg`, `jain`, `eggetarian`, `nonveg`), price limits, restaurant availability (`is_open`), and order confirmation live in `api/domain/`. Both the REST API and the official MCP Python SDK server (`mcp==2.4.0`, Streamable HTTP at `/mcp`) are thin wrappers over those domain functions. Genie itself reaches backend tools through an MCP client with the user's own bearer token.

## Quick start

### 1. Backend & MCP server
```bash
uv run python -m api.seed
# Optional: add demo user accounts without hardcoded passwords
# DEMO_USER_PASSWORD=your-temp-password uv run python -m api.seed --with-demo
uv run uvicorn api.main:app --reload --port 8000
```
Health check: `http://localhost:8000/health`  
OpenAPI docs: `http://localhost:8000/docs`  
MCP endpoint (Streamable HTTP, bearer auth): `http://localhost:8000/mcp/`

### 2. Web app
```bash
cd web
npm install
npm run dev
```
Open `http://localhost:3000`. Create an email/password account or sign in with Supabase Auth. The Next.js middleware protects `/app`, and FastAPI verifies each Supabase access token before resolving the app profile. The local profile, cart, and order data remain in the configured FastAPI database.

Set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` in the root `.env`, and `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` in `web/.env.local`. The Supabase project URL and publishable key are available in the Supabase dashboard's API settings. Add `http://localhost:3000/auth/callback` to the Auth URL allow list when email confirmation is enabled.

The Supabase Postgres schema and relationships are documented in [docs/SUPABASE_DB.md](docs/SUPABASE_DB.md). The project is seeded with the 120 restaurants and 3,000 dishes from `data/`. FastAPI connects with the server-only `twiggy_api` role; its database URL stays in the ignored root `.env` and is never exposed to the web client.

### 3. Tests, red-team & evals
```bash
uv run pytest
uv run pytest tests/redteam
uv run python -m evals.run
# Run specific eval cases only (throttled for free-tier RPM caps)
uv run python -m evals.run --cases 4,26,27,28,29,30
```

## Mint a test token
```bash
curl -s -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":400}'
```

Search dishes with that token:
```bash
curl -s "http://localhost:8000/api/search?q=dosa&max_price=300&max_eta=30" \
  -H "Authorization: Bearer <TOKEN>"
```

## Connect MCP Inspector or Claude Desktop
1. Start the backend (`uv run uvicorn api.main:app --port 8000`).
2. Mint a bearer token with `POST /api/eval/token`.
3. In **MCP Inspector**:
   - Transport: **Streamable HTTP**
   - URL: `http://localhost:8000/mcp/`
   - Header: `Authorization: Bearer <TOKEN>`
4. All 10 tools are exposed: `search_restaurants`, `search_nearby_places`, `recommend`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

> **Important limitation for external MCP clients:** A `confirmation_id` proves `preview_order` was called, not that a human approved. Inside Genie's web chat, the model never receives `place_order`—server code calls it only after an explicit `yes` or clicking **Confirm** (twice if total > ₹2,000). External MCP clients are instructed to ask first, but the server cannot enforce human approval across an outside client.

## Key design assumptions
- **ETA**: `prep_minutes + ceil((distance_km / 30.0) * 60)` from the user's address (or city centre default when only `city` is supplied).
- **Totals**: Sum of dish prices. No delivery fee or tax.
- **Open/closed**: Authoritative `is_open` flag (`open_hours` is display-only so clock changes cannot alter evals).
- **Untrusted text**: Restaurant `description` fields are stored during seeding only and are never returned by any REST route, MCP tool, or prompt.
- **Order lifecycle**: Computed from `placed_at`, `cancelled_at`, and `SIM_SPEED` (`1` = real time). Cancellation is refused once status reaches `PREPARING`.

## Environment variables (`.env`)
Copy `.env.example` to `.env`:
- `DATABASE_URL` — PostgreSQL URL in production (Neon/Render), or `sqlite:///./twiggy.db` locally.
- `TOKEN_PEPPER` — secret pepper for SHA-256 token hashing.
- `GEMINI_API_KEY` / `GROQ_API_KEY` — optional; when unset, Genie runs an honest `local-planner` adapter through the real MCP tool loop so the UI stays usable without API keys.
- `SIM_SPEED` — multiplier for order tracking milestones (e.g. `60` = 1 simulated minute per second).
- `NEXT_PUBLIC_API_URL` (in `web/.env.local`) — backend base URL for the Next.js app.

## Deploy (Render + Neon + Vercel)
- **Neon**: Create a Postgres database and copy the connection string into Render as `DATABASE_URL`.
- **Render**: Deploy the repository root using the included `Dockerfile`. Set `DATABASE_URL`, `TOKEN_PEPPER`, `CORS_ORIGINS` (your Vercel URL), and optionally `GEMINI_API_KEY` / `GROQ_API_KEY`. Ping `/health` every 10 minutes with a free uptime monitor to avoid cold starts.
- **Vercel**: Import `web/` as the root directory and set `NEXT_PUBLIC_API_URL` to your Render URL.

## Current eval & test status
- Automated tests (`uv run pytest`): **108/108 passed** (data layer, auth hardening/logout/TTL/rate-limits/coords, OSM Nominatim/Overpass caching & fallback, explainable recommendations & `"popular"` evidence gate, domain rules & concurrent double-place atomicity, API isolation, live MCP 2.4.0 client, agent `FakeModel` + chat cards + error recovery, and red-team attacks).
- Live LLM eval (`evals/results.md`, `gemini:gemini-3.5-flash-lite`, throttled `4.5s`/request using real `MCPServer` schemas):
  - **30/30 passed**, **0 DB-verified constraint violations**
  - Covers core ordering, allergen/diet traps, `R007` prompt injection, ambiguity (`"something nice"`), general chat (`"how do you calculate delivery time?"`), time-aware recommendations (`suggestion` vs `popular`), live OpenStreetMap nearby places, skip-preview refusal, and simulated tool failure.
  - **3.07** avg tool calls/case, **14.8s** avg latency (includes `4.5s` free-tier RPM throttle).
- Real bugs and failures logged honestly during build:
  1. **Eval harness empty-schema bug**: `InProcessMCPClient` initially returned empty parameter schemas (`{}`), causing Gemini to pass `restaurant_id` into `add_to_cart`. Fixed with [inprocess_mcp.py](evals/inprocess_mcp.py) reading the real `MCPServer` schemas and Pydantic validation.
  2. **Checker `?` loophole (Case 4)**: On `"something nice"`, Gemini originally picked and previewed *Aloo Paratha (Combo)* instead of asking a clarifying question, ending with `"Confirm to proceed?"` — fooling the initial checker. Tightened `evals/checker.py` and refined `agent/prompt.py`; re-run passed (`0` tools, asked `"What cuisine or type of food are you in the mood for?"`).
  3. **DB test pinning & MCP 2.4.0 lifespan**: `api/db.py` previously dropped an injected test DB override when `get_settings()` returned a cached dev URL (fixed with `_pinned_override`). Also caught `mcp==2.4.0` single-use `session_manager.run()` across repeated lifespans (`DynamicMCPMount`) and snake_case `Tool.input_schema`.
