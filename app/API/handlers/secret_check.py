"""Refuses settings that would leave a store open to forged logins (Tududi 476).

Session tokens are signed with [Server-Info] secret_key. A store that keeps .env.example's
placeholder signs them with a key anyone can read in the public repo, so anyone could sign an
Admin token. The server checks the settings at startup and won't run with a bad one, and the admin
settings page won't save one.
"""

MIN_SECRET_KEY_LENGTH = 32
PLACEHOLDER_PREFIX = "CHANGE_ME"
GENERATE_HINT = "Generate one with: python3 app/Dev_Tools/generate_secrets.py --env"


def _is_placeholder(value) -> bool:
    return isinstance(value, str) and value.strip().upper().startswith(PLACEHOLDER_PREFIX)


def secret_key_problem(key) -> str | None:
    """Why this secret_key can't be used, or None when it's fine."""
    if key is None or key == "":
        return "secret_key is not set."
    if not isinstance(key, str):
        return "secret_key must be text."
    if _is_placeholder(key):
        return "secret_key is still the CHANGE_ME placeholder from .env.example."
    if len(key) < MIN_SECRET_KEY_LENGTH:
        return f"secret_key is {len(key)} characters long; it needs at least {MIN_SECRET_KEY_LENGTH}."
    return None


def startup_problems(server_info: dict, sql_info: dict) -> list[str]:
    """Every setting that should stop the server from starting."""
    problems = []
    key_problem = secret_key_problem(server_info.get("secret_key"))
    if key_problem:
        problems.append(f"[Server-Info] {key_problem} {GENERATE_HINT}")
    if _is_placeholder(sql_info.get("password")):
        problems.append("[SQL-Info] password is still the CHANGE_ME placeholder from .env.example. "
                        "Set SQL_INFO_PASSWORD to a long random password.")
    return problems
