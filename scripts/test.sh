#!/usr/bin/env bash
# All tests: gateway logic (node:test) and agent (pytest against a throwaway Postgres).
# Usage: scripts/test.sh [pytest args], e.g. scripts/test.sh tests/test_stage1a.py
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== gateway"
(cd gateway && npm ci --silent --no-audit --no-fund && npm test --silent)

echo "== agent"
port=55433
docker run -d --rm --name wagent-test-pg -e POSTGRES_PASSWORD=test -e POSTGRES_DB=wagent_test \
  -p 127.0.0.1:$port:5432 postgres:17-alpine >/dev/null
trap 'docker stop wagent-test-pg >/dev/null' EXIT
until docker exec wagent-test-pg pg_isready -U postgres -q 2>/dev/null; do sleep 1; done
sleep 1
# tests run inside the agent image (test stage) so pg_dump/pg_restore match production
docker build -q --target test -t wagent-agent-test -f agent/Dockerfile . >/dev/null
docker run --rm --network host -v "$PWD/agent:/app/agent" -e PYTHONDONTWRITEBYTECODE=1 \
  -e DATABASE_URL=postgresql://postgres:test@127.0.0.1:$port/wagent_test \
  wagent-agent-test python -m pytest -q -p no:cacheprovider "${@:-tests}"
