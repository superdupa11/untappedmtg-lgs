"""Rewrites the app's qmark-style SQL (`?` placeholders) into the
`%s` style psycopg binds. Shared with the dev tools, which talk to Postgres directly."""
import re
from functools import lru_cache


# A single-quoted SQL literal (with '' escapes), a placeholder, or a percent sign.
_TOKEN = re.compile(r"'(?:[^']|'')*'|\?|%")


@lru_cache(maxsize=2048)
def qmark_to_format(query: str) -> str:
    """`?` outside string literals becomes `%s`. Every literal `%`, inside a string literal or not,
    is doubled: psycopg scans the whole query text for placeholders once parameters are bound.
    Only call this for queries that are executed with parameters."""
    def replace(match):
        token = match.group(0)
        if token == "?":
            return "%s"
        if token == "%":
            return "%%"
        return token.replace("%", "%%")
    return _TOKEN.sub(replace, query)
