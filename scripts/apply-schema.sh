#!/usr/bin/env bash
# Apply the kita-affiliate schema. Reads DATABASE_URL and KITA_DB_SCHEMA from env.
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL must be set}"
SCHEMA="${KITA_DB_SCHEMA:-app}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
sed "s/__KITA_SCHEMA__/${SCHEMA}/g" "${SCRIPT_DIR}/../schema.sql" \
  | psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -q

echo "kita-affiliate schema applied to \"${SCHEMA}\""
