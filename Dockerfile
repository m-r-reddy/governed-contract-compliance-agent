# Stage 1: Build React + Vite + TypeScript + Tailwind production bundle
FROM node:22-alpine AS frontend-builder

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python 3.12 + uv + FastAPI serving both /api/* and frontend/dist
FROM python:3.12-slim AS runtime

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PORT=8080 \
    COMPLIANCE_STORAGE_MODE=memory \
    COMPLIANCE_LIVE_LLM=false

COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
COPY data/ ./data/
COPY migrations/ ./migrations/
COPY scripts/ ./scripts/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

RUN uv sync --frozen --no-dev

EXPOSE 8080

CMD ["sh", "-c", "uv run --no-sync uvicorn src.api.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
