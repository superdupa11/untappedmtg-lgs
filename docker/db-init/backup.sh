#!/bin/bash
# The db-backup service: every day at BACKUP_TIME (local
# time, TZ) it writes a `pg_dump -Fc` of each database in DATABASES to /backups, then deletes dumps
# older than RETENTION_DAYS days. Old dumps go only after a night when every dump succeeded, so a
# run of failures never eats the last good ones.
#
#   backup.sh          run the daily loop
#   backup.sh --now    dump every database once and exit (before a risky change, restore drills)
#
# Connects with PGHOST/PGUSER/PGPASSWORD. A dump is written to a .partial file and renamed once
# complete, so a finished-looking file is always a whole one. Files are owner-only (umask 077),
# because they hold player emails and password hashes.
set -euo pipefail

DATABASES="${DATABASES:-mtgapi}"
BACKUP_TIME="${BACKUP_TIME:-03:30}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
DIR=/backups
umask 077

log() {
    echo "$(date '+%F %T') $*"
}

backup_all() {
    local stamp db out failed=0
    stamp=$(date +%F_%H%M)
    for db in $DATABASES; do
        out="$DIR/${db}_$stamp.dump"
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
}

if [ "${1:-}" = "--now" ]; then
    backup_all
    exit
fi

# This script is the container's PID 1, and PID 1 ignores SIGTERM unless it traps it, so without
# this `docker compose stop` waits 10 seconds and then kills it. The sleep runs in the background
# with `wait`, because bash runs a trap only after a foreground command ends. A dump in progress
# finishes first; one that's killed anyway leaves only a .partial file.
trap 'log "Stopping."; exit 0' TERM INT

log "Dumping [$DATABASES] daily at $BACKUP_TIME $(date +%Z) into $DIR, keeping $RETENTION_DAYS days."
while :; do
    next=$(date -d "today $BACKUP_TIME" +%s)
    [ "$next" -gt "$(date +%s)" ] || next=$(date -d "tomorrow $BACKUP_TIME" +%s)
    sleep $((next - $(date +%s))) &
    wait $!
    if backup_all; then
        prune
    else
        log "Keeping old dumps until a night when every dump succeeds." >&2
    fi
done
