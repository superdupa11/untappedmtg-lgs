# Debian (trixie), pinned to the Python minor version. Use the same one for the local .venv (README).
# Hardened like Central's image (Tududi 477): no compiler, pinned packages, runs as a non-root user.
FROM python:3.14-slim-trixie

# avoid stuck build due to user prompt
ARG DEBIAN_FRONTEND=noninteractive

# make sure all messages always reach console
ENV PYTHONUNBUFFERED=1

# Keeps Python from generating .pyc files in the container
ENV PYTHONDONTWRITEBYTECODE=1

# The store's time zone, for the app's own clock: log file dates, the daily jobs' times and
# tablet games' finish times (Tududi 433). Override it with TZ in the container's environment.
# tzdata (below) makes TZ work, and supercronic passes TZ on to crontab.txt's jobs, so nothing
# needs /etc/localtime.
ENV TZ=America/Chicago

# tzdata for TZ; curl downloads supercronic and runs the HEALTHCHECK.
# No compiler and no libpq: every package in requirements.txt installs from a prebuilt wheel, and
# psycopg's carries its own libpq.
RUN apt-get update && \
    apt-get install --no-install-recommends -y tzdata curl ca-certificates locales && \
    echo "en_US.UTF-8 UTF-8" > /etc/locale.gen && locale-gen && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# supercronic runs crontab.txt's jobs. Unlike cron, it doesn't need root, and it passes its own
# environment on to the jobs. Pinned, and checked against the release's published sha256.
ARG SUPERCRONIC_VERSION=v0.2.50
ARG SUPERCRONIC_SHA256=d2d7c97fbfefc763d5bbcbbb3f8d61f9dd3410ce5d05a737c414994b80b8cdd0
RUN curl -fsSLo /usr/local/bin/supercronic \
        "https://github.com/aptible/supercronic/releases/download/${SUPERCRONIC_VERSION}/supercronic-linux-amd64" && \
    echo "${SUPERCRONIC_SHA256}  /usr/local/bin/supercronic" | sha256sum -c - && \
    chmod +x /usr/local/bin/supercronic

# The app runs as this user: uid 99 and gid 100 (users), Unraid's nobody:users.
# docker/app/entrypoint.sh starts as root only to hand App_Files over to it.
RUN useradd --uid 99 --gid users --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app

# install requirements
COPY requirements.txt /requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r /requirements.txt

# Only what runs: the app, its crontab and the entrypoint. The rest of the repo (compose files, docs,
# the rest of docker/, this Dockerfile) stays out of the image. The code stays root's, so the app
# user can read it but not change it; only App_Files is its.
COPY crontab.txt /crontab.txt
COPY docker/app/entrypoint.sh /entrypoint.sh
COPY app /app
COPY LICENSE /LICENSE
WORKDIR /app

RUN chmod +x /entrypoint.sh /app/main.py

EXPOSE 80

# /health answers 200 only when the database does (api.py).
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS -o /dev/null http://localhost:80/health || exit 1

ENTRYPOINT ["/entrypoint.sh"]
