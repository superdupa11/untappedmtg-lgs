import sql_definition_changes as sdc
import db_ops


if __name__ == '__main__':
    try:
        # Snapshot from prod explicitly — [SQL-Info] points the local app at the test copy.
        # Run `migrate.py up --target prod` before this, so the snapshot includes them.
        prod_db = db_ops.database_for('prod')
        sdc.pg_schema_snapshot('./app/Database_Definitions', database=prod_db)
        print("Setup Updates Complete!")
    except Exception as exc:
        raise SystemError(exc)
