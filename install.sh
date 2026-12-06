#!/usr/bin/env bash
# Instalador do Zapp (Debian/Ubuntu, Arch/Manjaro, Fedora/RHEL, openSUSE).
# Uso: ./install.sh [--autostart]   (instala só para o seu usuário; sudo apenas para dependências)
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPDIR="$HOME/.local/share/zapp-app"
BINDIR="$HOME/.local/bin"
DESKDIR="$HOME/.local/share/applications"
ICONDIR="$HOME/.local/share/icons/hicolor/scalable/apps"
# Binário pré-compilado (x86_64), usado só quando não há Go para compilar do fonte.
NOTIFY_URL="https://github.com/Penoi/zapp-linux/releases/download/v1.0.0/zapp-notify-linux-x86_64"
NOTIFY_SHA256="0207ff0315251fdffb621c8d799dbab2d84f21ff4e8455484d21d546dfc2ede7"

if [ "$(id -u)" -eq 0 ]; then
    echo "Rode como seu usuário normal (sem sudo). O script pede sudo só para instalar dependências." >&2
    exit 1
fi

have_deps() {
    python3 -c 'import PyQt6.QtWebEngineWidgets, PyQt6.QtNetwork' 2>/dev/null
}

if have_deps; then
    echo "==> Dependências já presentes."
else
    echo "==> Instalando dependências (PyQt6 + QtWebEngine)..."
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
        echo "Gerenciador de pacotes não reconhecido. Instale PyQt6 e PyQt6-WebEngine manualmente." >&2
        exit 1
    fi
    have_deps || { echo "PyQt6 WebEngine não ficou disponível para o python3." >&2; exit 1; }
fi

echo "==> Preparando o notificador (zapp-notify)..."
NOTIFY=""
BUILD_DIR="$(mktemp -d)"
trap 'rm -rf "$BUILD_DIR"' EXIT
if command -v go >/dev/null && (cd "$SRC/notify" && CGO_ENABLED=0 GOTOOLCHAIN=auto \
        go build -trimpath -ldflags="-s -w" -o "$BUILD_DIR/zapp-notify" . ); then
    NOTIFY="$BUILD_DIR/zapp-notify"
    echo "    compilado a partir do código-fonte."
elif [ "$(uname -m)" = "x86_64" ] && [ -x "$SRC/notify/zapp-notify" ]; then
    NOTIFY="$SRC/notify/zapp-notify"
    echo "    usando o binário pré-compilado (instale Go >= 1.21 para compilar do fonte)."
elif [ "$(uname -m)" = "x86_64" ] && command -v curl >/dev/null \
        && curl -fsSL --proto '=https' -o "$BUILD_DIR/zapp-notify" "$NOTIFY_URL" \
        && echo "$NOTIFY_SHA256  $BUILD_DIR/zapp-notify" | sha256sum -c --quiet - ; then
    NOTIFY="$BUILD_DIR/zapp-notify"
    echo "    baixado da release do GitHub (checksum conferido)."
else
    echo "    AVISO: sem Go e sem binário para $(uname -m). O Zapp funciona, mas as"
    echo "    notificações só chegam com a janela do WhatsApp aberta."
fi

echo "==> Copiando arquivos..."
# Fecha o Zapp antigo (só o python rodando exatamente esse arquivo).
pkill -u "$(id -u)" -f "^[^ ]*python[0-9.]* $APPDIR/zapp\.py( |$)" 2>/dev/null && sleep 2 || true
install -d -m 700 "$APPDIR"
install -d "$BINDIR" "$DESKDIR" "$ICONDIR"
install -m 644 "$SRC/zapp.py" "$APPDIR/zapp.py"
install -m 644 "$SRC/zapp.svg" "$APPDIR/zapp.svg"
install -m 644 "$SRC/zapp.svg" "$ICONDIR/zapp.svg"
rm -f "$APPDIR/zapp-notify"
[ -n "$NOTIFY" ] && install -m 755 "$NOTIFY" "$APPDIR/zapp-notify"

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
Comment=WhatsApp leve com bandeja do sistema
Exec=$BINDIR/zapp
Icon=zapp
Terminal=false
Categories=Network;InstantMessaging;
StartupWMClass=zapp
DESK

if [ "${1:-}" = "--autostart" ]; then
    install -d "$HOME/.config/autostart"
    sed "s|^Exec=.*|Exec=$BINDIR/zapp --hidden|" "$DESKDIR/zapp.desktop" > "$HOME/.config/autostart/zapp.desktop"
    echo "==> Autostart ativado (inicia escondido na bandeja)."
fi

command -v update-desktop-database >/dev/null && update-desktop-database "$DESKDIR" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "==> Pronto! Abra 'Zapp' no menu de aplicativos ou rode: zapp"
echo "    Para notificações com o WhatsApp fechado: botão direito na bandeja → Config → Conectar."
case ":$PATH:" in *":$BINDIR:"*) ;; *) echo "   (obs: $BINDIR não está no seu PATH)";; esac
