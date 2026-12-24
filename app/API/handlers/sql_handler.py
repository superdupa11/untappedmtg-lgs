import API.handlers.db as db
from API.handlers.logs import Logging


logger = Logging()


async def init_pool():
    await db.init_pool()
    logger.debug('SQL Connection Pool initialized')


async def close_pool():
    await db.close_pool()


async def select(query: str, headers: list[str] = None, params: tuple = None):
    logger.debug(f'Select | Query: {query}')
    try:
        async with db.transaction() as crsr:
            await crsr.execute(query, params)
            rows = await crsr.fetchall()
            if headers is None:
                headers = crsr.columns
        return [{header: row[i] for i, header in enumerate(headers)} for row in rows]
    except Exception as exc:
        logger.error(f'Invalid ID Query | Message: {exc}')
        raise


async def execute(query: str, params: tuple = None) -> int | None:
    """Runs one write statement and returns its rowcount, or None (logged) if it failed."""
    logger.debug(f'Execute | Query: {query}')
    try:
        async with db.transaction() as crsr:
            await crsr.execute(query, params)
            return crsr.rowcount
    except Exception as exc:
        logger.error(f'Execute | Query: {query} | Params: {params} | Message: {exc}')
        return None


async def execute_ok(query: str, params: tuple = None) -> bool:
    """Runs one write statement; True if it succeeded, False (logged) if it failed."""
    return await execute(query, params) is not None


async def insert_returning_id(table: str, values: dict, id_column: str, now_columns: list[str] = ()) -> int | None:
    """Inserts one row and returns its new identity value, or None (logged) if it failed. `values`
    maps columns to bound values; now_columns are set to the database's current timestamp."""
    query = db.insert_returning_id_sql(table, list(values), id_column, now_columns)
    logger.debug(f'Insert Returning ID | Query: {query}')
    try:
        async with db.transaction() as crsr:
            await crsr.execute(query, tuple(values.values()))
            row = await crsr.fetchone()
        return int(row[0]) if row else None
    except Exception as exc:
        logger.error(f'Insert Returning ID | Query: {query} | Params: {tuple(values.values())} | Message: {exc}')
        return None


async def exec_transaction(statements: list[tuple[str, tuple]]) -> bool:
    """Runs (query, params) statements in one transaction: either all of them apply or none do."""
    try:
        async with db.transaction() as crsr:
            for query, params in statements:
                logger.debug(f'Exec Transaction | Query: {query}')
                await crsr.execute(query, params)
        return True
    except Exception as exc:
        logger.error(f'Exec Transaction | Message: {exc}')
        return False


async def replace_scryfall_print_cache(rows: list[tuple]) -> bool:
    """Atomically replace every row in ScryfallPrintCache with `rows` (CardName, PrintsJson,
    LegalitiesJson, TypeLine, UpdatedDate tuples). Truncate + all batched inserts share one
    transaction, so a mid-load failure rolls back to the previous cache instead of leaving the
    table empty."""
    try:
        async with db.transaction() as crsr:
            await crsr.execute("TRUNCATE TABLE ScryfallPrintCache")
            batch_size = 1000
            for i in range(0, len(rows), batch_size):
                await crsr.executemany(
                    "INSERT INTO ScryfallPrintCache (CardName, PrintsJson, LegalitiesJson, TypeLine, UpdatedDate) VALUES (?, ?, ?, ?, ?)",
                    rows[i:i + batch_size])
        return True
    except Exception as exc:
        logger.error(f'Replace ScryfallPrintCache | Message: {exc}')
        return False


async def replace_deck_cards(deck_id: int, rows: list[tuple]) -> bool:
    """Atomically replace DeckCards for one DeckID with `rows` (DeckID, CardName, Quantity,
    IsCommander, UpdateDate, ScryfallID, SetCode, Finish, ArchidektColorTag tuples). Delete + all
    batched inserts share one transaction, mirroring replace_scryfall_print_cache's pattern but
    scoped to a single deck instead of the whole table."""
    try:
        async with db.transaction() as crsr:
            await crsr.execute("DELETE FROM DeckCards WHERE DeckID = ?", (deck_id,))
            batch_size = 1000
            for i in range(0, len(rows), batch_size):
                await crsr.executemany(
                    "INSERT INTO DeckCards (DeckID, CardName, Quantity, IsCommander, UpdateDate, ScryfallID, SetCode, Finish, ArchidektColorTag) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows[i:i + batch_size])
        return True
    except Exception as exc:
        logger.error(f'Replace DeckCards | DeckID={deck_id} | Message: {exc}')
        return False
