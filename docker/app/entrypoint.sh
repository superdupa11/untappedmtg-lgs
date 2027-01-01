#!/bin/sh
# The app image's entrypoint (Dockerfile, Tududi 477). Starts as root only to hand App_Files to the
# app user, then runs crontab.txt's jobs (supercronic) and the server as that user.
set -eu

# uid 99, gid 100 (users), made in the Dockerfile. Unraid's appdata uses the same ids (nobody:users).
APP_USER=app
APP_GROUP=users

if [ "$(id -u)" = 0 ]; then
    # Images before this one ran as root, so existing volumes hold root's files. Only files that
    # aren't the app user's yet, so a start with nothing to change stays quick; the first start on
    # an old volume can take a while (the Scryfall image cache is a lot of files). A failure here is
    # reported rather than fatal: the server may still run, and its own errors then say what it
    # couldn't write.
    # Not Backups, which is mounted read-only and is db-backup's to hand over.
    find /app/App_Files -path /app/App_Files/Backups -prune -o ! -user "$APP_USER" -exec chown "$APP_USER:$APP_GROUP" {} + \
        || echo "entrypoint: couldn't hand every file in /app/App_Files to $APP_USER" >&2
    # root's home, which the app user can't read.
    export HOME=/tmp
    exec setpriv --reuid="$APP_USER" --regid="$APP_GROUP" --init-groups "$0" "$@"
fi

# Unlike cron, supercronic runs each job with its own environment, so the jobs get the container's
# settings (SQL_INFO_* and the rest of .env, TZ) just as the server does.
supercronic -quiet /crontab.txt &
# exec, so the server is PID 1 and docker stop's SIGTERM reaches it (Central's Tududi 172).
exec python3 main.py
