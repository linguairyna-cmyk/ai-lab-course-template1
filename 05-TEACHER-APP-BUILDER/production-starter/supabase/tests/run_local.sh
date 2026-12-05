#!/usr/bin/env bash
# Перевірка міграцій і RLS на звичайному PostgreSQL (без Supabase).
# Використання: DATABASE_URL=postgres://... bash supabase/tests/run_local.sh
# База має бути ПОРОЖНЬОЮ тестовою: скрипт створює схему auth і таблиці.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${DATABASE_URL:?Вкажи DATABASE_URL порожньої тестової бази}"
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -f tests/auth_stub.sql
for f in migrations/*.sql; do psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -f "$f"; done
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -f seed.sql
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -f tests/rls_test.sql
