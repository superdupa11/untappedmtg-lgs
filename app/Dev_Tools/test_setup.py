import argparse
import sql_definition_changes as sdc
import db_ops
import migrate


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Rebuild the test DB from a fresh prod backup.')
    parser.add_argument('--no-refresh', action='store_true', help='skip the prod backup/restore; just apply pending migrations to the existing test DB')
    args = parser.parse_args()
    try:
        settings = db_ops.settings()
        test_db = settings['test_database']
        if not args.no_refresh:
            db_ops.refresh_test_database()
        migrate.apply(test_db)
        sdc.pg_schema_snapshot('./app/Database_Definitions', database=test_db)
        if settings['app_database'] != test_db:
            print(f"WARNING: [SQL-Info] database is '{settings['app_database']}', not '{test_db}' — "
                  f"the local app is NOT using the test copy. Update config.ini.")
        print("Test Setup Updates Complete!")
    except Exception as exc:
        raise SystemError(exc)

