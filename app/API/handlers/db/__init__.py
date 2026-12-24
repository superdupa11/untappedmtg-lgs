"""The app's database: one PostgresBackend, created by init_pool(). See docs/postgres_migration.md."""
from typing import Mapping, Optional, Sequence

import API.handlers.config as cf
from API.handlers.db.base import Backend
from API.handlers.db.postgres import PostgresBackend


_backend: Backend | None = None


def _create_backend(settings: dict) -> Backend:
    # Before 2026-12 this could be 'mssql', and a config.ini from then may still say so.
    name = str(settings.get('backend', 'postgres')).lower()
    if name != 'postgres':
        raise ValueError(f"[SQL-Info] backend '{name}' isn't supported: the app only runs on Postgres")
    return PostgresBackend(settings)


async def init_pool():
    global _backend
    _backend = _create_backend(cf.load_config('SQL-Info'))
    await _backend.init_pool()


async def close_pool():
    global _backend
    if _backend is not None:
        await _backend.close_pool()
        _backend = None


def _require() -> Backend:
    if _backend is None:
        raise RuntimeError('Database pool is not initialized; call init_pool() first')
    return _backend


def transaction():
    return _require().transaction()


def upsert_sql(table: str, key_columns: Sequence[str], value_columns: Sequence[str],
               now_columns: Sequence[str] = ()) -> str:
    return _require().upsert_sql(table, key_columns, value_columns, now_columns)


def insert_returning_id_sql(table: str, columns: Sequence[str], id_column: str, now_columns: Sequence[str] = (),
                            offset_columns: Mapping[str, tuple[str, int]] = {}) -> str:
    return _require().insert_returning_id_sql(table, columns, id_column, now_columns, offset_columns)


def ts_add(unit: str, amount: Optional[int] = None) -> str:
    return _require().ts_add(unit, amount)


def lock_sql() -> str:
    return _require().lock_sql()


async def maintain() -> tuple[list[str], list[str]]:
    return await _require().maintain()
