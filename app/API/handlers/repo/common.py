"""Helpers the repo modules share. See repo/__init__.py."""
from datetime import time
from fractions import Fraction
from typing import Any, Callable, Iterable, Mapping, Optional

import API.handlers.sql_handler as sql
from API.handlers.logs import Logging


logger = Logging()

PATCH_UPDATOR = 'MTG-PATCH-API'
STATS_CREATOR = 'MTG-Stats'


def clip(width: int) -> Callable[[Any], Optional[str]]:
    """A converter for text bound to a column `width` characters wide. The stored procedures
    declared their parameters at the column's width, so SQL Server cut longer text short instead of
    failing the write; this keeps that behavior."""
    def convert(value):
        return None if value is None else str(value)[:width]
    return convert


def as_bool(value) -> Optional[bool]:
    """For bit columns (boolean on Postgres): any non-zero number counts as true, as SQL Server's
    conversion to bit did."""
    return None if value is None else bool(value)


def as_int(value) -> Optional[int]:
    """Whole numbers truncated toward zero, as SQL Server converts a decimal to an INT parameter.
    (Postgres would round 0.5 up instead.)"""
    return None if value is None else int(float(value))


def as_float2(value) -> Optional[float]:
    """Numbers rounded to 2 places, as build_proc_params sent them to the procedures."""
    return None if value is None else round(float(value), 2)


def as_time(value) -> Optional[time]:
    """'HH:MM' or 'HH:MM:SS' (what the tablets send) as a time of day, the way SQL Server read the
    same string into a TIME parameter."""
    if value is None or isinstance(value, time):
        return value
    parts = [int(float(p)) for p in str(value).strip().split(':')]
    while len(parts) < 3:
        parts.append(0)
    hours, minutes, seconds = parts[:3]
    return time(hours, minutes, seconds)


def patch_statement(table: str, key_column: str, key, changes: Mapping[str, Any],
                    columns: Mapping[str, tuple[str, Callable]], stamp: Mapping[str, Any] = None,
                    clear: Iterable[str] = ()) -> tuple[str, tuple] | None:
    """The UPDATE a `MTG_Stats_Patch_*` procedure ran: only the columns given a non-None value
    change. `changes` is keyed by the API's names (matched case-insensitively, as procedure
    parameters were); `columns` maps each lowercase name to (column, converter), and optionally the
    SQL that stores the converted value in place of a plain `?`. `stamp` sets
    extra columns unconditionally (UpdateDate, UpdatorID); a value of None there means the
    database's current timestamp. `clear` names the fields to set to NULL, which a None in
    `changes` doesn't do. Returns None when a name isn't one of `columns`: the procedure would have
    refused an unknown parameter."""
    sets, params = [], []
    for name, value in changes.items():
        spec = columns.get(name.lower())
        if spec is None:
            logger.error(f"Patch {table} | unknown field '{name}'")
            return None
        if value is None:
            continue
        column, convert, value_sql = (*spec, '?')[:3]
        sets.append(f"{column} = {value_sql}")
        params.append(convert(value))
    for name in clear:
        spec = columns.get(name.lower())
        if spec is None:
            logger.error(f"Patch {table} | unknown field '{name}'")
            return None
        sets.append(f"{spec[0]} = NULL")
    for column, value in (stamp or {}).items():
        if value is None:
            sets.append(f"{column} = CURRENT_TIMESTAMP")
        else:
            sets.append(f"{column} = ?")
            params.append(value)
    if not sets:
        return f"SELECT {key_column} FROM {table} WHERE {key_column} = ?", (key,)
    return f"UPDATE {table} SET {', '.join(sets)} WHERE {key_column} = ?", (*params, key)


async def patch(table: str, key_column: str, key, changes: Mapping[str, Any],
                columns: Mapping[str, tuple[str, Callable]], stamp: Mapping[str, Any] = None,
                clear: Iterable[str] = ()) -> bool:
    try:
        statement = patch_statement(table, key_column, key, changes, columns, stamp, clear)
    except (TypeError, ValueError) as exc:
        # A value the procedure's typed parameter would have refused, e.g. a non-numeric ID.
        logger.error(f"Patch {table} | {key_column}={key} | Message: {exc}")
        return False
    if statement is None:
        return False
    return await sql.execute_ok(*statement)


def _round_half_away(value: Fraction, places: int) -> Fraction:
    scale = 10 ** places
    scaled = value * scale
    whole = scaled.numerator // scaled.denominator
    if scaled - whole >= Fraction(1, 2):
        whole += 1
    return Fraction(whole, scale)


def percent(numerator, denominator, places: int = 0) -> Optional[str]:
    """SQL Server's FORMAT(numerator / CAST(denominator AS FLOAT), 'P<places>') for the en-US
    culture: '33%' for P0, '33.33%' for 'P' (2 places), rounded half away from zero as .NET does.
    None when either side is NULL or the denominator is 0, where FORMAT returned NULL."""
    if numerator is None or denominator in (None, 0):
        return None
    value = _round_half_away(Fraction(int(numerator) * 100, int(denominator)), places)
    whole, frac = divmod(value.numerator * 10 ** places // value.denominator, 10 ** places)
    text = f"{whole:,}"
    if places:
        text += f".{frac:0{places}d}"
    return text + "%"
