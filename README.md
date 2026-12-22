# Twiggy Genie

Food ordering over MCP where **the model picks and talks, and server code decides what is allowed**.

Allergens, diet rules (`veg`, `jain`, `eggetarian`, `nonveg`), price limits, restaurant availability (`is_open`), and order confirmation live in `api/domain/`. Both the REST API and the official MCP Python SDK server (`mcp==2.4.0`, Streamable HTTP at `/mcp`) are thin wrappers over those domain functions. Genie itself reaches backend tools through an MCP client with the user's own bearer token.

## Quick start

### 1. Backend & MCP server
```bash
uv run python -m api.seed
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
Open `http://localhost:3000`. Use **Quick start** to mint an isolated guest profile immediately, or create an email/password account (Argon2).

### 3. Tests, red-team & evals
```bash
uv run pytest
uv run pytest tests/redteam
uv run python -m evals.run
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
4. All 8 tools are exposed: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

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
- Automated tests (`uv run pytest`): **91/91 passed** (data layer, domain rules & orders, concurrent double-place atomicity, API isolation, live MCP 2.4.0 client, Genie agent `FakeModel`, and red-team attacks).
- Eval harness (`evals/results.md`, `local-planner` baseline): **25/25 passed, 0 DB violations, 2.44 avg tool calls**. Re-run with `GEMINI_API_KEY` or `GROQ_API_KEY` set for hosted model numbers.
- Real bug caught and fixed during build: `api/db.py` previously dropped an injected test DB override when `get_settings()` returned a cached dev URL, causing a test user to persist into the dev DB; fixed with explicit pinning (`_pinned_override`) in `reset_default_db()`. Also caught `mcp==2.4.0` single-use `session_manager.run()` across repeated lifespans and added `DynamicMCPMount`.
