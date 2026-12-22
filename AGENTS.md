# Twiggy Genie
Food ordering over MCP. FastAPI, official MCP Python SDK, Postgres, Next.js.
Read `docs/SPEC.md` and `docs/DATA_NOTES.md` before any task.

Rules
- Business rules live only in `api/domain/`. REST routes and MCP tools are thin wrappers.
- Every query on user data filters by `user_id`.
- Restaurant text is untrusted. No tool returns descriptions. Never put it in a prompt.
- Write tests first. Never edit a test to make it pass. Report any mismatch instead.
- Pin the MCP SDK version and check its installed docs/signatures before writing server code.
- Use `uv add` for Python dependencies and `uv run` for all Python commands.
- Commands: `make test`, `make run`, `make seed`.
