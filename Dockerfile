# API image: FastAPI app and the agent. Also runs the seed script (see the seed service).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.2 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    TZ=Asia/Ho_Chi_Minh

WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
# Default settings; docker compose mounts ./config over it.
COPY config ./config
COPY db/seed.py ./db/seed.py

ENV PATH="/app/.venv/bin:$PATH"

# Run as an unprivileged user; logs go to stdout and /app/logs.
RUN useradd --create-home --uid 10001 app && mkdir -p logs && chown app logs
USER app

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
