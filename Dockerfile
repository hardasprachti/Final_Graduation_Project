# The web interface is built here and served by the API, so one container is the whole app.
FROM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_RETRIES=10 PIP_DEFAULT_TIMEOUT=60

COPY pyproject.toml ./
COPY backend ./backend
COPY mcp_servers ./mcp_servers
# Editable, so that paths to config/, frontend/dist and the model are relative to /app.
RUN pip install -e .

# The embedding model is baked in: nothing is downloaded, and no text leaves, at run time.
RUN python -c "from backend.sources.embed import embed; embed(['warm up'])"
ENV HF_HUB_OFFLINE=1

COPY alembic.ini ./
COPY config ./config
COPY scripts ./scripts
COPY --from=web /web/dist ./frontend/dist

RUN useradd --create-home app && chown -R app /app
USER app

# The host's proxy sets the forwarding headers. Access logs stay off: they would record addresses.
ENV TRUST_PROXY=true
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn backend.api.app:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --proxy-headers --forwarded-allow-ips='*'"]
