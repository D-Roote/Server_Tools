#!/usr/bin/env bash
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "sudo 없이 일반 사용자로 실행하세요." >&2
  exit 1
fi

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="$(id -un)"
SERVICE_NAME="dc-watcher.service"
PYTHON="$BASE_DIR/.venv/bin/python"

if [ ! -x "$PYTHON" ]; then
  echo "먼저 python3 -m venv .venv && .venv/bin/pip install -r requirements.txt 를 실행하세요." >&2
  exit 1
fi

TMPFILE="$(mktemp)"
trap 'rm -f "$TMPFILE"' EXIT
cat > "$TMPFILE" <<EOF
[Unit]
Description=DCInside new post to Telegram watcher
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$BASE_DIR
ExecStart="$PYTHON" "$BASE_DIR/watcher.py"
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF

sudo install -m 644 "$TMPFILE" "/etc/systemd/system/$SERVICE_NAME"
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
sudo systemctl restart "$SERVICE_NAME"
echo "[ 설치 완료 ] 상태 : sudo systemctl status $SERVICE_NAME"
echo "로그 : sudo journalctl -u $SERVICE_NAME -f"
