import sys
import secrets


def _values():
    # token_urlsafe's letters, digits, - and _ need no quoting in .env, config.ini or SQL.
    return {
        "secret_key": secrets.token_urlsafe(32),
        "app_db_password": secrets.token_urlsafe(32),
        "postgres_password": secrets.token_urlsafe(32),
    }


def print_ini(v):
    print("[Server-Info]")
    print(f'secret_key = "{v["secret_key"]}"')


def print_env(v):
    # For docker-compose's .env (see docker-compose.yml / .env.example): no quotes, and the
    # uppercase SECTION_KEY naming of API.handlers.config's env-var override. The two database
    # passwords are the app's login (lgs_app) and the Postgres superuser (db-init and db-backup).
    print(f'SERVER_INFO_SECRET_KEY={v["secret_key"]}')
    print(f'SQL_INFO_PASSWORD={v["app_db_password"]}')
    print(f'POSTGRES_PASSWORD={v["postgres_password"]}')


if __name__ == '__main__':
    values = _values()
    if '--env' in sys.argv:
        print_env(values)
    else:
        print_ini(values)
