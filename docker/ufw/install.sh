#!/bin/bash
# Host firewall for the VPS, complementing fail2ban (../fail2ban/). Run as root ON THE VPS HOST.
#
# Why this needs more than `ufw allow 80/443`: Docker inserts its own iptables rules for every
# published container port, and those rules are evaluated BEFORE ufw's normal INPUT chain — so a
# bare ufw install can report "only 22/80/443 open" while Docker quietly punches through it for
# anything a future `ports:` entry in docker-compose.yml publishes. This script patches
# /etc/ufw/after.rules to route Docker's forwarded traffic through ufw's own rules first (the
# well-documented chaifeng/ufw-docker technique), so `ufw allow`/`ufw deny` actually govern
# Docker-published ports too, not just the host's own directly-bound services.
#
# Unverified against a live host in the environment this was written in (no VPS/Docker access) —
# this is a standard, widely-documented technique, but confirm from an external machine after
# running it that only 22/80/443 are actually reachable (e.g. `nmap -Pn <vps-ip>`).
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run as root (sudo $0)" >&2
    exit 1
fi

# Edit if you use a non-default SSH port — this MUST be right before this script runs, or you
# will lock yourself out.
SSH_PORT="${SSH_PORT:-22}"

apt-get update
apt-get install -y ufw

echo "Allowing SSH on port $SSH_PORT before touching default policy..."
ufw allow "$SSH_PORT"/tcp comment 'SSH'

ufw default deny incoming
ufw default allow outgoing

echo "Allowing HTTP/HTTPS (nginx proxy manager)..."
ufw allow 80/tcp comment 'HTTP (npm)'
ufw allow 443/tcp comment 'HTTPS (npm)'

# Deliberately NOT opened: 1433 (SQL Server), 81 (npm admin UI). Both are already loopback-only
# or unpublished in docker-compose.yml — this is defense-in-depth, not the only thing stopping
# them from being public.

AFTER_RULES=/etc/ufw/after.rules
MARKER="# BEGIN UFW-DOCKER (mtg-stats-tracker)"
if grep -qF "$MARKER" "$AFTER_RULES" 2>/dev/null; then
    echo "DOCKER-USER chain patch already present in $AFTER_RULES — skipping."
else
    echo "Patching $AFTER_RULES so ufw governs Docker-published ports..."
    cat >> "$AFTER_RULES" <<'EOF'

# BEGIN UFW-DOCKER (mtg-stats-tracker)
# Routes Docker's forwarded/published-port traffic through ufw's own input rules first, instead
# of Docker's iptables rules silently bypassing ufw. See install.sh for why this exists.
*filter
:DOCKER-USER - [0:0]
:ufw-user-input - [0:0]

-A DOCKER-USER -j ufw-user-input

-A DOCKER-USER -j RETURN -s 10.0.0.0/8
-A DOCKER-USER -j RETURN -s 172.16.0.0/12
-A DOCKER-USER -j RETURN -s 192.168.0.0/16

-A DOCKER-USER -p udp -m udp --sport 53 --dport 1024:65535 -j RETURN

-A DOCKER-USER -j RETURN

COMMIT
# END UFW-DOCKER (mtg-stats-tracker)
EOF
fi

echo
echo "About to enable ufw with these rules:"
ufw show added
echo
echo "SSH (port $SSH_PORT) is allowed above — if that's wrong, Ctrl-C now before it locks you out."
read -r -p "Enable ufw now? [y/N] " confirm
if [ "$confirm" = "y" ] || [ "$confirm" = "Y" ]; then
    ufw --force enable
    systemctl restart docker
    ufw status verbose
else
    echo "Not enabled. Re-run this script (or 'ufw enable' + 'systemctl restart docker' manually) when ready."
fi
