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
[ -x agent/.venv/bin/python ] || { python3 -m venv agent/.venv && agent/.venv/bin/pip install -q -r agent/requirements-dev.txt; }
cd agent && DATABASE_URL=postgresql://postgres:test@127.0.0.1:$port/wagent_test .venv/bin/python -m pytest -q -p no:cacheprovider "${@:-tests}"
