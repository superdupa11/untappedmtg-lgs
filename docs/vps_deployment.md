# VPS Deployment Guide

To run the site on a computer you already have, for people on its own Wi-Fi, use the simpler
[store and home guide](store_setup.md) instead.

Standing up UntappedMTG LGS on a public VPS, using Hostinger as the concrete example — the
steps are the same on Linode, DigitalOcean, etc., just with different control-panel menus. This
walks through provisioning, SSH access, the `docker compose` stack (the app, PostgreSQL with its
setup and nightly backups, and Nginx Proxy Manager), and the host-level hardening (fail2ban, ufw)
already built into `docker/`.

This stands up a **fresh database** via `docker/db-init`: the schema and the reference rows every
store needs (roles, colors, damage types, elimination methods), and no players, decks or games. It
is a new, standalone instance, not a migration of another instance's data. See "First-run setup"
below for what a brand-new instance needs before it's usable (an admin account and a game
format).

## 0. Prerequisites

- A domain (or subdomain) you can point an A record at — needed for TLS.
- Your local machine (not the VPS) needs `ssh` and, for the secret-generation step, the Python 3
  setup you already have for local dev (no extra packages required — `generate_secrets.py` only
  uses the standard library).
- **The app image.** `docker-compose.yml` pulls the published app image from Docker Hub
  (`APP_IMAGE`, `brianjwalz/untappedmtg-lgs` by default); it does not build from local source.
  To run your own changes, build and push your own image and set `APP_IMAGE` in `.env`.

## 1. Provision the VPS

Pick a plan with **at least 2GB RAM** and an x86-64 (amd64) CPU, since the published app image
is amd64 only. At rest the stack uses about 350MB (Postgres about 210MB, the app about 90MB, the
backup service about 20MB) before npm and the OS; the app grows while its background jobs run.

- OS: **Ubuntu 24.04 LTS** or Debian 13. The containers bring their own OS (Debian), so any
  current Linux that runs Docker works; these two are what the commands below assume.
- Hostinger's VPS creation flow (hPanel → VPS → Create) lets you **add an SSH public key at
  creation time** — do this now (step 2 first, then come back), so you never have to use the
  emailed root password at all.

## 2. Generate an SSH key pair (on your local machine, not the VPS)

If you don't already have one you want to reuse:

```bash
ssh-keygen -t ed25519 -C "your_email@example.com" -f ~/.ssh/mtgtracker_vps
```

`ed25519` over `rsa` — smaller, faster, and the modern recommended default. This creates
`~/.ssh/mtgtracker_vps` (private — never share this) and `~/.ssh/mtgtracker_vps.pub` (public —
this is what goes on the VPS).

Paste the contents of `~/.ssh/mtgtracker_vps.pub` into Hostinger's "SSH Keys" field during VPS
creation. If you already created the VPS without one, add it after the fact:

```bash
ssh-copy-id -i ~/.ssh/mtgtracker_vps.pub root@<vps-ip>
```

(this one use of `ssh-copy-id` will prompt for the emailed root password — that's the only time
it's needed.)

## 3. First connection — verify the host fingerprint

This is the step most guides skip. When you connect for the first time:

```bash
ssh -i ~/.ssh/mtgtracker_vps root@<vps-ip>
```

you'll see something like:

```
The authenticity of host '<vps-ip> (<vps-ip>)' can't be established.
ED25519 key fingerprint is SHA256:xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx.
Are you sure you want to continue connecting (yes/no/[fingerprint])?
```

That fingerprint identifies *the server*, not you — it's what stops someone from
man-in-the-middling this very first connection and silently proxying your session. Before
typing `yes`, check that fingerprint against what Hostinger shows for the VPS: hPanel → your
VPS → Overview (or the browser-based console, which prints the host keys on first boot). If
they match, accept. If Hostinger doesn't surface it anywhere convenient and you want to be
strict about it, open the browser-based console (out-of-band from SSH) and run:

```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

and compare that output to what your terminal showed.

Once accepted, that fingerprint is cached in your local `~/.ssh/known_hosts` — every future
connection checks against it silently, and SSH will refuse to connect with a loud
`REMOTE HOST IDENTIFICATION HAS CHANGED` warning if it ever doesn't match. Don't ever type
`yes` past that warning without figuring out why first.

## 4. Create a non-root sudo user

Staying logged in as the initial root session:

```bash
adduser deploy
usermod -aG sudo deploy
mkdir -p /home/deploy/.ssh
cp ~/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys
chown -R deploy:deploy /home/deploy/.ssh
chmod 700 /home/deploy/.ssh
chmod 600 /home/deploy/.ssh/authorized_keys
```

**Before closing this session**, open a *new* terminal and confirm the new user works:

```bash
ssh -i ~/.ssh/mtgtracker_vps deploy@<vps-ip>
sudo whoami   # should print "root"
```

Keep the original root session open until this succeeds — if something's wrong, you still have
a way in to fix it.

## 5. Harden SSH

Only once step 4 is confirmed working, edit `/etc/ssh/sshd_config` (as `deploy`, via `sudo`):

```bash
sudo sed -i \
  -e 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' \
  -e 's/^#\?PermitRootLogin.*/PermitRootLogin no/' \
  /etc/ssh/sshd_config
sudo systemctl restart sshd
```

Then — again, **from a new terminal, without closing your current session** — confirm you can
still log in as `deploy`:

```bash
ssh -i ~/.ssh/mtgtracker_vps deploy@<vps-ip>
```

Only close the original session once that succeeds.

Optional: moving SSH off port 22 cuts down on automated scan noise in your logs (not a real
security boundary on its own — fail2ban/ufw are what actually matter — but it's free and
harmless). If you do this, remember to set `SSH_PORT` accordingly before running
`docker/ufw/install.sh` later.

## 6. Update the OS and install Docker

```bash
sudo apt-get update && sudo apt-get upgrade -y

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker deploy
```

Log out and back in (or `newgrp docker`) for the group change to apply, then confirm:

```bash
docker --version
docker compose version
```

## 7. Get the repo onto the VPS

`db-init` and `db-backup` build from `docker/db-init` and `app/Database_Definitions` in this
repo, so you need the repo itself on the VPS, not just `docker-compose.yml`:

```bash
git clone https://github.com/superdupa11/untappedmtg-lgs.git
cd untappedmtg-lgs
```

If you're cloning a private fork, set up a deploy key for this VPS: generate a fresh key pair on the VPS
(`ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N ""`), add `~/.ssh/id_ed25519.pub` as a read-only
deploy key on the repo host, then `git clone git@...`.

## 8. Configure `.env`

```bash
cp .env.example .env
```

Generate the secrets: the app's session key and two database passwords. This is simplest on
your **local machine**, rather than installing Python on the VPS just for it:

```bash
python3 app/Dev_Tools/generate_secrets.py --env
```

Edit `.env` and fill in:
- `SERVER_INFO_SECRET_KEY`, `SQL_INFO_PASSWORD` and `POSTGRES_PASSWORD`: the three lines
  generated above. `SQL_INFO_PASSWORD` is the app's database login (`lgs_app`, which can read
  and write rows but not change the schema). `POSTGRES_PASSWORD` is the database superuser's,
  used only by `db-init` and `db-backup`. The app won't start, and `db-init` won't run, while
  any of them still holds its `CHANGE_ME` placeholder. `POSTGRES_PASSWORD` is read only when the
  database volume is first created; to change it later, run
  `docker compose exec db psql -U postgres -c "ALTER ROLE postgres PASSWORD '<new>'"` and then
  update `.env`. The other two can be changed in `.env` and applied with `docker compose up -d`.
- `TZ`: the store's time zone (default `America/Chicago`). The database and the app both run on
  it, and every stored time is the store's local time, so set it before the first start.
- `DB_MIGRATOR_PASSWORD`: leave empty unless you'll run `app/Dev_Tools` (migrations, backups)
  from another machine against this database. Set, it lets the `lgs_migrator` role, which owns
  the schema, log in.
- `BACKUP_DIR`, `BACKUP_TIME`, `BACKUP_RETENTION_DAYS`, if the defaults don't suit (dumps in
  `./backups`, nightly at 03:30 store time, kept 14 days). See "DB backups" below.
- Leave the email lines commented out. Email is optional, and simplest to set up in Admin (step 11).
- Leave `SERVER_INFO_SECURE_COOKIES=false` for now — flip it after step 10 confirms TLS works.
- Leave the `CENTRAL_SYNC_*` lines commented out. To link this LGS to an UntappedMTG Central hub
  (https://untappedmtg.app), use Admin, which saves to `config.ini` in the `app_config` volume.
  Anything set in `.env`, even to nothing, overrides `config.ini`, including the new API key Central
  sends when it rotates yours. If an older `.env` of yours already sets these, update the stack
  first, copy them into `config.ini` with the command below, then remove the lines from `.env` and
  run `docker compose up -d` again.

  ```bash
  docker compose exec app python3 -c '
  import configparser, json, API.handlers.config as cf
  c = configparser.ConfigParser(interpolation=None)
  c.read(cf.CONFIG_PATH)
  c["Central-Sync"] = {k: json.dumps(v) for k, v in cf.load_config("Central-Sync").items() if v != ""}
  cf.save_config(c)'
  ```

## 9. Bring up the stack

```bash
docker compose up -d
```

Watch the schema bootstrap (should finish and exit 0):

```bash
docker compose logs -f db-init
```

Then confirm everything's healthy:

```bash
docker compose ps
```

`db` and `app` should show healthy, `db-backup` running, and `db-init` "Exited (0)". On the
first start `db-init`'s log says `Empty database: applying postgres/schema.sql and
postgres/seed.sql`; on later starts it only applies new migrations and says
`Applied 0 migration(s).` when there are none. `app` turns healthy once its `/health` page can
reach the database.

## 10. Set up Nginx Proxy Manager

First, point your domain's DNS A record at the VPS's IP — needed before requesting a cert.

Tunnel to npm's admin UI (it's loopback-only on purpose — see `docker-compose.yml`):

```bash
ssh -i ~/.ssh/mtgtracker_vps -L 8181:127.0.0.1:81 deploy@<vps-ip>
```

Open `http://localhost:8181`. Log in with npm's default credentials
(`admin@example.com` / `changeme`) and **change them immediately** — that's a real, if
short-lived, exposure window for anyone else who can reach the tunnel.

Then:
1. Add a Proxy Host: domain = your domain, forward to `app` (the internal Docker service name,
   not an IP) on port `80`. Turn on **Websockets Support**: games shared across several phones
   connect through it.
2. Request a Let's Encrypt certificate for the domain.
3. Force SSL + HTTP/2.
4. Enable HSTS in the SSL tab.

Confirm `https://yourdomain.com` loads.

## 11. First-run setup

A new site has no accounts, game formats or seat layouts.

1. Find the setup code in the app's log. It changes each time the app restarts, so take the last one:
   ```bash
   docker compose logs app | grep -A 8 "no accounts yet"
   ```
2. Open the site. Until it has an account, it goes to **Set up your site**: enter the setup code and
   pick a username and password. That first account is an Admin.
3. Sign in, then make a seat layout and a game format, which recording a game needs:
   [Add a game format](store_setup.md#6-add-a-game-format).
4. Optional: set up email in Admin → Server Settings → **Email**, with Gmail, another mailbox or
   Mailtrap. `docs/email_setup.md` has the steps for each. People who register then type in a code
   sent to their address. If the test email can't reach the mail server, ask your hosting company:
   Linode, DigitalOcean and some others block outgoing email ports on new accounts.
   Without email, people who register wait in Admin → Users until someone approves them. Each of
   them can confirm their address later, on Edit Player, once the site can send email.

If you lose the only Admin account, make another account an Admin in the database (it should print
`UPDATE 1`; usernames match regardless of case):

```bash
docker compose exec db psql -U postgres -d mtgapi \
  -c "UPDATE APIUsers SET RoleID = 1 WHERE Username = '<your-username>';"
```

## 12. Turn on secure cookies

Now that TLS is confirmed working:

```bash
sed -i 's/SERVER_INFO_SECURE_COOKIES=false/SERVER_INFO_SECURE_COOKIES=true/' .env
docker compose up -d app
```

Log in again and confirm the session cookie is marked `Secure` in your browser's devtools
(Application → Cookies).

Then save `https://yourdomain.com` as the **Site Address** in Admin → Server Settings. The QR codes
you print for events point there.

## 13. Install fail2ban

```bash
sudo docker/fail2ban/install.sh
```

Edit the `npm-sensitive-paths` jail's `logpath` in `/etc/fail2ban/jail.local` if you cloned the
repo somewhere other than `/opt/untappedmtg-lgs` (see the file's own comments). That jail's
regex is a best-effort match against npm's log format — check it against a real log line
(`tail npm/data/logs/*_access.log`) once you have some traffic, and adjust if needed.

## 14. Install ufw (last — this is the one that can lock you out)

```bash
sudo docker/ufw/install.sh
```

It'll print the rules it's about to apply and ask for confirmation before enabling. Double
check `SSH_PORT` at the top of `docker/ufw/install.sh` matches whatever you set in step 5
*before* confirming.

## 15. Verify from the outside

From your local machine (not the VPS):

```bash
nmap -Pn <vps-ip>
```

Should show only 22 (or your custom SSH port), 80, and 443 open — 5432 (Postgres) and 81 (npm
admin) should not appear at all.

```bash
curl -I https://yourdomain.com
```

Should return `200`/`307` with the security headers from `api.py`'s middleware
(`x-content-type-options`, `x-frame-options`, `content-security-policy`).

## Ongoing operations

- **Updating**: the site doesn't update itself. Every month or so, when nobody is playing, run all
  four of these, in order, from the repo folder:
  ```bash
  docker compose exec db-backup ./backup.sh --now
  git pull
  docker compose pull app
  docker compose up -d --build
  ```
  They make a backup, then update the app and its database together. The app may not work if you
  update only one of them. So if `.env` pins a version (`APP_IMAGE_TAG`), change it before the third
  command, and if you run your own image (`APP_IMAGE`), build and push it from the same commit before
  then. Afterwards, `docker image prune -f` deletes the old images.

  **If you set this site up before January 2027**, it also has a Watchtower container, which updated
  only the app, and which doesn't work with Docker 29 or newer. After your next update, remove it:
  `docker rm -f mtgtracker-watchtower`. You can delete `WATCHTOWER_POLL_INTERVAL` from `.env` too.
- **Logs**: `docker compose logs -f app`, or, for the app's own dated log file:
  `docker exec -it mtgtracker-app sh -c 'tail -f App_Files/Logs/$(date +%F).txt'` (single quotes
  so `date` evaluates inside the container, matching whatever clock named the file).
- **Scheduled jobs**: the `app` container runs the repo's root `crontab.txt` with supercronic:
  `scryfall_bulk`, `central_sync`, `archidekt_sync`, `index_maintenance` and `scryfall_images`,
  each every 15 minutes, and `event_series` (weekly events' dates) hourly, with the same settings (`.env`, `TZ`) as the server. Confirm they're
  firing after a deploy: `docker exec mtgtracker-app sh -c 'ls -l App_Files/Logs/*.log'` should
  show each job's log written within the last 15 minutes (an hour for `event_series.log`).
- **Schema migrations**: `db-init` runs on every `docker compose up` and applies any
  `app/Database_Definitions/Migrations/postgres/*.sql` not yet recorded in `schema_migrations`.
  It's built from the checkout, so a new migration runs only after `git pull` and a rebuild, as in
  "Updating" above. See that folder's `README.md`.
- **DB backups**: the `db-backup` service writes a `pg_dump -Fc` of the database to
  `BACKUP_DIR` (`./backups` next to `docker-compose.yml` by default) every night at
  `BACKUP_TIME`, and deletes dumps older than `BACKUP_RETENTION_DAYS`, but only after a night
  when the dump succeeded. Only the app's user (uid 99) and root can read the files, since they hold
  player emails and password hashes. A store's dump is small (about 10MB, most of it the Scryfall card cache). Take
  one now, before a risky change:
  ```bash
  docker compose exec db-backup ./backup.sh --now
  ```
  These dumps live on the same server as the database, so keep copies somewhere else too. **Admin →
  Backups** (the Admin role only) makes a backup and downloads it as a `.zip`, with the settings, the
  keys that connect the site to Central and saved images, which the dumps don't have. It asks for your
  password again. `.env` isn't in it.

  **Restore drill**, worth doing once so you know your dumps work. It restores the newest dump
  into a scratch database next to the real one and counts its games:
  ```bash
  latest=$(ls -t backups/mtgapi_*.dump | head -1)
  docker compose exec db-backup createdb restore_drill
  docker compose exec db-backup pg_restore --no-owner --exit-on-error -d restore_drill "/backups/$(basename "$latest")"
  docker compose exec db-backup psql -d restore_drill -c 'SELECT COUNT(*) FROM Games'
  docker compose exec db-backup dropdb restore_drill
  ```

  **Restoring for real** replaces the whole database with the dump. Stop the app first so nothing
  writes in between, then start everything again, which reruns `db-init` (it reapplies the app
  login's permissions and any newer migrations):
  ```bash
  docker compose stop app
  docker compose exec db-backup pg_restore --clean --if-exists --no-owner --role=lgs_migrator \
    --single-transaction --exit-on-error -d mtgapi /backups/<dump file>
  docker compose up -d
  ```
  `--single-transaction` means a restore that fails partway leaves the database as it was. To put back
  the settings, keys and images from a download as well, as on a new server, see step 3 of
  [Restoring a backup](store_setup.md#restoring-a-backup).
- **Renewing TLS**: automatic — npm handles Let's Encrypt renewal itself.
- **Upgrading Postgres**: `docker-compose.yml` pins the image (`postgres:18.6-trixie`, the same
  tag as `docker/db-init/Dockerfile`). A minor version (18.6 to 18.7) is a tag change in both
  files and `docker compose up -d --build`. A major version (18 to 19) can't read the old data
  directory: take a dump, start the new version on a fresh volume, and restore into it as above.
- **Reference-data drift** (for maintainers): if `Roles`/`Colors`/`ColorIdentities`/
  `DamageTypes`/`EliminationMethods` change, refresh `Database_Definitions/postgres/seed.sql` from
  a database holding the new rows, from the repo root:
  `.venv/bin/python -c "import sys; sys.path.insert(0, 'app/Dev_Tools'); import sql_definition_changes as sdc; sdc.pg_seed_snapshot('app/Database_Definitions', '<database>')"`.
  Review and commit it. A store that's already running gets new reference rows through a
  migration, since `seed.sql` is only loaded into a new database.
