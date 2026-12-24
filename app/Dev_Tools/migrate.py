"""Applies schema migrations (Database_Definitions/Migrations/postgres/*.sql) to the test or prod
DB, tracked in schema_migrations. Run from the repo root, like setup.py/test_setup.py:

    .venv/bin/python app/Dev_Tools/migrate.py status   --target test|prod
    .venv/bin/python app/Dev_Tools/migrate.py up       --target test|prod [--yes]
    .venv/bin/python app/Dev_Tools/migrate.py baseline --target test|prod [--through FILE] [--yes]

See Database_Definitions/Migrations/postgres/README.md for the conventions.
"""
import argparse
import hashlib
import sys
from contextlib import closing
from os import listdir, path

import db_ops

MIGRATIONS_DIR = './app/Database_Definitions/Migrations/postgres'

# postgres/schema.sql creates it too, so a DB built from that baseline starts with an empty one
# and `up` applies every migration on top.
TRACKING_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    MigrationID varchar(255) NOT NULL PRIMARY KEY,
    Checksum char(64) NOT NULL,
    AppliedAt timestamp(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    AppliedBy varchar(128) NOT NULL DEFAULT CURRENT_USER
)
"""


def _record(cursor, filename:str):
    cursor.execute("INSERT INTO schema_migrations (MigrationID, Checksum) VALUES (%s, %s)",
                   (filename, checksum(filename)))


def migration_files() -> list[str]:
    if not path.isdir(MIGRATIONS_DIR):
        return []
    return sorted(f for f in listdir(MIGRATIONS_DIR) if f.lower().endswith('.sql'))


def checksum(filename:str) -> str:
    with open(path.join(MIGRATIONS_DIR, filename), 'rb') as file:
        return hashlib.sha256(file.read()).hexdigest()


def tracking_table_exists(cursor) -> bool:
    return cursor.execute("SELECT to_regclass('public.schema_migrations')").fetchone()[0] is not None


def applied_migrations(cursor) -> dict:
    if not tracking_table_exists(cursor):
        return {}
    return {row[0]: row[1] for row in cursor.execute("SELECT MigrationID, Checksum FROM schema_migrations")}


def plan(database:str) -> tuple[bool, list[str], list[str]]:
    """Returns (tracking table exists, pending files, applied files whose contents changed since)."""
    with closing(db_ops.connect(database)) as conn:
        cursor = conn.cursor()
        exists = tracking_table_exists(cursor)
        applied = applied_migrations(cursor)
    pending, changed = [], []
    for f in migration_files():
        if f not in applied:
            pending.append(f)
        elif applied[f] != checksum(f):
            changed.append(f)
    return exists, pending, changed


def apply_migration(database:str, filename:str):
    with open(path.join(MIGRATIONS_DIR, filename), encoding='utf-8-sig') as file:
        sql = file.read()

    # Whole file + its tracking row commit together or not at all. Migrations must not issue
    # their own top-level BEGIN/COMMIT/ROLLBACK (inside a function body is fine).
    with closing(db_ops.connect(database, autocommit=False)) as conn:
        cursor = conn.cursor()
        try:
            # With no parameters, psycopg sends the file as one simple-protocol query, which may hold
            # any number of statements.
            cursor.execute(sql)
            _record(cursor, filename)
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def apply(database:str) -> list[str]:
    """Applies every pending migration to `database`, in filename order. Returns what was run."""
    exists, pending, changed = plan(database)
    if not exists:
        raise RuntimeError(
            f"[{database}] has no schema_migrations table. Run "
            f"`.venv/bin/python app/Dev_Tools/migrate.py baseline --target ...` first so already-applied "
            f"migrations aren't re-run.")
    for f in changed:
        print(f'WARNING: {f} was edited after being applied to [{database}] — not re-run.')
    for f in pending:
        print(f'Applying {f} to [{database}] ...')
        apply_migration(database, f)
    print(f'[{database}] is up to date ({len(pending)} migration(s) applied).')
    return pending


def baseline(database:str, through:str|None=None) -> list[str]:
    """Records migrations as applied without running them — for DBs where they were already run
    by hand. Also creates the tracking table, which is all it does on a DB with nothing to mark."""
    files = migration_files()
    if through:
        if through not in files:
            raise ValueError(f'{through} is not in {MIGRATIONS_DIR}')
        files = files[:files.index(through) + 1]
    with closing(db_ops.connect(database, autocommit=False)) as conn:
        cursor = conn.cursor()
        cursor.execute(TRACKING_TABLE)
        applied = applied_migrations(cursor)
        marked = [f for f in files if f not in applied]
        for f in marked:
            _record(cursor, f)
        conn.commit()
    for f in marked:
        print(f'Marked {f} as applied on [{database}].')
    print(f'[{database}] has a schema_migrations table; {len(marked)} migration(s) marked as applied.')
    return marked


def _confirm(message:str) -> bool:
    return input(f'{message} [y/N] ').strip().lower() in ('y', 'yes')


def main():
    parser = argparse.ArgumentParser(description='Apply the schema migrations to the test or prod DB.')
    parser.add_argument('command', choices=['status', 'up', 'baseline'])
    parser.add_argument('--target', choices=['test', 'prod'], required=True)
    parser.add_argument('--yes', action='store_true', help='skip the confirmation prompt for prod')
    parser.add_argument('--through', help='baseline: only mark files up to and including this one')
    args = parser.parse_args()

    database = db_ops.database_for(args.target)

    if args.command == 'status':
        exists, pending, changed = plan(database)
        print(f'Migrations: {MIGRATIONS_DIR}')
        if not exists:
            print(f'[{database}] has no schema_migrations table — run `baseline` first.')
        for f in changed:
            print(f'  changed  {f}  (edited after being applied)')
        for f in pending:
            print(f'  pending  {f}')
        print(f'[{database}]: {len(pending)} pending, {len(changed)} changed.')
        return

    if args.command == 'baseline':
        if args.target == 'prod' and not args.yes and not _confirm(f'Mark migrations as applied on PROD [{database}] without running them?'):
            sys.exit('Aborted.')
        baseline(database, args.through)
        return

    # up
    exists, pending, _ = plan(database)
    if not exists:
        apply(database)  # raises with the baseline-first instructions
    if not pending:
        print(f'[{database}] is up to date.')
        return
    if args.target == 'prod':
        print('Pending on PROD:\n' + '\n'.join(f'  {f}' for f in pending))
        if not args.yes and not _confirm(f'Apply {len(pending)} migration(s) to PROD [{database}]?'):
            sys.exit('Aborted.')
        backup = db_ops.backup_database(database, db_ops.PRE_MIGRATION_BACKUP)
        print(f'Pre-migration backup (rollback point): {backup}')
    apply(database)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.exit(f'Migration failed: {exc}')
