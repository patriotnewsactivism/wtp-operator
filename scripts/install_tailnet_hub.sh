#!/usr/bin/env bash
# Install the persistent WTP Remote Desk hub on a tailnet Linux host (contabo).
# Run from a reviewed checkout as a user who can sudo. Does not print secrets.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX="${WTP_HUB_PREFIX:-/opt/wtp-operator}"
DATA_DIR="${WTP_REMOTE_DATA_DIR:-/var/lib/wtp-remote}"
CUA_DIR="${CUA_DATA:-$DATA_DIR/cua}"
ENV_FILE="${WTP_HUB_ENV:-/etc/wtp-remote-hub.env}"
SERVICE_USER="${WTP_HUB_USER:-${SUDO_USER:-$USER}}"
UNIT_PATH="/etc/systemd/system/wtp-remote-hub.service"
SERVE_PORT="${WTP_TAILSCALE_SERVE_PORT:-443}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "re-run with sudo so the service, env file, and data directory can be installed" >&2
  exit 1
fi

if ! command -v tailscale >/dev/null 2>&1; then
  echo "tailscale is required on this host" >&2
  exit 1
fi

if ! command -v ssh >/dev/null 2>&1; then
  echo "openssh-client is required for the SSH fleet" >&2
  exit 1
fi

install -d -m 755 "$PREFIX"
install -d -m 750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$DATA_DIR"
install -d -m 750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$CUA_DIR"

if [[ ! -x "$PREFIX/.venv/bin/python" ]]; then
  python3 -m venv "$PREFIX/.venv"
fi
"$PREFIX/.venv/bin/pip" install --upgrade pip
"$PREFIX/.venv/bin/pip" install -e "$ROOT"

if [[ ! -f "$CUA_DIR/computers.json" ]]; then
  install -m 640 -o "$SERVICE_USER" -g "$SERVICE_USER" \
    "$ROOT/deploy/computers.tailnet.example.json" "$CUA_DIR/computers.json"
  echo "wrote example registry to $CUA_DIR/computers.json — replace it with the live fleet file"
fi

if [[ ! -f "$ENV_FILE" ]]; then
  install -m 640 "$ROOT/deploy/wtp-remote-hub.env.example" "$ENV_FILE"
  sed -i "s|^WTP_REMOTE_DATA_DIR=.*|WTP_REMOTE_DATA_DIR=${DATA_DIR}|" "$ENV_FILE"
  sed -i "s|^CUA_DATA=.*|CUA_DATA=${CUA_DIR}|" "$ENV_FILE"
  sed -i "s|^CUA_COMPUTERS_FILE=.*|CUA_COMPUTERS_FILE=${CUA_DIR}/computers.json|" "$ENV_FILE"
  sed -i "s|^WTP_SSH_KEY=.*|WTP_SSH_KEY=${CUA_DIR}/id_ed25519|" "$ENV_FILE"
  echo "wrote $ENV_FILE — set WTP_REMOTE_PUBLIC_ORIGIN and WTP_REMOTE_SETUP_LOGIN before claiming the desk"
fi

owner_login="$(
  sed -n 's/^WTP_REMOTE_SETUP_LOGIN=//p' "$ENV_FILE" \
    | tail -n 1 \
    | sed 's/^[[:space:]]*//;s/[[:space:]]*$//;s/^"//;s/"$//'
)"
if [[ -z "${owner_login}" ]]; then
  echo "set WTP_REMOTE_SETUP_LOGIN in $ENV_FILE before starting the hub or enabling Tailscale Serve" >&2
  exit 1
fi

install -m 644 "$ROOT/deploy/wtp-remote-hub.service" "$UNIT_PATH"
sed -i "s/^User=.*/User=${SERVICE_USER}/" "$UNIT_PATH"
sed -i "s/^Group=.*/Group=${SERVICE_USER}/" "$UNIT_PATH"
sed -i "s|^WorkingDirectory=.*|WorkingDirectory=${PREFIX}|" "$UNIT_PATH"
sed -i "s|^ExecStart=.*|ExecStart=${PREFIX}/.venv/bin/wtp-remote|" "$UNIT_PATH"
sed -i "s|^EnvironmentFile=.*|EnvironmentFile=${ENV_FILE}|" "$UNIT_PATH"
sed -i "s|^ReadWritePaths=.*|ReadWritePaths=${DATA_DIR}|" "$UNIT_PATH"
sed -i "s|^ReadOnlyPaths=.*|ReadOnlyPaths=${CUA_DIR}|" "$UNIT_PATH"

systemctl daemon-reload
systemctl enable --now wtp-remote-hub.service

tailscale serve --bg --https="${SERVE_PORT}" "http://127.0.0.1:3000"
echo "hub is running; open the tailscale serve HTTPS address to claim the desk"
echo "place the fleet private key at $CUA_DIR/id_ed25519 (mode 600) and known_hosts beside it"
