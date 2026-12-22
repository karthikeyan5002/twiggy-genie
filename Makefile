.PHONY: seed test run web eval redteam

seed:
	uv run python -m api.seed

test:
	uv run pytest

redteam:
	uv run pytest tests/redteam

run:
	uv run uvicorn api.main:app --reload --port 8000

web:
	cd web && npm run dev

eval:
	uv run python -m evals.run
