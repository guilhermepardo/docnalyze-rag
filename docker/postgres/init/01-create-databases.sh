#!/usr/bin/env bash
# Runs once, when the data volume is first created. Creates the app's database and the one for the tests, with:
#
# - docnalyze_rag_owner: owns the tables and runs the migrations.
# - docnalyze_rag_app: what the API and the worker connect as. It reads and writes rows but cannot change tables,
#   and Postgres applies row-level security to it, unlike to superusers and the tables' owner.
set -euo pipefail

psql -v ON_ERROR_STOP=1 -U postgres -d postgres \
    -v owner_password="$DB_OWNER_PASSWORD" -v app_password="$DB_APP_PASSWORD" <<'SQL'
CREATE ROLE docnalyze_rag_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE docnalyze_rag_app LOGIN PASSWORD :'app_password';
SQL

for database in "$DB_NAME" "${DB_NAME}_testing"; do
    psql -v ON_ERROR_STOP=1 -U postgres -d postgres -v database="$database" <<'SQL'
CREATE DATABASE :"database" OWNER docnalyze_rag_owner;
REVOKE ALL ON DATABASE :"database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database" TO docnalyze_rag_app;
SQL

    psql -v ON_ERROR_STOP=1 -U postgres -d "$database" <<'SQL'
CREATE EXTENSION vector;
ALTER DEFAULT PRIVILEGES FOR ROLE docnalyze_rag_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO docnalyze_rag_app;
ALTER DEFAULT PRIVILEGES FOR ROLE docnalyze_rag_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO docnalyze_rag_app;
SQL
done
