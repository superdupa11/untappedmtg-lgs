# Migrations

Schema changes ship as `.sql` files in this folder, applied on top of the baseline, `../../postgres/schema.sql`. Each one is recorded in `schema_migrations`, so it runs exactly once per database.

## Writing one

- **Name:** `YYYY-MM-DD_short_description.sql`. Files run in filename order. If you add two on the same day, add `_01`/`_02` after the date.
- **Transactions:** each file runs in one transaction together with its tracking row. Don't add your own `BEGIN`/`COMMIT`. Statements that can't run inside a transaction (`CREATE INDEX CONCURRENTLY`, `VACUUM`) aren't supported here; run those by hand.
- **Don't edit a file once it has reached prod.** Write a new migration instead. The runner warns about applied files whose contents have changed, but never re-runs them.
- **Keep it backward-compatible.** Prod is migrated a few minutes before the new image goes live, so the old code briefly runs against the new schema. Add a column, ship the code that uses it, and drop the old one in a later migration.
- **Don't edit `schema.sql`.** It's the frozen baseline new databases start from, before every file here runs.

## Flow

1. **Dev:** write the file, then run `.venv/bin/python app/Dev_Tools/migrate.py up --target test`. If it needs rework, run `.venv/bin/python app/Dev_Tools/test_setup.py` to get a fresh prod copy, then edit and re-apply.
2. **Publish:** check `migrate.py status --target prod`, then run `migrate.py up --target prod`, which takes a `pg_dump` first (`[SQL-Deploy] backup_dir`, by default `~/untappedmtg-lgs-backups`). After that, run `setup.py`, which writes prod's schema to `../../postgres/schema_snapshot.sql`.
3. **Docker stack:** `docker/db-init` applies any unrecorded files on each `docker compose up`. It and `migrate.py` both record the file name and the SHA-256 of its bytes, so each sees what the other applied.

## Config (`app/App_Files/Config/config.ini`, local only)

```ini
[SQL-Info]
database = "mtgapi_test"      ; the local app uses the test copy

[SQL-Deploy]
prod_database = "mtgapi"
test_database = "mtgapi_test"
admin_username = "lgs_migrator"   ; owns the schema; every dev tool logs in as it
admin_password = "..."
```
