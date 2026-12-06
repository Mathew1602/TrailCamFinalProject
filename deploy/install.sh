#!/usr/bin/env bash
# Install HTTPS (mkcert) and the trailcam systemd service on the Pi.
# Run from the repo:  sudo deploy/install.sh
# Safe to run again (e.g. after the Pi's IP changes: it re-issues the certificate).
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo $0"; exit 1; fi
REPO="$(cd "$(dirname "$0")/.." && pwd)"
APP_USER="${SUDO_USER:-student}"
APP_HOME="$(getent passwd "$APP_USER" | cut -d: -f6)"
export CAROOT="$APP_HOME/.local/share/mkcert"
HOST="$(hostname).local"

echo "== packages"
command -v mkcert >/dev/null || { apt-get update -qq; apt-get install -y -qq mkcert libnss3-tools; }

echo "== local certificate authority ($CAROOT)"
mkdir -p "$CAROOT"
mkcert -install                                  # system trust store + the CA files in CAROOT
chown -R "$APP_USER:$APP_USER" "$APP_HOME/.local/share/mkcert"

echo "== server certificate"
IPS="$(hostname -I | tr ' ' '\n' | grep -E '^[0-9]+\.' | tr '\n' ' ')"
mkdir -p "$REPO/certs"
# shellcheck disable=SC2086
mkcert -cert-file "$REPO/certs/trailcam.pem" -key-file "$REPO/certs/trailcam-key.pem" \
    "$HOST" localhost 127.0.0.1 $IPS
cp "$CAROOT/rootCA.pem" "$REPO/certs/rootCA.pem"   # public cert only (never the CA key)
chown -R "$APP_USER:$APP_USER" "$REPO/certs"
chmod 600 "$REPO/certs/trailcam-key.pem"

echo "== systemd service"
sed "s|@REPO@|$REPO|g" "$REPO/deploy/trailcam.service" > /etc/systemd/system/trailcam.service
systemctl daemon-reload
systemctl enable trailcam.service
systemctl restart trailcam.service
sleep 3
systemctl --no-pager --lines=5 status trailcam.service || true

echo
echo "Done. Open https://$HOST:8443"
echo "Phones: download the CA from https://$HOST:8443/rootCA.crt (see docs/iphone-setup.md)"
