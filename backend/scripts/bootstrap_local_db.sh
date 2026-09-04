#!/usr/bin/env bash
# Stand up a LOCAL database for the harness, so a wave never writes into production.
#
# WHY THIS EXISTS. `eura_mcp/profiles.py::_upsert_user_row` refuses to seed a test persona when
# DATABASE_URL points anywhere but localhost, and it is right to: an audit on 2026-09-03 found
# 1892 of 2018 rows in the production users table were `@test.local`, bleeding ~200/day. The
# two routes the refusal names are "point DATABASE_URL at a local Postgres" and
# "EURA_MCP_ALLOW_PROD_WRITES=1". This script is the first one, done once.
#
# It is the CI recipe (.github/workflows/ci.yml, "Apply database schema and migrations") run
# against a local server rather than a service container. schema.sql first, then every
# migration in glob order with failures tolerated -- migrations 027+ add tables schema.sql does
# not know about, and a few are not individually idempotent against a partially-built database,
# which is why this always starts from a FRESH one rather than topping up.
#
#   backend/scripts/bootstrap_local_db.sh              # create eura_state
#   DB=eura_state_2 backend/scripts/bootstrap_local_db.sh
#
# Then point the harness at it. Do NOT edit backend/.env -- that is the file everything else
# reads, and the whole point is that this round cannot reach production:
#
#   export DATABASE_URL=postgresql://$(whoami)@127.0.0.1:5432/eura_state
# IF THE SERVER IS NOT RUNNING, START IT WITH A LOCALE SET:
#
#   LC_ALL=C /opt/homebrew/opt/postgresql@17/bin/pg_ctl \
#       -D /opt/homebrew/var/postgresql@17 -l /tmp/pg17.log start
#
# Without LC_ALL it dies with "postmaster became multithreaded during startup" on macOS 15 and
# leaves nothing behind but a log file you have to go and find. `pg_ctl` rather than
# `brew services start` on purpose: this is a throwaway database for one round, and it should
# not become a login item on someone's laptop.
set -uo pipefail

DB="${DB:-eura_state}"
HOST="${PGHOST:-127.0.0.1}"
PORT="${PGPORT:-5432}"
USER="${PGUSER:-$(whoami)}"
URL="postgresql://${USER}@${HOST}:${PORT}/${DB}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# 127.0.0.1 rather than localhost ON PURPOSE: `_looks_like_prod_database_url` allows both, but
# 127.0.0.1 cannot be re-pointed by an /etc/hosts entry.
if [ "$HOST" != "127.0.0.1" ] && [ "$HOST" != "localhost" ]; then
  echo "REFUSING: host is '$HOST', not local. This script only builds throwaway local databases." >&2
  exit 1
fi

echo "==> dropping and recreating ${DB} on ${HOST}:${PORT}"
psql -h "$HOST" -p "$PORT" -d postgres -qc "DROP DATABASE IF EXISTS ${DB}" || exit 1
psql -h "$HOST" -p "$PORT" -d postgres -qc "CREATE DATABASE ${DB}" || exit 1

echo "==> extensions"
psql -h "$HOST" -p "$PORT" -d "$DB" -qc 'CREATE EXTENSION IF NOT EXISTS vector' || exit 1
psql -h "$HOST" -p "$PORT" -d "$DB" -qc 'CREATE EXTENSION IF NOT EXISTS "uuid-ossp"' || exit 1

echo "==> schema.sql"
psql "$URL" -q -f "${HERE}/services/storage/schema.sql" >/dev/null 2>&1

echo "==> migrations (glob order, failures tolerated -- the CI recipe)"
applied=0
for f in "${HERE}"/migrations/*.sql; do
  if psql "$URL" -q -f "$f" >/dev/null 2>&1; then applied=$((applied + 1)); fi
done
echo "    ${applied} of $(ls "${HERE}"/migrations/*.sql | wc -l | tr -d ' ') applied cleanly"

tables=$(psql "$URL" -tAc "select count(*) from information_schema.tables where table_schema='public'")
echo "==> ${DB} has ${tables} tables"
echo
echo "export DATABASE_URL=${URL}"
