# Postgres migration

The LGS moved from SQL Server to PostgreSQL in December 2026, so that it's easier to self-host. SQL Server needs at least 2 GB of memory just to start, has no ARM image, requires accepting Microsoft's EULA, caps Express databases at 10 GB, and puts Microsoft's ODBC driver into the app image. Postgres runs in about 150–250 MB, has ARM images, and psycopg's binary wheel bundles libpq.

The app now runs only on Postgres. This file records the decisions behind the schema and the SQL that still matter, and how the two versions were compared. The SQL Server code, procedures and copy tools it names were removed at the end of the move.

## Preflight findings

What the SQL Server database looked like before the move, from a read-only check of its catalog, procedures and stored values.

### Server and clock

- SQL Server 15.0.4510.2 Express, collation `SQL_Latin1_General_CP1_CI_AS`: case-insensitive, and `=` ignores trailing spaces.
- `GETDATE()` ran on the SQL Server host's time zone, so stored `datetime` values are naive store-local times. `GETDATE()` appears on 83 lines (29 in Python, 54 in procs), and Python adds 29 `datetime.now()` calls on the container's `TZ` clock.
- **For self-hosting,** the database clock and the container's clock must come from the same setting. On SQL Server, `GETDATE()` was whatever zone its host ran in. The two clocks disagreeing has already caused one bug (Tududi 433). In the Postgres stack, the database's `timezone` comes from the same `TZ` the app container gets.

### Objects

- 39 tables (38 plus `SchemaMigrations`), 72 procedures, 1 view.
- No functions, triggers, synonyms, sequences, table types or computed columns.
- 1 check constraint (`CK_PricingRules_Operator`) and 7 foreign keys, all `NO ACTION` and trusted.
- The view, `GameWinners`, uses only bracket quoting.

### Primary keys

18 tables have no primary key. For 15 of them, each value of the identity column is unique, so Postgres can make the identity column the key. The other 3 have no identity column, and their natural keys have no duplicates on test or prod:

| Table | Key for Postgres |
|---|---|
| `GameDamageStats` | (`GameID`, `DealingDeckID`, `DamagedDeckID`) |
| `ScryfallCards` | (`ScryfallOracleID`); also the upsert key, below |
| `Teams` | (`TeamID`, `PlayerID`) |

### Upsert keys

No `MERGE` anywhere. Four procs upsert with `IF [NOT] EXISTS`, and each becomes `INSERT … ON CONFLICT`, which needs a `UNIQUE` key:

| Table | Key | Unique key today | Duplicates |
|---|---|---|--:|
| `PlayerLeaderboardSnapshots` | (`GameID`, `PlayerID`) | yes | 0 |
| `RevokedPlayerTokens` | (`Jti`) | yes | 0 |
| `ScryfallPrintCache` | (`CardName`) | yes (PK) | 0 |
| `ScryfallCards` | (`ScryfallOracleID`) | **no**: add it | 0 |

### Indexes

- Four filtered unique indexes, all `WHERE col IS NOT NULL`: `UQ_APIUsers_Email`, `UQ_Decks_DeckUUID`, `UQ_Games_GameUUID`, `UQ_Players_PlayerUUID`. A plain Postgres `UNIQUE` already allows any number of NULLs, so a plain constraint or a partial index does the same job.
- String-keyed unique keys are case-insensitive on SQL Server: `APIUsers.Username`, `APIUsers.Email`, `ScryfallPrintCache.CardName`, the `…UUID` keys, `RevokedPlayerTokens.Jti`, `DeviceAuthSessions.SessionID` and `TournamentMatches`' slot key (`Stage`). Username, Email and CardName need `citext` to stay that way. The UUIDs, `Jti` and `SessionID` are all lowercase, so they can be `varchar`.
- Only 2 other indexes: `IX_GameDetails_GameID_PositionID` and `IX_PlayerLeaderboardSnapshots_Player_Latest`.

### Types that need a decision

| Columns | SQL Server | Postgres | Notes |
|---|---|---|---|
| 15 tournament and elimination-method columns | `tinyint` | `smallint` | `smallint` holds every `tinyint` value |
| `Games.GameTime`, `GameTurns.GameTurnTime` | `time(7)` | `time(6)` | Durations. No value uses the 7th digit |
| `EliminationMethodCards.ScryfallOracleID`, `ScryfallCards.ScryfallOracleID` | `uniqueidentifier` | `uuid` | pyodbc returns these uppercase and psycopg lowercase, so API and sync output change case. Central stores the value as display-only text |
| `GameFormats.GameFormatCode` | `char(10)` | `citext` with a length check | Padded to 10 (`'CMDR      '`). Five queries `RTRIM` it; `game_formats.py` (3), `device_auth.py` and `decks.py` (2) return it padded. Upkeep stores `gameFormatCode` but never reads it, so trimming is safe. Trim on copy |
| `Colors.ColorLetter` | `nchar(1)` | `varchar(1)` | |
| `Decks.CMC` | `float` | `double precision` | |
| everything `datetime` | `datetime` | `timestamp(3)` | |

### Case and whitespace

| Column(s) | Finding | Handling |
|---|---|---|
| `Players.PlayerName`, `Decks.Name`, `ScryfallPrintCache.CardName` | The only `LIKE` searches (`games.py` ×2, `scryfall.py`), case-insensitive today | `citext` |
| `GameFormats.GameFormatCode` | Mixed case (`CMDR`, `TwoHG-Lim`); `central_sync.py` looks a format up by Central's code | `citext`, trimmed |
| `ColorIdentities.IdentityCode`, `DeckCards.SetCode` | All uppercase | Check how each is compared in Phase 2 |
| `Decks.CommanderSetCode`, `Decks.Commander2SetCode` | Mostly lowercase, 3 uppercase | Check in Phase 2; lowercase on copy if only Scryfall lookups use them |
| `Decks.Name` | 1 trailing space | `citext`; leave the value |
| `Decks.Description`, `ScryfallPrintCache.TypeLine` | Case-only and trailing-space variants | None: display only |
| Literal-compared columns (`Stage`, `Status`, `Finish`, `LegalityStatus`, `Visibility`) | Each spelled one way | None |
| `CreatorID`, `UpdatorID` | Usernames, not IDs | `varchar` |

### Text stored as `?`

One value: `Decks.CommanderArtist` holds `Volkan Ba?a` (Volkan Baǵa), the same value Central found in the copy it synced. The cause is `build_proc_params` in `sql_handler.py`, which writes string values as `'…'` literals without the `N` prefix, so any character outside Windows-1252 becomes `?`. Six write paths use it: the deck, player, game and game-detail patches in `API/classes/`, and Central's player and deck edits in `central_sync.py`. Phase 2 binds those values as parameters instead. The value was corrected after the copy. Values already holding non-ASCII text (23 in `DeckCards.CardName`, 138 in `ScryfallPrintCache.CardName`) came in through parameterized or `N'…'` paths.

### Bug found: `MTG_Stats_Patch_Game`'s `@updatorId` is one character

The proc declares `@updatorId NVARCHAR` with no length, which SQL Server reads as `nvarchar(1)`. It's latent: no caller passes it (`GamePatch` has no such field), so every game patch records `MTG-PATCH-API`, and no stored value was truncated. Phase 2 replaces the proc. The Python version should stamp the signed-in user with `updator_id()`, as the other patches do.

## Parity harness

From Central's `tests/parity/`, adapted to the LGS:
- `tests/parity/snapshot_endpoints.py --base-url URL --as-user USERNAME --out DIR` GETs 292 pages and `/api` reads. They cover every leaderboard category, list filter, sort and page, the 404s, the guest views, and detail pages for the lowest and highest 3 IDs of each entity. It signs its own session token for `--as-user` (use an admin) with the local `config.ini`'s `secret_key`, so it needs no password. It leaves out every endpoint that calls Archidekt, Scryfall or Central, or that reports cron and log state.
- `tests/parity/diff_snapshots.py BASELINE CANDIDATE [--ignore-order]` is Central's, unchanged. It exits 1 on any difference; use `--ignore-order` across engines.
- `tests/parity/db_smoke.py` drives every write path with throwaway rows, checks what it wrote and removes them.
- `tests/parity/sync_payloads.py` captures every payload the Central sync would send, without contacting Central.
- `tests/parity/decklist_checks.py` runs the decklist check write on the test database and rolls it back.

Run the app on loopback against the test copy with Central sync off. `/games/create` otherwise pulls pending edits from Central before it renders, which writes to the database between snapshots. From `app/`:

```bash
SERVER_INFO_HOST=127.0.0.1 SERVER_INFO_PORT=8765 \
  SERVER_INFO_UVICORN_RELOAD=false SERVER_INFO_MAILTRAP_KEY="" CENTRAL_SYNC_ENABLED=false ../.venv/bin/python main.py
```

A fresh worktree also needs `App_Files/ScryfallBulkData/default-cards.jsonl`, linked from the main checkout. Without it, startup downloads the bulk file and rebuilds `ScryfallPrintCache`.

**Calibration (2026-12-06):** two runs against `MTGAPI_Test` on the same build were byte-identical on all 292 endpoints, with no errors in the server log. Take a baseline and its candidate on the same day, since the `date_days` filters move with the clock.

## Phase 1

`app/API/handlers/db/` is Central's adapter: `base.py` (the interface), `mssql.py` (aioodbc, with the LGS's `pool_recycle=300` and closing a connection after any error), `sqltext.py` (`?` → `%s` for psycopg), and `__init__.py`, which picked the backend from `[SQL-Info] backend`. `mssql.py` is gone since the move. `sql_handler` runs everything through `db.transaction()`, and index maintenance through `db.maintain()`.

## Phase 2

Every write that went through a procedure is now a Python function in `app/API/handlers/repo/` (`lookups`, `players`, `decks`, `games`, `formats`, `users`, `reports`), each naming the procedure it replaced. Callers never build SQL text from values any more: `escape_sql_string`, `build_proc_params`, `updator_param`, `where_builder` and the `exec_stored_proc*` helpers are gone, and `sql_handler` adds `execute`, `execute_ok` and `insert_returning_id`.

**Rules the app's SQL follows now,** so it runs on both engines (Central's table, plus what the LGS needed):
- `CURRENT_TIMESTAMP` for `GETDATE()`; `db.ts_add(unit, n)` for `DATEADD`; `COALESCE` for `ISNULL`; `ORDER BY … OFFSET 0 ROWS FETCH NEXT n ROWS ONLY` for `TOP n`; `AS alias` for `[alias]`; `VARCHAR` for `NVARCHAR` in casts.
- `bit` columns (`APIUsers.Active`, `Players.Active`, `Players.OptionalEmails`, `DeathMessages.Friendly`, `EliminationMethods.HasCardReference`, `GameFormats.CommanderDamage`/`HasPoisonCounters`/`HasTeams`/`SharedTeamResources`, `GameLayouts.DefaultHasTeams`/`SharedTeamResources`, `GameTurnPlayerStates.IsEliminated`, `DeckCards.IsCommander`) are compared and written with a bound Python `bool`, never `= 1`: Postgres has no `boolean = integer`. `Decks.Active` and `GameFormats.Active` are `int` and stay `= 1`.
- `FORMAT(…)` moved to Python: dates with `strftime('%m-%d-%Y')`, win rates with `repo.common.percent()`, which matches `'P0'`/`'P'` (`33%`, `33.33%`) and rounds half away from zero as .NET did.
- Procedure parameters cut over-long text to their declared width, where a direct `INSERT`/`UPDATE` fails. `repo.common.clip(width)` keeps that, and the converters keep each parameter's type conversion (`@cost INT` truncates 123.45 to 123; a `BIT` parameter stores any non-zero number as 1).
- Every list ends its `ORDER BY` in a unique key, and lists that came from queries with no `ORDER BY` are ordered by their identity column (the order SQL Server's heaps returned).
- Central's sync watermark stays a string literal in the delta queries, checked against a strict timestamp pattern first (`central_sync._watermark`). A bound `datetime` would compare a hair newer than a `datetime` column's 1/300 s tick on SQL Server and re-send the boundary row on every run.

**Verification (2026-12-06), `main` vs this branch on `MTGAPI_Test`, both on SQL Server:**
- `db_smoke.py`: 123/123 on both. The observed state is identical except that text outside Windows-1252 is now stored as typed: `★` and `Baǵa` in player and deck names, notes, descriptions, death messages, elimination methods, formats and layouts, where `main` stores `?`.
- Endpoints: 168 of 292 byte-identical. Of the other 124:
  - 85 differ only by `GameFormatCode`'s `char(10)` padding, which every query now trims (`'CMDR      '` → `'CMDR'`);
  - 6 only by Scryfall oracle IDs, now lowercase (decided 2026-12-06);
  - 21 only in row order;
  - 12 in which tied rows come first, or make a cut (leaderboards, the home page's top lists, deck matchups): ties are now broken by ID;
  - `/api/players/elo` and `/leaderboard?cat=elo`: live ELO is ±1 for 4 of 7 rated players. It depends on the order of seats within a game, which SQL Server's plan decided (it isn't `GameDetails.ID` order in 97 of 554 games); now it's `GameDetails.ID`. Postgres would have shifted it anyway.

**Behavior changes, all intended:**
- Text outside Windows-1252 is stored as typed (the `?` bug).
- **ELO now updates after every finished game.** `PATCH /api/games/{id}`'s lookup named 4 of its 5 columns, so `GameFormatId` held the winning deck's ID and `update_player_elo` recalculated a format with no games. Only offline imports and the manual recalculation updated `Players.ELO`.
- `GameCompleted` and device sessions' `ExpiresAt` come from the database clock, like `CreateDate`, instead of Python's.
- A device session request with `game_detail_id` no longer fails (the procedure had no such parameter; Upkeep never sends it).
- `GET /api/gameFormats` and `/api/damageTypes` with a page other than 1 and a size other than 50 put `OFFSET` before `ORDER BY`, which failed; they work now.
- SQL injection closed: `GET/DELETE /api/device/session/{id}` (no sign-in needed), the elimination method card's oracle ID, and the layout key lookup built their queries from request text.

## Phase 3

- `db/postgres.py`: psycopg 3 pool; sessions keep the database's `timezone` (naive store-local timestamps, as on SQL Server); `uuid` reads as lowercase text. `requirements.txt` adds `psycopg[binary,pool]==3.3.6`.
- `postgres/schema.sql`: generated by `Dev_Tools/mssql_to_pg_schema.py` from `MTGAPI_Test`, two FK names tidied by hand. A primary key on every table, `citext` for names, emails, card names, the format code and layout key, `uuid` oracle IDs, partial unique indexes, `schema_migrations`. A frozen baseline: changes go in `Migrations/postgres/`. `postgres/schema_snapshot.sql` is `pg_dump --schema-only` of the local test copy.
- `Dev_Tools/copy_mssql_to_pg.py`: COPY, then row counts and a SHA-256 per table; trims `GameFormatCode` and lowercases oracle IDs. `MTGAPI_Test` → local `mtgapi_test`: all 38 tables verified in under 5 s.
- `migrate.py`, `db_ops.py`, `setup.py`, `test_setup.py`, `sql_definition_changes.py` work on both engines, picked by `[SQL-Info] backend`; `Dev_Tools/config.py` now honors `SQL_INFO_*`/`SQL_DEPLOY_*` env overrides. SQL Server migrations stay in `Migrations/`, Postgres's go in `Migrations/postgres/`. Tested on local Postgres 18: `migrate.py` status, up and the changed-file warning; `test_setup.py`'s refresh (0600 dump; the restore removes test-only objects and keeps the timezone).
- Docker: `docker/db-init/` is now the Postgres `db-init` (`lgs_migrator` owns the schema, `lgs_app` gets DML and MAINTAIN, the database timezone comes from `TZ`) and `backup.sh` (nightly `pg_dump -Fc`, 14 days kept). The SQL Server one moved to `docker/db-init/mssql/`. `docker-compose.yml` runs `postgres:18.6-trixie` with `db-init`, `db-backup` and the app as `lgs_app`; `.env.example` has `POSTGRES_PASSWORD`, `DB_MIGRATOR_PASSWORD`, `TZ` and the backup settings. `init.sh` passed against local Postgres 18 (roles, ICU database, schema, a migration with a BOM, `$$` and `%`, an idempotent rerun, DDL refused to the app role).

## Phase 4

Same branch and same data (a fresh copy), SQL Server on :8765 vs Postgres on :8766:
- Endpoints: 248 of 292 byte-identical. The other 44 differ only in row order, all from ICU and `SQL_Latin1_General_CP1_CI_AS` sorting punctuation differently (`K'rrik` sorts before `Keiga` on Postgres). Accepted, as Central did. One real difference was found and fixed: `SUM` of counts is `numeric` on Postgres, so deck matchup totals came back as `Decimal` (`repo/reports.deck_matchups` now returns ints).
- `db_smoke.py`: 123/123 on both, with byte-identical observed state.
- `tests/parity/sync_payloads.py` captures every player, deck, game and event payload the Central sync would send, without contacting Central: byte-identical across engines (17 players, 177 decks, 565 games, 1 event; timestamps to the millisecond).

## Found while running it in Docker

- `db-init` grants `lgs_app` `TRUNCATE` on `ScryfallPrintCache`, and on no other table. `sql_handler.replace_scryfall_print_cache` empties the table with `TRUNCATE`, and a failed refresh isn't recorded, so without the grant a store would download the 650 MB bulk file from Scryfall every 15 minutes. The grant keeps the swap atomic in one transaction, without the 224 MB of dead rows a day a `DELETE` would leave. Nothing else in `app/` needs more than DML and MAINTAIN.
- `db-init` loads `postgres/seed.sql` (Roles, Colors, ColorIdentities, DamageTypes, EliminationMethods) with `schema.sql` in one transaction, only into an empty database. `sql_definition_changes.pg_seed_snapshot()` regenerates it.
- `backup.sh` is PID 1 in its container, and bash as PID 1 ignores SIGTERM unless it traps it. It traps it and sleeps in the background, so `docker compose stop` takes about 0.3 s.
- supercronic warns `process reaping disabled, not pid 1`, because `main.py` is PID 1. Supercronic reaps its own jobs, so only orphaned grandchildren would linger.
- Memory at rest: Postgres 212 MiB, app 90 MiB, db-backup 22 MiB.

## After the move

- `[SQL-Info] backend` can be left out; it defaults to `postgres`. `mssql` stops the app and the tools with an error that says so. A leftover `driver` line is ignored.
- Migrations stay in `Migrations/postgres/`, the path `db-init` and `migrate.py` read. The conventions are in the README there.
- The sync's decklist checks (`central_decklists.apply_checks`) still used `UPDATE … FROM` and `JSON_MODIFY` after the move, which no parity check reached. The JSON is now edited in Python.

## Schema notes for Phase 3

- `int IDENTITY` → `integer GENERATED BY DEFAULT AS IDENTITY`, then `setval()` each sequence after the copy.
- Primary keys on the 15 identity columns and the 3 natural keys above; `UNIQUE (ScryfallOracleID)` on `ScryfallCards`.
- `citext` for `APIUsers.Username`, `APIUsers.Email`, `Players.PlayerName`, `Decks.Name`, `ScryfallPrintCache.CardName` and `GameFormats.GameFormatCode`, with `CHECK (length(…) <= n)` to keep the SQL Server widths.
- `DEFAULT (getdate())` → `DEFAULT CURRENT_TIMESTAMP` (`DeletedGames.DeletedAt`, `DeviceAuthSessions.CreatedAt`, `MergedDecks.MergedAt`).
- `SchemaMigrations` becomes the Postgres tracking table, not copied from SQL Server.
- Lowercase database names (`mtgapi`, `mtgapi_test`), because libpq doesn't fold the case of `dbname`.
- The Docker stack's `timezone` comes from the store's `TZ` (see "Server and clock").
