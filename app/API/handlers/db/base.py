"""The surface a database backend implements, so sql_handler never touches a driver directly. See docs/postgres_migration.md."""
from abc import ABC, abstractmethod
from contextlib import AbstractAsyncContextManager
from typing import Any, Mapping, Optional, Sequence


class Cursor(ABC):
    @abstractmethod
    async def execute(self, query: str, params: Optional[Sequence[Any]] = None) -> None: ...

    @abstractmethod
    async def executemany(self, query: str, rows: Sequence[Sequence[Any]]) -> None: ...

    @abstractmethod
    async def fetchone(self) -> Optional[Sequence[Any]]: ...

    @abstractmethod
    async def fetchall(self) -> list[Sequence[Any]]: ...

    @property
    @abstractmethod
    def rowcount(self) -> int: ...

    @property
    @abstractmethod
    def columns(self) -> list[str]: ...


class Backend(ABC):
    name: str

    @abstractmethod
    async def init_pool(self) -> None: ...

    @abstractmethod
    async def close_pool(self) -> None: ...

    @abstractmethod
    def transaction(self) -> AbstractAsyncContextManager[Cursor]:
        """One pooled connection for the duration of the block: commits when the block exits
        cleanly, rolls back and re-raises when it doesn't."""

    # SQL the app builds rather than writes out.

    @abstractmethod
    def upsert_sql(self, table: str, key_columns: Sequence[str], value_columns: Sequence[str],
                   now_columns: Sequence[str] = ()) -> str:
        """One-row upsert keyed by key_columns. Bind the key values, then the value-column values,
        in the order given; now_columns are set to the current timestamp on insert and update."""

    @abstractmethod
    def insert_returning_id_sql(self, table: str, columns: Sequence[str], id_column: str,
                                now_columns: Sequence[str] = (),
                                offset_columns: Mapping[str, tuple[str, int]] = {}) -> str:
        """One-row INSERT whose single result row is the new id_column. Bind one value per
        column, in order; now_columns are set to the current timestamp, and offset_columns map a
        column to a (unit, amount) it's set to ts_add(unit, amount) of."""

    @abstractmethod
    def ts_add(self, unit: str, amount: Optional[int] = None) -> str:
        """The current timestamp plus `amount` units ('millisecond', 'second', 'minute', 'hour' or 'day'). Without an
        amount, the amount is bound as a single ? parameter; a given amount is inlined, so it
        must be code-controlled (an int)."""

    @abstractmethod
    def lock_sql(self) -> str:
        """Takes an exclusive lock on a name (bound as one ? parameter) until the surrounding
        transaction ends."""

    @abstractmethod
    async def maintain(self) -> tuple[list[str], list[str]]:
        """Routine index/statistics upkeep on every table. Returns (tables done, tables failed)."""
