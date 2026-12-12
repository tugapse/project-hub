#!/usr/bin/env bash
# Installs or updates Project Hub as a local rootless Shadow systemd user service.
# Safe to run again: rebuilds the frontend/venv and restarts the user service.
#
#   ./deploy/install-shadow.sh
#   APP_PORT=9998 ./deploy/install-shadow.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
APP_PORT="${APP_PORT:-9998}"
APP_HOST="${APP_HOST:-127.0.0.1}"
DATA_DIR="${DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/project-hub-shadow}"
BIN_DIR="${HOME}/.local/bin"
UNIT_DIR="${HOME}/.config/systemd/user"
SERVICE_NAME="project-hub-shadow"

echo "==> Project Hub Local Shadow Installer"
echo "    Repo:     ${REPO_DIR}"
echo "    Data dir: ${DATA_DIR}"
echo "    Listen:   http://${APP_HOST}:${APP_PORT}"

echo "==> 1. Setting up Python virtual environment"
if [ ! -d "${REPO_DIR}/.venv" ]; then
  python3 -m venv "${REPO_DIR}/.venv"
fi
"${REPO_DIR}/.venv/bin/pip" install --quiet --upgrade pip
"${REPO_DIR}/.venv/bin/pip" install --quiet -r "${REPO_DIR}/src/server/requirements.txt"

echo "==> 2. Building Angular frontend"
(
  cd "${REPO_DIR}/src/client"
  npm ci --silent 2>/dev/null || npm install --silent
  npx ng build --base-href /
)

echo "==> 3. Preparing data directory and CLI wrapper"
mkdir -p "${DATA_DIR}" "${BIN_DIR}" "${UNIT_DIR}"
chmod 700 "${DATA_DIR}"

cat > "${BIN_DIR}/${SERVICE_NAME}" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="${REPO_DIR}/src"
export PROJECT_HUB_DATA_DIR="${DATA_DIR}"
export PROJECT_HUB_HOST="${APP_HOST}"
export PROJECT_HUB_PORT="${APP_PORT}"
exec "${REPO_DIR}/.venv/bin/python" -m server "\$@"
EOF
chmod 755 "${BIN_DIR}/${SERVICE_NAME}"

echo "==> 4. Installing systemd user service (${SERVICE_NAME}.service)"
cat > "${UNIT_DIR}/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=Project Hub Local Shadow Server
After=network-online.target

[Service]
Type=simple
WorkingDirectory=${REPO_DIR}
Environment=PYTHONPATH=${REPO_DIR}/src
Environment=PROJECT_HUB_DATA_DIR=${DATA_DIR}
Environment=PROJECT_HUB_HOST=${APP_HOST}
Environment=PROJECT_HUB_PORT=${APP_PORT}
ExecStart=${REPO_DIR}/.venv/bin/python -m server serve
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now "${SERVICE_NAME}.service"
systemctl --user restart "${SERVICE_NAME}.service"

echo "==> 5. Waiting for health check"
for _ in $(seq 1 20); do
  if curl -fsS "http://${APP_HOST}:${APP_PORT}/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done
curl -fsS "http://${APP_HOST}:${APP_PORT}/api/health" >/dev/null

echo ""
echo "✅ Project Hub Shadow is running at http://${APP_HOST}:${APP_PORT}"
echo ""
echo "First-time setup (if not already done):"
echo "  1. Create a local user:"
echo "     ${SERVICE_NAME} users add <username>"
echo "  2. Link this Shadow to your Main server (e.g. Raspberry Pi):"
echo "     ${SERVICE_NAME} sync link http://<main-host>/hub"
echo "  3. Restart the service so the background sync worker starts:"
echo "     systemctl --user restart ${SERVICE_NAME}"
echo ""
echo "Useful commands:"
echo "  ${SERVICE_NAME} sync status"
echo "  ${SERVICE_NAME} sync now"
echo "  journalctl --user -u ${SERVICE_NAME} -f"
