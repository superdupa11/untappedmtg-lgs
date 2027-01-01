import os
import shutil
import subprocess
from pathlib import Path

import psycopg

import config as cf

# Single backup files, overwritten each run so they don't pile up — the pre-migration one is the
# rollback point for the most recent deploy. pg_dump writes them on this machine, under
# [SQL-Deploy] backup_dir, as <database>_<name>.dump.
TEST_REFRESH_BACKUP = 'test_refresh'
PRE_MIGRATION_BACKUP = 'pre_migration'

# Outside the repo on purpose: the Docker build copies the whole tree, and a dump holds prod data.
DEFAULT_BACKUP_DIR = '~/untappedmtg-lgs-backups'

# pg_dump/pg_restore/psql must be at least the server's major version, so Homebrew's
# postgresql@18 wins over whatever else is on PATH.
PG_BIN_DIRS = ['/opt/homebrew/opt/postgresql@18/bin', '/usr/local/opt/postgresql@18/bin']


def settings() -> dict:
    # [SQL-Info] is what the local app talks to (the test DB once test_setup.py has run);
    # [SQL-Deploy] names the prod/test databases explicitly and optionally an admin login, the role
    # every tool here connects as (the migrator, since the app's role is DML-only). Without one,
    # it's the [SQL-Info] login. SQL_INFO_*/SQL_DEPLOY_* env vars override config.ini.
    info = cf.load_config('SQL-Info')
    deploy = cf.load_config('SQL-Deploy')
    backend = str(info.get('backend', 'postgres')).lower()
    if backend != 'postgres':
        raise ValueError(f"[SQL-Info] backend '{backend}' isn't supported: these tools only run on Postgres")
    result = {
        'server': info['server'],
        'port': int(info.get('port', 5432)),
        'username': info['username'],
        'password': info['password'],
        'app_database': info['database'],
        'prod_database': deploy.get('prod_database', 'mtgapi'),
        'test_database': deploy.get('test_database', 'mtgapi_test'),
        'admin_username': deploy.get('admin_username') or info['username'],
        'admin_password': deploy.get('admin_password') or info['password'],
        'backup_dir': deploy.get('backup_dir', DEFAULT_BACKUP_DIR),
        'pg_bin_dir': deploy.get('pg_bin_dir'),
    }
    if result['prod_database'].lower() == result['test_database'].lower():
        raise ValueError('[SQL-Deploy] test_database must differ from prod_database')
    return result


def database_for(target:str) -> str:
    if target not in ('test', 'prod'):
        raise ValueError(f"Unknown target '{target}' (expected 'test' or 'prod')")
    return settings()[f'{target}_database']


def connect(database:str, autocommit:bool=True):
    # As the [SQL-Deploy] admin login; see settings(). Errors propagate.
    s = settings()
    return psycopg.connect(
        host=s['server'], port=str(s['port']), dbname=database, user=s['admin_username'],
        password=s['admin_password'], application_name='untappedmtg-lgs-devtools', autocommit=autocommit,
    )


def pg_tool(name:str) -> str:
    """Path to pg_dump/pg_restore/psql: [SQL-Deploy] pg_bin_dir, then Homebrew's postgresql@18, then PATH."""
    s = settings()
    for directory in ([s['pg_bin_dir']] if s['pg_bin_dir'] else []) + PG_BIN_DIRS:
        candidate = os.path.join(os.path.expanduser(directory), name)
        if os.path.exists(candidate):
            return candidate
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f'{name} not found. Install postgresql@18 (brew) or set [SQL-Deploy] pg_bin_dir.')
    return found


def run_pg_tool(name:str, database:str, args:list[str], **kwargs) -> subprocess.CompletedProcess:
    """Runs pg_dump/psql against `database` as the admin login. Raises if it exits non-zero; its
    stderr goes straight to the terminal."""
    s = settings()
    env = {**os.environ, 'PGPASSWORD': s['admin_password'], 'PGAPPNAME': 'untappedmtg-lgs-devtools'}
    command = [pg_tool(name), '-h', s['server'], '-p', str(s['port']), '-U', s['admin_username'], '-d', database, *args]
    return subprocess.run(command, env=env, check=True, **kwargs)


def backup_database(database:str, name:str) -> str:
    backup_dir = Path(settings()['backup_dir']).expanduser()
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = backup_dir / f'{database}_{name}.dump'
    partial = path.with_name(path.name + '.partial')
    print(f'Backing up [{database}] to {path} ...')
    # The previous backup is only replaced once the new one is complete; umask keeps it owner-only.
    run_pg_tool('pg_dump', database, ['-Fc', '-f', str(partial)], umask=0o077)
    partial.replace(path)
    return str(path)


# Leaves `public` exactly as a new database has it, so the restore lands in an empty schema.
_RESET_PUBLIC_SCHEMA = b"""
SET client_min_messages = warning;
DROP SCHEMA public CASCADE;
CREATE SCHEMA public AUTHORIZATION pg_database_owner;
GRANT USAGE ON SCHEMA public TO PUBLIC;
COMMENT ON SCHEMA public IS 'standard public schema';
"""


def _restore_into(dump_path:str, database:str):
    # Replaces everything: objects only the target had (a migration being reworked, say) go too,
    # which pg_restore --clean alone would leave behind. The reset and restore run as one
    # transaction, so a failed restore leaves the old DB in place.
    restore_sql = subprocess.run([pg_tool('pg_restore'), '--no-owner', '-f', '-', dump_path],
                                 check=True, stdout=subprocess.PIPE).stdout
    print(f'Restoring {dump_path} into [{database}] ...')
    run_pg_tool('psql', database, ['-X', '-q', '-v', 'ON_ERROR_STOP=1', '--single-transaction', '-f', '-'],
                input=_RESET_PUBLIC_SCHEMA + restore_sql, stdout=subprocess.DEVNULL)


def refresh_test_database():
    s = settings()
    prod_db, test_db = s['prod_database'], s['test_database']
    _restore_into(backup_database(prod_db, TEST_REFRESH_BACKUP), test_db)
    print(f'[{test_db}] refreshed from [{prod_db}].')
