#!/usr/bin/env bash
# Zapp installer (Debian/Ubuntu, Arch/Manjaro, Fedora/RHEL, openSUSE).
# Usage: ./install.sh [--autostart]   (installs for your user only; sudo just for dependencies)
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPDIR="$HOME/.local/share/zapp-app"
BINDIR="$HOME/.local/bin"
DESKDIR="$HOME/.local/share/applications"
ICONDIR="$HOME/.local/share/icons/hicolor/scalable/apps"
# Prebuilt binary (x86_64), used only when Go is not available to build from source.
NOTIFY_URL="https://github.com/Penoi/zapp-linux/releases/download/v1.0.0/zapp-notify-linux-x86_64"
NOTIFY_SHA256="b304a539aff974d743c7d29845ca6d5795c0251bfe81a83611161dc8886c053b"

if [ "$(id -u)" -eq 0 ]; then
    echo "Run as your normal user (without sudo). The script asks for sudo only to install dependencies." >&2
    exit 1
fi

have_deps() {
    python3 -c 'import PyQt6.QtWebEngineWidgets, PyQt6.QtNetwork' 2>/dev/null
}

if have_deps; then
    echo "==> Dependencies already installed."
else
    echo "==> Installing dependencies (PyQt6 + QtWebEngine)..."
    if command -v pacman >/dev/null; then
        sudo pacman -S --needed --noconfirm python python-pyqt6 python-pyqt6-webengine
    elif command -v apt-get >/dev/null; then
        sudo apt-get update
        sudo apt-get install -y python3 python3-pyqt6 python3-pyqt6.qtwebengine
    elif command -v dnf >/dev/null; then
        sudo dnf install -y python3 python3-pyqt6 python3-pyqt6-webengine
    elif command -v zypper >/dev/null; then
        sudo zypper --non-interactive install python3 python3-PyQt6 python3-PyQt6-WebEngine
    else
        echo "Unknown package manager. Install PyQt6 and PyQt6-WebEngine manually." >&2
        exit 1
    fi
    have_deps || { echo "PyQt6 WebEngine is still not available to python3 (your distro release may be too old; see README)." >&2; exit 1; }
fi

echo "==> Preparing the notifier (zapp-notify)..."
NOTIFY=""
BUILD_DIR="$(mktemp -d)"
trap 'rm -rf "$BUILD_DIR"' EXIT
if command -v go >/dev/null && (cd "$SRC/notify" && CGO_ENABLED=0 GOTOOLCHAIN=auto \
        go build -trimpath -ldflags="-s -w" -o "$BUILD_DIR/zapp-notify" . ); then
    NOTIFY="$BUILD_DIR/zapp-notify"
    echo "    built from source."
elif [ "$(uname -m)" = "x86_64" ] && [ -x "$SRC/notify/zapp-notify" ]; then
    NOTIFY="$SRC/notify/zapp-notify"
    echo "    using the prebuilt binary (install Go >= 1.21 to build from source)."
elif [ "$(uname -m)" = "x86_64" ] && command -v curl >/dev/null \
        && curl -fsSL --proto '=https' -o "$BUILD_DIR/zapp-notify" "$NOTIFY_URL" \
        && echo "$NOTIFY_SHA256  $BUILD_DIR/zapp-notify" | sha256sum -c --quiet - ; then
    NOTIFY="$BUILD_DIR/zapp-notify"
    echo "    downloaded from the GitHub release (checksum verified)."
else
    echo "    WARNING: no Go and no binary for $(uname -m). Zapp works, but"
    echo "    notifications only arrive while the WhatsApp window is open."
fi

echo "==> Copying files..."
# Close the old Zapp (only the python process running exactly this file).
pkill -u "$(id -u)" -f "^[^ ]*python[0-9.]* $APPDIR/zapp\.py( |$)" 2>/dev/null && sleep 2 || true
install -d -m 700 "$APPDIR"
install -d "$BINDIR" "$DESKDIR" "$ICONDIR"
install -m 644 "$SRC/zapp.py" "$APPDIR/zapp.py"
install -m 644 "$SRC/zapp.svg" "$APPDIR/zapp.svg"
install -m 644 "$SRC/zapp.svg" "$ICONDIR/zapp.svg"
rm -f "$APPDIR/zapp-notify"
[ -n "$NOTIFY" ] && install -m 755 "$NOTIFY" "$APPDIR/zapp-notify"
# Remember where Zapp came from, for the "Check for updates" button in Settings.
rm -f "$APPDIR/source" "$APPDIR/version"
if command -v git >/dev/null && git -C "$SRC" rev-parse HEAD >/dev/null 2>&1; then
    printf '%s\n' "$SRC" > "$APPDIR/source"
    git -C "$SRC" rev-parse HEAD > "$APPDIR/version"
fi

cat > "$BINDIR/zapp" <<SH
#!/bin/sh
exec python3 "$APPDIR/zapp.py" "\$@"
SH
chmod 755 "$BINDIR/zapp"

cat > "$DESKDIR/zapp.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Zapp
GenericName=WhatsApp
Comment=Lightweight WhatsApp with a system tray icon
Exec=$BINDIR/zapp %u
Icon=zapp
Terminal=false
Categories=Network;InstantMessaging;
MimeType=x-scheme-handler/whatsapp;
StartupWMClass=zapp
DESK

if [ "${1:-}" = "--autostart" ]; then
    install -d "$HOME/.config/autostart"
    sed "s|^Exec=.*|Exec=$BINDIR/zapp --hidden|" "$DESKDIR/zapp.desktop" > "$HOME/.config/autostart/zapp.desktop"
    echo "==> Autostart enabled (starts hidden in the tray)."
fi

command -v update-desktop-database >/dev/null && update-desktop-database "$DESKDIR" 2>/dev/null || true
# WhatsApp links (group invites, "chat with" buttons) open in Zapp, unless another app already handles them.
if command -v xdg-mime >/dev/null && [ -z "$(xdg-mime query default x-scheme-handler/whatsapp 2>/dev/null)" ]; then
    xdg-mime default zapp.desktop x-scheme-handler/whatsapp 2>/dev/null || true
fi
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "==> Done! Open 'Zapp' from the app menu or run: zapp"
echo "    For notifications with WhatsApp closed: right-click the tray icon → Settings → Connect."
case ":$PATH:" in *":$BINDIR:"*) ;; *) echo "   (note: $BINDIR is not in your PATH)";; esac
