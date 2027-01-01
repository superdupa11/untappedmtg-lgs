"""Postgres backend: a psycopg 3 async pool. Queries arrive in the app's `?` placeholder style and
are rewritten for psycopg on the way in (sqltext.qmark_to_format). Adapted from
UntappedMTG Central."""
from contextlib import asynccontextmanager

from psycopg.conninfo import make_conninfo
from psycopg.types.string import TextLoader
from psycopg_pool import AsyncConnectionPool

from API.handlers.db.base import Backend, Cursor
from API.handlers.db.sqltext import qmark_to_format
from API.handlers.logs import Logging


logger = Logging()


class PostgresCursor(Cursor):
    def __init__(self, crsr):
        self._crsr = crsr

    async def execute(self, query, params=None):
        if params:
            await self._crsr.execute(qmark_to_format(query), params)
        else:
            await self._crsr.execute(query)

    async def executemany(self, query, rows):
        await self._crsr.executemany(qmark_to_format(query), rows)

    async def fetchone(self):
        return await self._crsr.fetchone()

    async def fetchall(self):
        return await self._crsr.fetchall()

    @property
    def rowcount(self):
        return self._crsr.rowcount

    @property
    def columns(self):
        return [d.name for d in self._crsr.description]


async def _configure(conn) -> None:
    # uuid columns (the Scryfall oracle IDs) read as their lowercase text, the way the app has
    # always handled them, rather than as uuid.UUID objects that json.dumps can't serialize.
    conn.adapters.register_loader("uuid", TextLoader)


class PostgresBackend(Backend):
    name = 'postgres'

    def __init__(self, settings: dict):
        # Timestamps are timestamp(3) holding the store's local time.
        # The session keeps the database's own timezone setting (the store's zone, set by db-init),
        # so CURRENT_TIMESTAMP stored into those columns is store time.
        self._conninfo = make_conninfo(
            host=settings['server'], port=str(settings.get('port', 5432)), dbname=settings['database'],
            user=settings['username'], password=settings.get('password') or None, application_name='untappedmtg-lgs',
        )
        self._pool = None

    async def init_pool(self):
        self._pool = AsyncConnectionPool(self._conninfo, min_size=1, max_size=10, open=False, configure=_configure)
        await self._pool.open(wait=True)
        logger.debug('SQL Connection Pool initialized')

    async def close_pool(self):
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
            logger.debug('SQL Connection Pool closed')

    @asynccontextmanager
    async def transaction(self):
        # The pool's connection block commits on a clean exit, rolls back if the block raises, and
        # discards a broken connection instead of returning it.
        async with self._pool.connection() as conn:
            async with conn.cursor() as crsr:
                yield PostgresCursor(crsr)

    def upsert_sql(self, table, key_columns, value_columns, now_columns=()):
        # Needs a unique index or constraint on exactly key_columns.
        columns = [*key_columns, *value_columns, *now_columns]
        values = ["?"] * (len(key_columns) + len(value_columns)) + ["CURRENT_TIMESTAMP"] * len(now_columns)
        updates = [f"{c} = EXCLUDED.{c}" for c in value_columns] + [f"{c} = CURRENT_TIMESTAMP" for c in now_columns]
        action = f"DO UPDATE SET {', '.join(updates)}" if updates else "DO NOTHING"
        return (f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(values)}) "
                f"ON CONFLICT ({', '.join(key_columns)}) {action}")

    def insert_returning_id_sql(self, table, columns, id_column, now_columns=(), offset_columns={}):
        values = (["?"] * len(columns) + ["CURRENT_TIMESTAMP"] * len(now_columns)
                  + [self.ts_add(unit, amount) for unit, amount in offset_columns.values()])
        return (f"INSERT INTO {table} ({', '.join([*columns, *now_columns, *offset_columns])}) "
                f"VALUES ({', '.join(values)}) RETURNING {id_column}")

    def ts_add(self, unit, amount=None):
        if unit not in ('millisecond', 'second', 'minute', 'hour', 'day'):
            raise ValueError(f"Unsupported ts_add unit '{unit}'")
        if amount is None:
            return f"(CURRENT_TIMESTAMP + ? * INTERVAL '1 {unit}')"
        return f"(CURRENT_TIMESTAMP + INTERVAL '{int(amount)} {unit}')"

    def lock_sql(self):
        return "SELECT pg_advisory_xact_lock(hashtextextended(?, 0))"

    async def maintain(self):
        """ANALYZE each table so the planner's statistics stay current. Autovacuum handles the
        rest, so there is no index rebuild here."""
        async with self.transaction() as crsr:
            await crsr.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
            tables = [row[0] for row in await crsr.fetchall()]
        done, failed = [], []
        for table in tables:
            try:
                # Names come from pg_tables (the DB's own catalog, never user input).
                async with self.transaction() as crsr:
                    await crsr.execute(f'ANALYZE "{table}"')
                done.append(table)
            except Exception as exc:
                logger.error(f"Index maintenance: failed to ANALYZE {table} | Message: {exc}")
                failed.append(table)
        return done, failed
