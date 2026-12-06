#!/usr/bin/env bash
# Removes Zapp. Use --purge to also delete the WhatsApp session and settings.
set -eu
APPDIR="$HOME/.local/share/zapp-app"
pkill -u "$(id -u)" -f "^[^ ]*python[0-9.]* $APPDIR/zapp\.py( |$)" 2>/dev/null && sleep 2 || true
rm -rf "$APPDIR"
rm -f "$HOME/.local/bin/zapp" \
      "$HOME/.local/share/applications/zapp.desktop" \
      "$HOME/.local/share/icons/hicolor/scalable/apps/zapp.svg" \
      "$HOME/.config/autostart/zapp.desktop"
if [ "${1:-}" = "--purge" ]; then
    rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/zapp" "${XDG_DATA_HOME:-$HOME/.local/share}/zapp"
    echo "Zapp removed (including session and settings)."
else
    echo "Zapp removed. Session/settings kept (use --purge to delete them)."
fi
