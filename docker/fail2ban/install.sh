#!/bin/bash
# Installs fail2ban and this repo's jail/filter config. Run as root ON THE VPS HOST (not in a
# container) — fail2ban needs the host's iptables/nftables to actually ban anything.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run as root (sudo $0)" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

apt-get update
apt-get install -y fail2ban

cp "$SCRIPT_DIR/jail.local" /etc/fail2ban/jail.local
mkdir -p /etc/fail2ban/filter.d
cp "$SCRIPT_DIR/filter.d/npm-sensitive-paths.conf" /etc/fail2ban/filter.d/npm-sensitive-paths.conf

echo
echo "Installed. Before (re)starting fail2ban:"
echo "  1. Edit /etc/fail2ban/jail.local's npm-sensitive-paths logpath to match where you"
echo "     actually cloned this repo (must match docker-compose.yml's npm bind mount)."
echo "  2. Confirm at least one *_access.log exists there — it only appears after npm has"
echo "     proxied real traffic at least once, and check a real log line against"
echo "     filter.d/npm-sensitive-paths.conf's regex (unverified against a live NPM instance)."
echo

systemctl enable fail2ban
systemctl restart fail2ban
fail2ban-client status
