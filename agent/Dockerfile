# Build context is the repo root so the web UI ships in the same image.
FROM python:3.13-slim AS base
# pg_dump/pg_restore for backups; major version matches the postgres:17 service
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app/agent
COPY agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# uid 1000 = the gateway's node user, so both can write the shared files volume
RUN groupadd --system --gid 1000 wagent && useradd --system --uid 1000 --gid 1000 wagent \
    && mkdir -p /data/files /data/backups && chown wagent /data/files /data/backups

# scripts/test.sh runs the test suite in this stage, so tests see the same pg_dump as production
FROM base AS test
COPY agent/requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
USER wagent

FROM base
COPY agent/app ./app
COPY agent/migrations ./migrations
COPY web /app/web
USER wagent
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
