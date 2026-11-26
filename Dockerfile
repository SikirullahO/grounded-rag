FROM node:22-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TIKTOKEN_CACHE_DIR=/app/.tiktoken \
    ENVIRONMENT=production \
    STATIC_DIR=/app/static
WORKDIR /app

COPY pyproject.toml LICENSE alembic.ini ./
COPY backend ./backend
RUN pip install . \
    && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" \
    && useradd --create-home --uid 10001 app \
    && chown -R app /app/.tiktoken
COPY --from=frontend /frontend/dist ./static

USER app
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-server-header"]
