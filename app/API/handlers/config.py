import io
import json
import configparser
import os
import sys
from pathlib import Path

from API.handlers.files import atomic_write

# Anchored on this file rather than the working directory, so it's /app in the container and
# <repo>/app on a dev machine, whichever directory the server or a cron job starts in.
APP_DIR = Path(__file__).resolve().parents[2]
APP_FILES_DIR = APP_DIR / "App_Files"
CONFIG_PATH = str(APP_FILES_DIR / "Config" / "config.ini")

_warned_missing_config = False


def _env_prefix(section):
    return f"{section.upper().replace('-', '_')}_"


def _warn_missing_config():
    # stderr, not Logging: Logging reads its level from this config. Warned rather than raised
    # because the VPS stack has no config.ini by design and runs on env vars alone; elsewhere this
    # line explains the KeyError that follows it.
    global _warned_missing_config
    if not _warned_missing_config:
        _warned_missing_config = True
        print(f"WARNING: {CONFIG_PATH} not found; settings come from environment variables only", file=sys.stderr)


def load_config(section):
    config = configparser.ConfigParser(interpolation=None)
    if not config.read(CONFIG_PATH):
        _warn_missing_config()
    config_options = {}
    if config.has_section(section):
        for item in config.items(section):
            config_options[item[0]] = json.loads(config.get(section, item[0]))

    # Env vars override config.ini so secrets can be injected at deploy time
    # instead of baked into the image/build context (e.g. SQL_INFO_PASSWORD).
    prefix = _env_prefix(section)
    for env_name, env_value in os.environ.items():
        if not env_name.startswith(prefix):
            continue
        key = env_name[len(prefix):].lower()
        try:
            config_options[key] = json.loads(env_value)
        except json.JSONDecodeError:
            config_options[key] = env_value

    return config_options


def save_config(config: configparser.ConfigParser) -> None:
    # Replaced in one step: the server and the cron jobs read this file all the time
    # (central_sync re-reads its API key on every call), and a truncate-then-write would let one
    # of those reads find it empty.
    buffer = io.StringIO()
    config.write(buffer)
    atomic_write(CONFIG_PATH, buffer.getvalue().encode())


def get_store_name() -> str:
    """The store's display name, as registered with Central (see
    API.handlers.central_sync.register_with_central / update_central_registration) — falls
    back to the product name for instances that haven't registered with Central yet."""
    return load_config("Central-Sync").get("instance_name") or "UntappedMTG LGS"
