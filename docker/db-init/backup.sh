#!/bin/bash
# The db-backup service (docker-compose.yml). A loop that, every POLL_SECONDS:
#   - once a day at BACKUP_TIME (local time, TZ), writes a `pg_dump -Fc` of each database in
#     DATABASES to /backups, then deletes dumps older than RETENTION_DAYS days. Old dumps go only
#     after a night when every dump succeeded, so a run of failures never eats the last good ones.
#   - makes the backup Admin → Backups asks for by leaving /inbox/backup-now there
#     (API/handlers/backups.py), and reports on it in /inbox/status.json, which that page shows.
#
#   backup.sh          run the loop
#   backup.sh --now    dump every database once and exit (before a risky change, restore drills)
#
# Connects with PGHOST/PGUSER/PGPASSWORD. A dump is written to a .partial file and renamed once
# complete, so a finished-looking file is always a whole one. Files are owner-only (umask 077),
# because they hold player emails and password hashes.
set -euo pipefail

DATABASES="${DATABASES:-mtgapi}"
BACKUP_TIME="${BACKUP_TIME:-03:30}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
POLL_SECONDS="${POLL_SECONDS:-5}"
DIR=/backups
INBOX=/inbox
umask 077

log() {
    echo "$(date '+%F %T') $*"
}

# Runs as the app's user, uid 99 and gid 100 (the app's Dockerfile), so the dumps stay owner-only
# and the app, which serves them, is their owner. Starts as root to hand over the folders and the
# dumps root wrote before this. Where that can't be done, as on some network shares, it stays root:
# the nightly backup matters more than downloading it from the site.
APP_UID=99
APP_GID=100
as_app() {
    setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups "$@"
}
if [ "$(id -u)" = 0 ]; then
    mkdir -p "$DIR" "$INBOX"
    chown "$APP_UID:$APP_GID" "$DIR" "$INBOX" || true
    find "$DIR" -maxdepth 1 -name '*.dump' ! -user "$APP_UID" -exec chown "$APP_UID:$APP_GID" {} + || true
    find "$INBOX" -maxdepth 1 -type f ! -user "$APP_UID" -exec chown "$APP_UID:$APP_GID" {} + || true
    if as_app test -w "$DIR" && as_app test -w "$INBOX"; then
        # root's home, which that user can't read. libpq looks there for client certificates.
        export HOME=/tmp
        exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups "$0" "$@"
    fi
    log "Running as root: the app's user (uid $APP_UID) can't write to $DIR. Backups still work, but Admin → Backups may not be able to read them." >&2
fi

# ---- status.json -------------------------------------------------------------------------------

STARTED=""

# status STATE MESSAGE: what Admin → Backups shows, replaced in one step. MESSAGE is always one of
# the plain sentences below, so it needs no JSON escaping.
status() {
    local now
    now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    [ "$1" != running ] || STARTED=$now
    printf '{"state": "%s", "message": "%s", "startedAt": "%s", "updatedAt": "%s"}\n' \
        "$1" "$2" "${STARTED:-$now}" "$now" > "$INBOX/.status.tmp"
    [ "$(id -u)" != 0 ] || chown "$APP_UID:$APP_GID" "$INBOX/.status.tmp" || true
    mv "$INBOX/.status.tmp" "$INBOX/status.json"
    log "backup $1: $2"
}

# ---- dumps -------------------------------------------------------------------------------------

# backup_all [KIND]: KIND (manual) goes in the file names, which API/handlers/backups.py reads it
# back from.
backup_all() {
    local stamp db out failed=0
    stamp=$(date +%F_%H%M%S)
    for db in $DATABASES; do
        out="$DIR/${db}_$stamp${1:+_$1}.dump"
        if pg_dump -Fc -d "$db" -f "$out.partial"; then
            mv "$out.partial" "$out"
            log "$db -> $out ($(du -h "$out" | cut -f1))"
        else
            rm -f "$out.partial"
            log "$db: pg_dump failed" >&2
            failed=1
        fi
    done
    return $failed
}

prune() {
    # An hour short of RETENTION_DAYS, so the dump from exactly that many days ago goes tonight
    # instead of surviving another day on a few seconds' difference in dump time.
    find "$DIR" -maxdepth 1 -name '*.dump' -mmin +$((RETENTION_DAYS * 1440 - 60)) -print -delete \
        | sed 's/^/  deleted /'
    # Left by a dump that was killed part-way.
    find "$DIR" -maxdepth 1 -name '*.dump.partial' -mmin +1440 -delete
}

# ---- main --------------------------------------------------------------------------------------

if [ "${1:-}" = "--now" ]; then
    backup_all manual
    exit
fi

# This script is the container's PID 1, and PID 1 ignores SIGTERM unless it traps it, so without
# this `docker compose stop` waits 10 seconds and then kills it. It only sets a flag, which the loop
# reads between jobs. A dump in progress finishes first; one that's killed anyway leaves only a
# .partial file.
stopping=""
trap 'stopping=1' TERM INT

# A restart part-way through a backup leaves its status at running forever otherwise.
if grep -q '"state": "running"' "$INBOX/status.json" 2>/dev/null; then
    status failed "The backup service restarted before this finished. Try again."
fi

# Started after today's BACKUP_TIME, so the first nightly dump is tomorrow's.
last_nightly=""
[[ "$(date +%H:%M)" < "$BACKUP_TIME" ]] || last_nightly=$(date +%F)
log "Dumping [$DATABASES] daily at $BACKUP_TIME $(date +%Z) into $DIR, keeping $RETENTION_DAYS days."

while [ -z "$stopping" ]; do
    if [ -e "$INBOX/backup-now" ]; then
        rm -f "$INBOX/backup-now"
        status running "Backing up the database"
        if backup_all manual; then
            status succeeded "The backup is ready to download."
        else
            status failed "The backup failed. Its log has the error: docker compose logs db-backup"
        fi
    fi

    if [ "$(date +%F)" != "$last_nightly" ] && [[ ! "$(date +%H:%M)" < "$BACKUP_TIME" ]]; then
        last_nightly=$(date +%F)
        if backup_all; then
            prune
        else
            log "Keeping old dumps until a night when every dump succeeds." >&2
        fi
    fi
    [ -z "$stopping" ] || break
    # In the background, because bash runs a trap only once a foreground command ends, and `wait`
    # returns as soon as the signal comes (non-zero, which `set -e` would exit on).
    sleep "$POLL_SECONDS" &
    wait $! || true
done
log "Stopping."
