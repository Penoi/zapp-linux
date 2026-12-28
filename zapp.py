#!/usr/bin/env python3
"""Zapp - lightweight WhatsApp for Linux with a system tray icon (KDE/StatusNotifier).

Three processes:
  * tray     (this file, default): icon, menu, settings, notifications. No browser.
  * window   (this file, --web): WhatsApp Web in QtWebEngine. Loads once, hidden, as soon
              as Zapp starts; while in the tray it stays frozen (0% CPU) and reopens instantly.
  * zapp-notify (Go/whatsmeow): receives messages and notifies the tray, ~25 MB.
"""

import base64
import hashlib
import hmac
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

APP = "zapp"
URL = "https://web.whatsapp.com/"
ALLOWED_HOST = "web.whatsapp.com"
FREEZE_DELAY_MS = 60_000  # let WhatsApp sync before freezing

HERE = Path(__file__).resolve().parent
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / APP
CONF_FILE = CONF_DIR / "config.json"
NOTIFY_DB = DATA_DIR / "notify.db"
ICON_FILE = HERE / "zapp.svg"
NOTIFY_BIN = next((p for p in (HERE / "zapp-notify", HERE / "notify" / "zapp-notify") if p.exists()), None)
TRAY_SOCK = f"{APP}-{os.getuid()}"
WEB_SOCK = f"{APP}-web-{os.getuid()}"

DEFAULTS = {"theme": "dark", "pw": None, "notify": False}

# Updates: install.sh records the git clone it ran from (HERE/source) and its commit (HERE/version).
REPO_URL = "https://github.com/Penoi/zapp-linux.git"
UPDATE_LOG = DATA_DIR / "update.log"


# ---------------------------------------------------------------- config ----
def load_conf():
    try:
        data = json.loads(CONF_FILE.read_text())
        return {**DEFAULTS, **{k: data[k] for k in DEFAULTS if k in data}}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_conf(conf):
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONF_DIR, 0o700)
    tmp = CONF_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(conf, f)
    os.replace(tmp, CONF_FILE)


def hash_pw(password, salt=None):
    salt = salt or os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 2**20)
    return {"salt": base64.b64encode(salt).decode(), "hash": base64.b64encode(h).decode()}


def check_pw(password, stored):
    if not stored:
        return True
    salt = base64.b64decode(stored["salt"])
    return hmac.compare_digest(hash_pw(password, salt)["hash"], stored["hash"])


# --------------------------------------------------------------- updates ----
def git(*args, timeout=60):
    """Run git without prompts. Returns (ok, output)."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        r = subprocess.run(["git", *args], capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        return False, "git is not installed."
    except subprocess.TimeoutExpired:
        return False, "git took too long (no internet?)."
    return r.returncode == 0, (r.stdout.strip() or r.stderr.strip())


def source_dir():
    """The git clone Zapp was installed from, if it still exists."""
    try:
        src = Path((HERE / "source").read_text().strip())
    except OSError:
        return None
    return src if (src / ".git").exists() and (src / "install.sh").exists() else None


def installed_version():
    try:
        return (HERE / "version").read_text().strip()
    except OSError:
        return ""


def latest_version():
    """Commit at the tip of the remote repository. Returns (ok, hash or error)."""
    src = source_dir()
    args = ("-C", str(src), "ls-remote", "origin", "HEAD") if src else ("ls-remote", REPO_URL, "HEAD")
    ok, out = git(*args)
    if not ok or not out:
        return False, out or "Could not reach the repository."
    return True, out.split()[0]


def fetch_source():
    """Bring the clone up to date (or clone it again). Returns (ok, source dir or error)."""
    src = source_dir()
    if src:
        ok, out = git("-C", str(src), "pull", "--ff-only")
        return (True, src) if ok else (False, out)
    src = HERE / "src"
    if (src / ".git").exists():
        ok, out = git("-C", str(src), "pull", "--ff-only")
    else:
        ok, out = git("clone", "--depth", "1", REPO_URL, str(src))
    return (True, src) if ok else (False, out)


# ----------------------------------------------------------------- links ----
def whatsapp_url(link):
    """Turn a WhatsApp link (whatsapp://, chat.whatsapp.com, wa.me, api.whatsapp.com) into the
    matching web.whatsapp.com address, or None if it is not one we can open in WhatsApp Web."""
    try:
        u = urlsplit(str(link).strip())
    except ValueError:
        return None
    scheme, host = u.scheme.lower(), (u.hostname or "").lower()
    q = parse_qs(u.query)
    parts = [p for p in u.path.split("/") if p]

    def send(phone):
        params = {"phone": "".join(c for c in phone if c.isdigit())}
        if q.get("text"):
            params["text"] = q["text"][0]
        return f"{URL}send?{urlencode(params)}"

    def invite(code):
        return f"{URL}accept?{urlencode({'code': code})}" if code.isalnum() else None

    if scheme == "whatsapp":
        action = host or (parts[0] if parts else "")
        if action == "chat" and q.get("code"):  # group invite
            return invite(q["code"][0])
        if action == "send" and q.get("phone"):
            return send(q["phone"][0])
        return URL
    if scheme not in ("http", "https"):
        return None
    if host == ALLOWED_HOST:
        return u._replace(scheme="https").geturl()
    if host == "chat.whatsapp.com" and parts:  # group invite: chat.whatsapp.com/CODE (or /invite/CODE)
        return invite(parts[-1])
    if host in ("wa.me", "www.wa.me") and len(parts) == 1 and parts[0].isdigit():
        return send(parts[0])
    if host in ("api.whatsapp.com", "whatsapp.com", "www.whatsapp.com") and parts[:1] == ["send"]:
        return send(q["phone"][0]) if q.get("phone") else URL
    return None


def link_from_args(args):
    """The first WhatsApp link among the command line arguments (the desktop file passes %u)."""
    for a in args:
        if not a.startswith("--"):
            url = whatsapp_url(a)
            if url:
                return url
    return None


CONF = load_conf()
WEB_MODE = "--web" in sys.argv

if WEB_MODE:
    # Must be set before Chromium starts.
    _scheme = "0" if CONF["theme"] == "dark" else "1"  # blink: 0 = dark, 1 = light
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        + f" --blink-settings=preferredColorScheme={_scheme}"
        " --renderer-process-limit=1 --disable-background-networking"
        " --force-prefers-reduced-motion --autoplay-policy=user-gesture-required"
        # Voice/video calls: WhatsApp Web refuses to call without SharedArrayBuffer, which
        # QtWebEngine does not expose on web.whatsapp.com (not cross-origin isolated here).
        # Only WhatsApp loads in this window; other links open in the system browser.
        " --enable-features=SharedArrayBuffer"
        # WebRTC Encoded Transform (end-to-end encrypted media), on by default in Chrome.
        " --enable-blink-features=RTCRtpScriptTransform"
    ).strip()

from PyQt6.QtCore import QEvent, QMimeData, QObject, QProcess, QSocketNotifier, Qt, QTimer, QUrl  # noqa: E402
from PyQt6.QtGui import QAction, QColor, QDesktopServices, QIcon, QImage, QKeySequence, QPalette, QPixmap  # noqa: E402
from PyQt6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QStackedWidget,
    QSystemTrayIcon, QVBoxLayout, QWidget,
)


def apply_theme(app, theme):
    app.setStyle("Fusion")
    p = QPalette()
    if theme == "dark":
        bg, base, fg, btn = "#111b21", "#202c33", "#e9edef", "#2a3942"
    else:
        bg, base, fg, btn = "#f0f2f5", "#ffffff", "#111b21", "#e9edef"
    for role, col in (
        (QPalette.ColorRole.Window, bg), (QPalette.ColorRole.Base, base),
        (QPalette.ColorRole.AlternateBase, bg), (QPalette.ColorRole.Button, btn),
        (QPalette.ColorRole.WindowText, fg), (QPalette.ColorRole.Text, fg),
        (QPalette.ColorRole.ButtonText, fg), (QPalette.ColorRole.ToolTipBase, base),
        (QPalette.ColorRole.ToolTipText, fg), (QPalette.ColorRole.Highlight, "#00a884"),
        (QPalette.ColorRole.HighlightedText, "#ffffff"),
    ):
        p.setColor(role, QColor(col))
    app.setPalette(p)


def on_signals(app, handler):
    """SIGTERM/SIGINT/SIGHUP call handler() inside the Qt event loop (no polling)."""
    rsock, wsock = socket.socketpair()
    rsock.setblocking(False)
    wsock.setblocking(False)
    signal.set_wakeup_fd(wsock.fileno())
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: QTimer.singleShot(0, handler))
    sn = QSocketNotifier(rsock.fileno(), QSocketNotifier.Type.Read, app)
    sn.activated.connect(lambda *_: rsock.recv(64))
    app._signal_keep = (rsock, wsock, sn)


def send(sock_name, msg, timeout=300):
    """Send a JSON line to another Zapp process. True if someone was listening."""
    s = QLocalSocket()
    s.connectToServer(sock_name)
    if not s.waitForConnected(timeout):
        return False
    s.write(json.dumps(msg).encode() + b"\n")
    s.waitForBytesWritten(timeout)
    s.disconnectFromServer()
    return True


class LineServer(QObject):
    """Local server (only the current user can access it) that delivers each JSON line received."""

    def __init__(self, name, on_msg, parent=None):
        super().__init__(parent)
        self.on_msg = on_msg
        self.clients = []
        QLocalServer.removeServer(name)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.listen(name)
        self.server.newConnection.connect(self._accept)

    def _accept(self):
        while self.server.hasPendingConnections():
            c = self.server.nextPendingConnection()
            self.clients.append(c)
            c.readyRead.connect(lambda c=c: self._read(c))
            c.disconnected.connect(lambda c=c: (self.clients.remove(c), c.deleteLater()))

    def _read(self, c):
        while c.canReadLine():
            try:
                self.on_msg(json.loads(bytes(c.readLine())))
            except ValueError:
                pass

    def close(self):
        self.server.close()


# =================================================================== TRAY ===
class ConfigDialog(QDialog):
    def __init__(self, tray):
        super().__init__()
        self.tray = tray
        self.setWindowTitle("Zapp - Settings")
        form = QFormLayout(self)

        self.theme = QComboBox()
        self.theme.addItem("Dark", "dark")
        self.theme.addItem("Light", "light")
        self.theme.setCurrentIndex(0 if CONF["theme"] == "dark" else 1)
        form.addRow("Theme:", self.theme)

        notif_row = QHBoxLayout()
        self.notif_label = QLabel()
        self.notif_btn = QPushButton()
        self.notif_btn.clicked.connect(self.toggle_notify)
        notif_row.addWidget(self.notif_label, 1)
        notif_row.addWidget(self.notif_btn)
        form.addRow("Notifications:", notif_row)
        self.refresh_notify()

        upd_row = QHBoxLayout()
        ver = installed_version()
        self.upd_label = QLabel(f"Version {ver[:7]}" if ver else "Version unknown")
        self.upd_btn = QPushButton("Check for updates")
        self.upd_btn.clicked.connect(self.check_update)
        upd_row.addWidget(self.upd_label, 1)
        upd_row.addWidget(self.upd_btn)
        form.addRow("Updates:", upd_row)

        self.cur, self.new, self.new2 = QLineEdit(), QLineEdit(), QLineEdit()
        for w in (self.cur, self.new, self.new2):
            w.setEchoMode(QLineEdit.EchoMode.Password)
        if CONF["pw"]:
            form.addRow("Current password:", self.cur)
        self.new.setPlaceholderText("empty = keep current" if CONF["pw"] else "optional")
        form.addRow("New password:", self.new)
        form.addRow("Repeat:", self.new2)
        self.remove = QCheckBox("Remove password")
        if CONF["pw"]:
            form.addRow(self.remove)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.theme_changed = False

    def refresh_notify(self):
        if NOTIFY_BIN is None:
            self.notif_label.setText("zapp-notify not installed")
            self.notif_btn.setEnabled(False)
            self.notif_btn.setText("Connect")
        elif CONF["notify"]:
            self.notif_label.setText("Connected (WhatsApp freezes in the tray: 0% CPU)")
            self.notif_btn.setText("Disconnect")
        else:
            self.notif_label.setText("Via WhatsApp Web (it does not freeze in the tray)")
            self.notif_btn.setText("Connect")

    def authorized(self):
        if CONF["pw"] and not check_pw(self.cur.text(), CONF["pw"]):
            QMessageBox.warning(self, "Zapp", "Enter the correct current password.")
            return False
        return True

    def toggle_notify(self):
        if not self.authorized():
            return
        if CONF["notify"]:
            self.tray.disconnect_notify()
        else:
            self.tray.pair_notify(self)
        self.refresh_notify()

    def busy(self, text):
        self.upd_btn.setEnabled(False)
        self.upd_label.setText(text)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()

    def idle(self, text):
        QApplication.restoreOverrideCursor()
        self.upd_btn.setEnabled(True)
        self.upd_label.setText(text)

    def check_update(self):
        self.busy("Checking...")
        ok, latest = latest_version()
        current = installed_version()
        if not ok:
            self.idle("Check failed")
            QMessageBox.warning(self, "Zapp", f"Could not check for updates:\n\n{latest}")
            return
        if latest == current:
            self.idle(f"Up to date ({current[:7]})")
            return
        self.idle("Update available")
        answer = QMessageBox.question(
            self, "Zapp", "A new version of Zapp is available.\n\n"
            "Update now? Zapp will close and reopen by itself (your WhatsApp session is kept).")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.busy("Downloading...")
        ok, src = fetch_source()
        if not ok:
            self.idle("Update failed")
            QMessageBox.warning(self, "Zapp", f"Could not download the update:\n\n{src}")
            return
        self.idle("Installing...")
        self.tray.run_update(src)
        self.reject()

    def save(self):
        if not self.authorized():
            return
        if self.new.text() != self.new2.text():
            QMessageBox.warning(self, "Zapp", "Passwords do not match.")
            return
        new_theme = self.theme.currentData()
        self.theme_changed = new_theme != CONF["theme"]
        CONF["theme"] = new_theme
        if self.remove.isChecked():
            CONF["pw"] = None
        elif self.new.text():
            CONF["pw"] = hash_pw(self.new.text())
        save_conf(CONF)
        self.accept()


class QrDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Zapp - Connect notifications")
        lay = QVBoxLayout(self)
        info = QLabel(
            "On your phone: WhatsApp → Linked devices → Link a device,\n"
            "and scan the code. It shows up as \"Zapp (Linux)\".")
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img = QLabel("Generating code...")
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img.setMinimumSize(320, 320)
        lay.addWidget(info)
        lay.addWidget(self.img)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def set_qr(self, png_b64):
        pm = QPixmap()
        pm.loadFromData(base64.b64decode(png_b64), "PNG")
        self.img.setPixmap(pm)


class Tray(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.web_visible = False
        self.web_active = False
        self.web_proc = None
        self.reopen_web = False
        self.pending_show = False
        self.pending_url = None
        self.notifier = None
        self.notify_ok = False
        self.qr_dialog = None
        self.retry = QTimer(self, singleShot=True, interval=30_000)
        self.retry.timeout.connect(self.start_notify)

        self.server = LineServer(TRAY_SOCK, self.on_msg, self)

        self.tray = QSystemTrayIcon(app.windowIcon(), self)
        self.tray.setToolTip("Zapp")
        menu = QMenu()
        for text, slot in (("Open", self.open_web), ("Settings", self.open_config), (None, None),
                           ("Quit Zapp", self.quit_app)):
            if text is None:
                menu.addSeparator()
                continue
            act = QAction(text, menu)
            act.triggered.connect(slot)
            menu.addAction(act)
        self.menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_tray)
        self.tray.messageClicked.connect(self.open_web)
        self.tray.show()

        if CONF["notify"] and NOTIFY_BIN:
            self.start_notify()

    # --- WhatsApp window (separate process)
    def open_web(self, url=None):
        url = url if isinstance(url, str) else None  # Qt signals may pass other arguments
        if send(WEB_SOCK, {"cmd": "show", "url": url}):
            return
        self.pending_show = True  # show as soon as the window reports it is up
        self.pending_url = url or self.pending_url
        self.start_web()

    def start_web(self):
        if self.web_proc and self.web_proc.state() != QProcess.ProcessState.NotRunning:
            return
        self.web_proc = QProcess(self)
        self.web_proc.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedChannels)
        self.web_proc.finished.connect(self.on_web_exit)
        self.web_proc.start(sys.executable, [str(Path(__file__).resolve()), "--web", "--hidden"])

    def on_web_exit(self):
        was_visible = self.web_visible
        self.web_visible = self.web_active = False
        if self.reopen_web:
            self.reopen_web = False
            self.open_web() if was_visible else self.start_web()

    def on_tray(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.web_visible and self.web_active:
                send(WEB_SOCK, {"cmd": "hide"})
            else:
                self.open_web()

    def on_msg(self, msg):
        cmd = msg.get("cmd")
        if cmd == "show":  # second launch of zapp (maybe with a WhatsApp link)
            self.open_web(msg.get("url"))
        elif cmd == "state":
            self.web_visible, self.web_active = msg.get("visible", False), msg.get("active", False)
            if self.pending_show:
                self.pending_show = False
                url, self.pending_url = self.pending_url, None
                if url or not self.web_visible:
                    send(WEB_SOCK, {"cmd": "show", "url": url})
        elif cmd == "notif" and not self.notify_ok:
            # Notification from the window; if zapp-notify is connected it already notifies (avoid duplicates).
            self.notify(msg.get("title", ""), msg.get("body", ""))

    def notify(self, title, body):
        if CONF["pw"]:
            title, body = "Zapp", "New message"  # do not leak content when a password is set
        self.tray.showMessage(title or "Zapp", body, self.app.windowIcon(), 6000)

    # --- zapp-notify (Go)
    def start_notify(self):
        if self.notifier or not NOTIFY_BIN:
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(DATA_DIR, 0o700)
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        p.setStandardErrorFile(QProcess.nullDevice())
        p.readyReadStandardOutput.connect(self.on_notify_out)
        p.finished.connect(self.on_notify_exit)
        p.start(str(NOTIFY_BIN), ["--db", str(NOTIFY_DB), "run"])
        self.notifier = p

    def stop_notify(self):
        p, self.notifier = self.notifier, None
        self.notify_ok = False
        if p:
            p.finished.disconnect()
            p.closeWriteChannel()  # zapp-notify exits on its own when stdin closes
            if not p.waitForFinished(2000):
                p.kill()
                p.waitForFinished(1000)

    def on_notify_out(self):
        p = self.notifier
        while p and p.canReadLine():
            try:
                ev = json.loads(bytes(p.readLine()))
            except ValueError:
                continue
            t = ev.get("type")
            if t == "qr" and self.qr_dialog:
                self.qr_dialog.set_qr(ev["png"])
            elif t == "qr" and not self.qr_dialog:
                # Session lost outside the pairing screen: do not wait for a QR code.
                self.stop_notify()
                self.set_notify(False)
            elif t == "paired":
                self.set_notify(True)
                if self.qr_dialog:
                    self.qr_dialog.accept()
            elif t == "connected":
                self.notify_ok = True
            elif t == "msg" and not self.web_active:
                self.notify(ev.get("title", ""), ev.get("body", ""))

    def on_notify_exit(self, code, _status):
        self.notifier = None
        self.notify_ok = False
        if code == 4:  # unlinked from the phone
            self.set_notify(False)
            NOTIFY_DB.unlink(missing_ok=True)
            self.tray.showMessage("Zapp", "Notifications were unlinked from the phone.",
                                  self.app.windowIcon(), 6000)
        elif code == 3 and self.qr_dialog:  # QR code expired
            self.qr_dialog.reject()
        elif CONF["notify"] and code != 0:
            self.retry.start()  # e.g. no internet right after boot

    def set_notify(self, on):
        CONF["notify"] = on
        save_conf(CONF)

    def pair_notify(self, parent):
        self.stop_notify()
        self.qr_dialog = QrDialog(parent)
        self.start_notify()
        ok = self.qr_dialog.exec() == QDialog.DialogCode.Accepted
        self.qr_dialog = None
        if not ok:
            self.stop_notify()
            self.wipe_notify_db()
            QMessageBox.information(parent, "Zapp", "Linking cancelled or code expired.")

    def disconnect_notify(self):
        self.stop_notify()
        if NOTIFY_BIN and NOTIFY_DB.exists():
            p = QProcess()
            p.start(str(NOTIFY_BIN), ["--db", str(NOTIFY_DB), "logout"])
            p.closeWriteChannel()
            p.waitForFinished(8000)
        self.wipe_notify_db()
        self.set_notify(False)

    @staticmethod
    def wipe_notify_db():
        for suffix in ("", "-wal", "-shm"):
            Path(str(NOTIFY_DB) + suffix).unlink(missing_ok=True)

    # --- menu
    def open_config(self):
        self.menu.setEnabled(False)
        try:
            dlg = ConfigDialog(self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                apply_theme(self.app, CONF["theme"])
                if dlg.theme_changed and send(WEB_SOCK, {"cmd": "quit"}):
                    self.reopen_web = True  # reload with the new theme
        finally:
            self.menu.setEnabled(True)

    def run_update(self, src):
        """Run install.sh from the updated clone in a detached shell, quit, and let it reopen Zapp."""
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        script = ('exec >>"$3" 2>&1; echo "== update $(date)"; cd "$1" && ./install.sh; '
                  'sleep 1; exec "$4" "$2"')
        ok = QProcess.startDetached("sh", ["-c", script, "sh", str(src), str(HERE / "zapp.py"),
                                           str(UPDATE_LOG), sys.executable])[0]
        if not ok:
            QMessageBox.warning(None, "Zapp", "Could not start the installer.")
            return
        QTimer.singleShot(0, self.quit_app)

    def quit_app(self):
        send(WEB_SOCK, {"cmd": "quit"})
        self.stop_notify()
        self.tray.hide()
        self.app.quit()


def tray_main():
    link = link_from_args(sys.argv[1:])
    if send(TRAY_SOCK, {"cmd": "show", "url": link}):
        return 0  # already running: just open the window (and the link)
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setDesktopFileName(APP)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(ICON_FILE)) if ICON_FILE.exists() else QIcon.fromTheme("whatsapp"))
    apply_theme(app, CONF["theme"])
    tray = Tray(app)
    on_signals(app, tray.quit_app)
    # The window always loads in the background right away, so opening it later is instant.
    if link or "--hidden" not in sys.argv or not QSystemTrayIcon.isSystemTrayAvailable():
        QTimer.singleShot(0, lambda: tray.open_web(link))
    else:
        QTimer.singleShot(0, tray.start_web)
    return app.exec()


# ================================================================= WINDOW ===
def web_main():
    from PyQt6.QtWebEngineCore import (
        QWebEnginePage, QWebEngineProfile, QWebEngineSettings, qWebEngineChromiumVersion,
    )
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    try:
        from PyQt6.QtWebEngineCore import QWebEnginePermission  # Qt >= 6.8
    except ImportError:
        QWebEnginePermission = None

    class PasteFix(QObject):
        """Images copied in a browser ("Copy image") also carry the image's web address as
        text/uri-list, and QtWebEngine then hands the page only that address, so WhatsApp gets no
        file. Right before Ctrl+V / Shift+Insert, drop those addresses when there is an image."""

        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Type.KeyPress and (
                    ev.matches(QKeySequence.StandardKey.Paste)
                    or (ev.key() == Qt.Key.Key_Insert
                        and ev.modifiers() == Qt.KeyboardModifier.ShiftModifier)):
                self.fix_clipboard()
            return False

        @staticmethod
        def fix_clipboard():
            clip = QApplication.clipboard()
            md = clip.mimeData()
            if md is None or not md.hasUrls() or not (
                    md.hasImage() or any(f.startswith("image/") for f in md.formats())):
                return
            if all(u.isLocalFile() for u in md.urls()):
                return  # files copied in a file manager: keep them
            fixed = QMimeData()
            for fmt in md.formats():
                # "/" skips X11 TARGETS, TIMESTAMP; the image is set below in Qt's own format.
                if "/" in fmt and fmt not in ("text/uri-list", "application/x-qt-image"):
                    fixed.setData(fmt, md.data(fmt))
            img = md.imageData()  # QtWebEngine only takes the image from Qt's own image format
            if not isinstance(img, QImage):
                img = QImage()
                for fmt in md.formats():
                    if fmt.startswith("image/") and img.loadFromData(md.data(fmt)):
                        break
            if img.isNull():
                return
            fixed.setImageData(img)
            clip.setMimeData(fixed)

    class Page(QWebEnginePage):
        """Only navigate inside WhatsApp; external links open in the system browser."""

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):
            if not is_main_frame or url.host() == ALLOWED_HOST or url.scheme() in ("blob", "data", "about"):
                return True
            self.open_link(url)
            return False

        def open_link(self, url):
            # WhatsApp links (group invites, wa.me...) stay in Zapp; the rest go to the system browser.
            target = whatsapp_url(url.toString())
            if target:
                QTimer.singleShot(0, lambda: self.load(QUrl(target)))
            elif url.scheme() in ("http", "https", "mailto"):
                QDesktopServices.openUrl(url)

        def createWindow(self, _type):
            tmp = QWebEnginePage(self.profile(), self)
            tmp.urlChanged.connect(lambda u: (self.open_link(u), tmp.deleteLater()))
            return tmp

    class LockScreen(QWidget):
        def __init__(self, on_unlock):
            super().__init__()
            self.on_unlock = on_unlock
            self.fails = 0
            self.blocked_until = 0.0
            lay = QVBoxLayout(self)
            lay.addStretch()
            title = QLabel("Zapp locked")
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title.setStyleSheet("font-size: 20px; font-weight: bold;")
            self.pw = QLineEdit()
            self.pw.setEchoMode(QLineEdit.EchoMode.Password)
            self.pw.setPlaceholderText("Password")
            self.pw.setFixedWidth(260)
            self.pw.returnPressed.connect(self.try_unlock)
            self.msg = QLabel("")
            self.msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(title)
            lay.addWidget(self.pw, alignment=Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(self.msg)
            lay.addStretch()

        def reset(self):
            self.pw.clear()
            self.msg.clear()
            self.pw.setFocus()

        def try_unlock(self):
            now = time.monotonic()
            if now < self.blocked_until:
                self.msg.setText(f"Wait {int(self.blocked_until - now) + 1}s")
                return
            ok = check_pw(self.pw.text(), load_conf()["pw"])
            self.pw.clear()
            if ok:
                self.fails = 0
                self.on_unlock()
            else:
                self.fails += 1
                # Increasing delay against brute force: 0, 0, 2, 4, 8 ... up to 60s
                if self.fails >= 3:
                    self.blocked_until = now + min(60, 2 ** (self.fails - 2))
                self.msg.setText("Wrong password")

    class Window(QMainWindow):
        def __init__(self, app):
            super().__init__()
            self.app = app
            self.quitting = False
            self.setWindowTitle("Zapp")
            self.setWindowIcon(app.windowIcon())
            self.resize(1100, 750)

            DATA_DIR.mkdir(parents=True, exist_ok=True)
            os.chmod(DATA_DIR, 0o700)
            self.profile = profile = QWebEngineProfile(APP, self)
            profile.setPersistentStoragePath(str(DATA_DIR / "storage"))
            profile.setCachePath(str(DATA_DIR / "cache"))
            profile.setHttpCacheMaximumSize(50 * 2**20)
            profile.setHttpUserAgent(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{qWebEngineChromiumVersion()} Safari/537.36")
            profile.downloadRequested.connect(self.on_download)
            if hasattr(profile, "setNotificationPresenter"):
                profile.setNotificationPresenter(self.on_notification)

            s = profile.settings()
            W = QWebEngineSettings.WebAttribute
            for attr, val in ((W.PluginsEnabled, False), (W.PdfViewerEnabled, False),
                              (W.LocalContentCanAccessRemoteUrls, False),
                              (W.LocalContentCanAccessFileUrls, False),
                              (W.AllowRunningInsecureContent, False),
                              (W.PlaybackRequiresUserGesture, True),
                              # Pasting photos and files: WhatsApp reads them via the Clipboard API.
                              (W.JavascriptCanAccessClipboard, True), (W.JavascriptCanPaste, True)):
                s.setAttribute(attr, val)

            self.page = Page(profile, self)
            if QWebEnginePermission is not None:
                self.page.permissionRequested.connect(self.on_permission)
            else:
                self.page.featurePermissionRequested.connect(self.on_feature_permission)
            self.view = QWebEngineView()
            self.view.setPage(self.page)
            self.view.setUrl(QUrl(URL))

            self.lock = LockScreen(self.unlock)
            self.stack = QStackedWidget()
            self.stack.addWidget(self.view)
            self.stack.addWidget(self.lock)
            self.setCentralWidget(self.stack)

            self.freeze_timer = QTimer(self, singleShot=True, interval=FREEZE_DELAY_MS)
            self.freeze_timer.timeout.connect(self.freeze)
            self.server = LineServer(WEB_SOCK, self.on_cmd, self)
            app.applicationStateChanged.connect(lambda _s: self.report())
            self.relock()

        def report(self):
            active = self.isVisible() and self.app.applicationState() == Qt.ApplicationState.ApplicationActive
            send(TRAY_SOCK, {"cmd": "state", "visible": self.isVisible(), "active": active}, 100)

        def on_cmd(self, msg):
            cmd = msg.get("cmd")
            if cmd == "show":
                self.show_window()
                self.open_url(msg.get("url"))
            elif cmd == "hide":
                self.close()
            elif cmd == "quit":
                self.quit_web()

        def open_url(self, url):
            url = QUrl(url) if isinstance(url, str) else QUrl()
            if url.scheme() == "https" and url.host() == ALLOWED_HOST:
                self.view.setUrl(url)

        def relock(self):
            CONF.update(load_conf())  # pick up a new password if it changed in settings
            if CONF["pw"]:
                self.stack.setCurrentWidget(self.lock)
                self.lock.reset()
            else:
                self.stack.setCurrentWidget(self.view)

        def unlock(self):
            self.stack.setCurrentWidget(self.view)
            self.view.setFocus()

        def closeEvent(self, event):
            if self.quitting:
                event.accept()
                return
            event.ignore()
            self.hide()
            self.relock()
            self.report()
            self.freeze_timer.start()

        def freeze(self):
            # A frozen page runs no JavaScript: only worth it if zapp-notify handles notifications.
            if not self.isVisible() and load_conf()["notify"]:
                self.page.setLifecycleState(QWebEnginePage.LifecycleState.Frozen)

        def show_window(self):
            self.freeze_timer.stop()
            if self.page.lifecycleState() != QWebEnginePage.LifecycleState.Active:
                self.page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
            if self.isMinimized():
                self.showNormal()
            self.show()
            self.raise_()
            self.activateWindow()
            self.report()

        def quit_web(self):
            self.quitting = True
            self.server.close()
            self.hide()
            self.report()
            # Page before profile, so Chromium flushes everything and exits cleanly.
            self.view.setPage(None)
            self.page.deleteLater()
            QTimer.singleShot(0, self.app.quit)

        def on_download(self, item):
            # Ask where to save, starting in ~/Downloads with WhatsApp's file name.
            target = Path.home() / "Downloads"
            target.mkdir(exist_ok=True)
            path, _ = QFileDialog.getSaveFileName(self, "Save file", str(target / item.downloadFileName()))
            if not path:
                item.cancel()
                return
            path = Path(path)
            item.setDownloadDirectory(str(path.parent))
            item.setDownloadFileName(path.name)
            item.accept()

        def on_notification(self, notif):
            send(TRAY_SOCK, {"cmd": "notif", "title": notif.title(), "body": notif.message()}, 100)
            notif.show()

        def on_permission(self, perm):
            P = QWebEnginePermission.PermissionType
            ok = perm.origin().host() == ALLOWED_HOST and perm.permissionType() in (
                P.Notifications, P.MediaAudioCapture, P.MediaVideoCapture, P.MediaAudioVideoCapture,
                P.ClipboardReadWrite)
            perm.grant() if ok else perm.deny()

        def on_feature_permission(self, origin, feature):
            F = QWebEnginePage.Feature
            ok = origin.host() == ALLOWED_HOST and feature in (
                F.Notifications, F.MediaAudioCapture, F.MediaVideoCapture, F.MediaAudioVideoCapture,
                getattr(F, "ClipboardReadWrite", None))
            policy = (QWebEnginePage.PermissionPolicy.PermissionGrantedByUser if ok
                      else QWebEnginePage.PermissionPolicy.PermissionDeniedByUser)
            self.page.setFeaturePermission(origin, feature, policy)

    if send(WEB_SOCK, {"cmd": "show"}):
        return 0
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setDesktopFileName(APP)
    app.setQuitOnLastWindowClosed(False)  # hide != quit; quit_web() decides
    app.setWindowIcon(QIcon(str(ICON_FILE)) if ICON_FILE.exists() else QIcon.fromTheme("whatsapp"))
    apply_theme(app, CONF["theme"])
    paste_fix = PasteFix(app)
    app.installEventFilter(paste_fix)
    win = Window(app)
    on_signals(app, win.quit_web)
    # If the tray dies without notice, the window does not become an orphan.
    tray_pid = os.getppid()
    orphan = QTimer(app, interval=5000)
    orphan.timeout.connect(lambda: os.getppid() != tray_pid and win.quit_web())
    orphan.start()
    if "--hidden" in sys.argv:
        win.report()
        win.freeze_timer.start()
    else:
        win.show_window()
    return app.exec()


def main():
    return web_main() if WEB_MODE else tray_main()


if __name__ == "__main__":
    sys.exit(main())
