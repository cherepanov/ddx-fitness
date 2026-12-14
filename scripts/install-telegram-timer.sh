#!/usr/bin/env bash
# Install user systemd timer: ./ddx bot once every 1 minute.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"
cp "$ROOT/scripts/systemd/ddx-telegram-bot.service" "$UNIT_DIR/"
cp "$ROOT/scripts/systemd/ddx-telegram-bot.timer" "$UNIT_DIR/"
# Rewrite WorkingDirectory/ExecStart to this checkout
sed -i "s|WorkingDirectory=.*|WorkingDirectory=$ROOT|" "$UNIT_DIR/ddx-telegram-bot.service"
sed -i "s|ExecStart=.*|ExecStart=$ROOT/ddx bot once|" "$UNIT_DIR/ddx-telegram-bot.service"
systemctl --user daemon-reload
systemctl --user enable --now ddx-telegram-bot.timer
# Survive logout so bot keeps polling
loginctl enable-linger "$USER" 2>/dev/null || true
systemctl --user status ddx-telegram-bot.timer --no-pager
echo "OK — timer active. Test: systemctl --user start ddx-telegram-bot.service"
