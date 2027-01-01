# UntappedMTG LGS

Commander game stats tracker for a single local game store (LGS) — players, decks,
games, and the stats derived from them. Optionally syncs up to an
[UntappedMTG Central](https://untappedmtg.app) hub so players can
compare stats across stores; Central shows only a searchable
display name. It also stores players' real names, but never shows them publicly.

## Stack

- Python (FastAPI) backend, Jinja2-rendered web UI ("Elderspell" design system — shared
  with [UntappedMTG Central](https://untappedmtg.app), each repo
  keeps its own copy)
- PostgreSQL for storage
- Docker for deployment: the app, and Postgres with its setup and nightly backups

## Run your own site

- **[On a computer in your store or at home](docs/store_setup.md)**: Windows, Mac or Linux. Phones and
  tablets open it over your Wi-Fi, with no domain name. The simplest way to start.
- **[On a rented server](docs/vps_deployment.md)**: for a site players can open from anywhere, with a
  domain name and HTTPS.

Email is optional: [set it up](docs/email_setup.md) with Gmail, another mailbox or Mailtrap.

## Related projects

- [UntappedMTG Central](https://untappedmtg.app) — the cross-store hub this instance can sync into
- UntappedMTG Upkeep — companion mobile app

## Local dev

Needs Python 3.11 or later and PostgreSQL 18 (on a Mac, `brew install postgresql@18`).

1. `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
2. Create a database with the schema and the reference rows every store needs, on the store's
   time zone (stored times are the store's local time):
   ```bash
   createdb --template=template0 --locale-provider=icu --icu-locale=en-US mtgapi_test
   psql -d mtgapi_test -c "ALTER DATABASE mtgapi_test SET timezone = 'America/Chicago'"
   psql -d mtgapi_test -v ON_ERROR_STOP=1 -1 \
     -f app/Database_Definitions/postgres/schema.sql -f app/Database_Definitions/postgres/seed.sql
   ```
3. Fill in `app/App_Files/Config/config.ini`: the database under `[SQL-Info]`, and the server's
   port and secrets under `[Server-Info]`. Generate the secret key with
   `python3 app/Dev_Tools/generate_secrets.py`; the server won't start with a missing,
   placeholder or short one.
   ```ini
   [SQL-Info]
   server = "localhost"
   port = 5432
   database = "mtgapi_test"
   username = "<your Postgres role>"
   password = "<its password>"

   [Server-Info]
   port = 8080
   secret_key = "<from generate_secrets.py>"
   ```
4. Apply any schema changes newer than the schema file:
   `.venv/bin/python app/Dev_Tools/migrate.py up --target test`
5. `.venv/bin/python app/main.py`. The first run prints a setup code: open the site and enter it to
   make the first account, which is an Admin

Unit tests (no database needed): `cd app && ../.venv/bin/python -m unittest discover -s tests`.

## License

Copyright (C) 2024-2026 superdupa11

UntappedMTG LGS is free software under the [GNU Affero General Public License v3.0](LICENSE)
(AGPL-3.0-only). You can use, change and share it. If you share a changed version, or let people
use one over a network, you must offer them its source under the same license. It comes with no
warranty.

Bundled third-party files keep their own licenses, listed in
[app/Web/static/licenses/](app/Web/static/licenses/README.md).
