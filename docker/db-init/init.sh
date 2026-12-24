#!/bin/bash
# Sets up Postgres for the LGS, and brings it up to date on every `docker compose up`. Safe to
# re-run: each step only changes what's missing or out of date. Adapted from untappedmtg-central.
#
#   1. Roles.
#      - lgs_migrator owns the databases and everything in them. It's the login the dev tools use
#        ([SQL-Deploy] admin_username), and it can log in only while MIGRATOR_PASSWORD is set.
#      - lgs_app is the app's login: read and write on the tables, plus MAINTAIN for index
#        maintenance's ANALYZE, and TRUNCATE on ScryfallPrintCache only, which the daily Scryfall
#        refresh empties and refills in one transaction (sql_handler.replace_scryfall_print_cache).
#        No DDL, and nothing on sequences: inserts into identity columns don't need it.
#      Both passwords are set from the environment on every run, so changing one in .env and
#      running `docker compose up -d` again changes it.
#   2. Each database in DATABASES (space-separated) is created if missing, owned by the migrator,
#      with its timezone set to TZ, the store's zone: the stored timestamps are the store's local
#      time, and CURRENT_TIMESTAMP is read in this zone. Then:
#      - an empty database gets postgres/schema.sql and postgres/seed.sql (Roles, Colors and the
#        other reference rows every store needs), in one transaction;
#      - every Migrations/postgres/*.sql not yet in schema_migrations runs, each file in one
#        transaction with its tracking row, the same rows app/Dev_Tools/migrate.py writes;
#      - a database with tables but no schema_migrations stops the run: it predates migration
#        tracking, and `migrate.py baseline` has to record what it already has first.
#   3. The app role's grants, reapplied each run. Default privileges cover tables the migrator
#      creates later; reapplying covers anything else, such as a restore run by another role.
#
# Connects as the superuser (PGHOST/PGUSER/PGPASSWORD). Schema changes run as the migrator through
# SET ROLE, so it owns what they create.
set -euo pipefail

: "${PGPASSWORD:?PGPASSWORD (the superuser password) is required}"
: "${APP_PASSWORD:?APP_PASSWORD (the lgs_app password) is required}"

# .env.example's placeholders are public, so a store that kept one would have a password anyone can
# read. The app refuses its own the same way (app/API/handlers/secret_check.py).
placeholder=0
# Each pair: this script's variable, then the .env setting it comes from (docker-compose.yml).
for pair in PGPASSWORD:POSTGRES_PASSWORD APP_PASSWORD:SQL_INFO_PASSWORD MIGRATOR_PASSWORD:DB_MIGRATOR_PASSWORD; do
    name=${pair%%:*}
    value=${!name:-}
    if [[ "${value^^}" == CHANGE_ME* ]]; then
        echo "${pair#*:} in .env is still the CHANGE_ME placeholder from .env.example. Set a long random password." >&2
        placeholder=1
        if [ "$name" = PGPASSWORD ]; then
            # db set the superuser's password from it when its volume was new, and won't again.
            echo "  db has already made it the superuser's password. Set the new one in .env, then:" >&2
            echo "  docker compose exec db psql -U postgres -c \"ALTER ROLE postgres PASSWORD '<new>'\"" >&2
        fi
    fi
done
[ "$placeholder" = 0 ] || exit 1

DATABASES="${DATABASES:-mtgapi}"
STORE_TZ="${TZ:-America/Chicago}"
MIGRATIONS_DIR=./Migrations/postgres
BOM=$'\xEF\xBB\xBF'

psql_db() {
    # psql_db DATABASE [psql args...]; stops at the first error.
    local db="$1"; shift
    psql -X -q -v ON_ERROR_STOP=1 -d "$db" "$@"
}

# Prints the SQL that records one migration file as applied: the file name and the SHA-256 of its
# bytes, as migrate.py records them, so each tool sees what the other applied.
record_sql() {
    local name sum
    name=$(basename "$1" | sed "s/'/''/g")
    sum=$(sha256sum "$1" | cut -d' ' -f1)
    echo "INSERT INTO schema_migrations (MigrationID, Checksum) VALUES ('$name', '$sum')"
}

apply_pending_migrations() {
    local db="$1" applied f name count=0
    applied=$(psql_db "$db" -At -c "SELECT MigrationID FROM schema_migrations")
    for f in "$MIGRATIONS_DIR"/*.sql; do
        [ -e "$f" ] || continue    # no migrations yet, so the glob stayed literal
        name=$(basename "$f")
        if grep -qxF "$name" <<< "$applied"; then
            continue
        fi
        echo "  Applying $name"
        # The file and its tracking row commit together or not at all.
        sed "1s/^$BOM//" "$f" | psql_db "$db" -1 -c "SET ROLE lgs_migrator" -f - -c "$(record_sql "$f")"
        count=$((count + 1))
    done
    echo "  Applied $count migration(s)."
}

echo "Waiting for Postgres at $PGHOST to accept connections..."
for i in $(seq 1 30); do
    if pg_isready -q -d postgres; then
        echo "Connected."
        break
    fi
    if [ "$i" -eq 30 ]; then
        echo "Timed out waiting for Postgres." >&2
        exit 1
    fi
    sleep 2
done

echo "Ensuring roles lgs_migrator and lgs_app..."
psql_db postgres <<'SQL'
SELECT format('CREATE ROLE %I', r) FROM unnest(ARRAY['lgs_migrator', 'lgs_app']) AS r
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r) \gexec
\getenv app_password APP_PASSWORD
ALTER ROLE lgs_app LOGIN PASSWORD :'app_password';
SQL
if [ -n "${MIGRATOR_PASSWORD:-}" ]; then
    psql_db postgres <<'SQL'
\getenv migrator_password MIGRATOR_PASSWORD
ALTER ROLE lgs_migrator LOGIN PASSWORD :'migrator_password';
SQL
else
    echo "  MIGRATOR_PASSWORD is not set, so lgs_migrator can't log in."
    psql_db postgres -c "ALTER ROLE lgs_migrator NOLOGIN PASSWORD NULL"
fi

for db in $DATABASES; do
    echo "[$db]"
    if [ -z "$(psql_db postgres -At -v db="$db" <<< "SELECT 1 FROM pg_database WHERE datname = :'db'")" ]; then
        echo "  Creating database"
        psql_db postgres -v db="$db" <<< 'CREATE DATABASE :"db" OWNER lgs_migrator'
    fi
    psql_db postgres -v db="$db" -v tz="$STORE_TZ" <<'SQL'
ALTER DATABASE :"db" OWNER TO lgs_migrator;
ALTER DATABASE :"db" SET timezone = :'tz';
SQL

    state=$(psql_db "$db" -At -F ' ' -c \
        "SELECT to_regclass('public.games') IS NOT NULL, to_regclass('public.schema_migrations') IS NOT NULL")
    has_tables=${state% *}
    has_tracking=${state#* }
    if [ "$has_tables" = f ] && [ "$has_tracking" = f ]; then
        echo "  Empty database: applying postgres/schema.sql and postgres/seed.sql"
        # stdout only holds seed.sql's setval() results; errors go to stderr.
        psql_db "$db" -1 -c "SET ROLE lgs_migrator" -f ./postgres/schema.sql -f ./postgres/seed.sql > /dev/null
    elif [ "$has_tracking" = f ]; then
        echo "  [$db] has tables but no schema_migrations, so which migrations it has is unknown." >&2
        echo "  Record them with app/Dev_Tools/migrate.py baseline, then run db-init again." >&2
        exit 1
    fi
    apply_pending_migrations "$db"

    psql_db "$db" -v db="$db" <<'SQL'
GRANT CONNECT ON DATABASE :"db" TO lgs_app;
GRANT USAGE ON SCHEMA public TO lgs_app;
GRANT SELECT, INSERT, UPDATE, DELETE, MAINTAIN ON ALL TABLES IN SCHEMA public TO lgs_app;
ALTER DEFAULT PRIVILEGES FOR ROLE lgs_migrator
    GRANT SELECT, INSERT, UPDATE, DELETE, MAINTAIN ON TABLES TO lgs_app;
GRANT TRUNCATE ON ScryfallPrintCache TO lgs_app;
SQL
done

echo "Database setup complete."
