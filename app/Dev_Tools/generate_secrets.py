"""Makes the secrets a new site needs.

  generate_secrets.py                        prints config.ini's line
  generate_secrets.py --env                  prints .env's lines
  generate_secrets.py --write-env TIME_ZONE  writes a whole .env for a computer in the store or at
                                             home (docs/store_setup.md), from .env.example in the
                                             current folder. Run in a container, so that computer
                                             doesn't need Python: standard library only.
"""
import os
import re
import secrets
import sys
from zoneinfo import ZoneInfo

STORE_LINES = """\
# A computer in the store or at home (docs/store_setup.md): docker-compose.store.yml opens the site
# on SITE_PORT, and leaves out Nginx Proxy Manager and Watchtower.
COMPOSE_PATH_SEPARATOR=,
COMPOSE_FILE=docker-compose.yml,docker-compose.store.yml
SITE_PORT=8080

"""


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


def store_env(example, v, time_zone):
    """.env.example with the secrets and time zone filled in, and docker-compose.store.yml on."""
    for name, value in (("SERVER_INFO_SECRET_KEY", v["secret_key"]), ("SQL_INFO_PASSWORD", v["app_db_password"]),
                        ("POSTGRES_PASSWORD", v["postgres_password"]), ("TZ", time_zone)):
        example, found = re.subn(rf"^{name}=.*$", f"{name}={value}", example, flags=re.MULTILINE)
        if found != 1:
            raise ValueError(f".env.example should have one {name} line, not {found}")
    return STORE_LINES + example


def write_env(time_zone):
    try:
        if "/" not in time_zone:
            raise ValueError
        ZoneInfo(time_zone)
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError
        sys.exit(f"{time_zone!r} isn't a time zone name. Use one like America/New_York.")
    with open(".env.example", encoding="utf-8") as f:
        text = store_env(f.read(), _values(), time_zone)
    try:
        # Never over an existing one: it holds the password its database was made with.
        fd = os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        sys.exit("There's already a .env here, so nothing was changed. Keep it: the site's database needs its passwords.")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    # The container is root. On Linux, give the file to whoever owns the folder.
    folder = os.stat(".")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        os.chown(".env", folder.st_uid, folder.st_gid)
    print(f"Wrote .env, with new passwords and the time zone {time_zone}.")


if __name__ == '__main__':
    if '--write-env' in sys.argv:
        args = sys.argv[sys.argv.index('--write-env') + 1:]
        if len(args) != 1:
            sys.exit("Add your time zone, such as: --write-env America/New_York")
        write_env(args[0])
        sys.exit()
    values = _values()
    if '--env' in sys.argv:
        print_env(values)
    else:
        print_ini(values)
