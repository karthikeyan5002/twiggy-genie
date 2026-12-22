FROM python:3.11-slim

WORKDIR /app

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock* ./
RUN uv sync --frozen --no-dev || uv sync --no-dev

COPY api ./api
COPY agent ./agent
COPY data ./data
COPY evals ./evals
COPY docs ./docs

ENV PORT=8000
EXPOSE 8000

CMD ["sh", "-c", "uv run python -m api.seed && uv run uvicorn api.main:app --host 0.0.0.0 --port ${PORT}"]
