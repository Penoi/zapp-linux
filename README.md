# Zapp

Lightweight WhatsApp for Linux, with a system tray icon.

Zapp opens WhatsApp Web in its own window, outside your browser. When you close the
window it stays in the tray and reopens instantly. It can notify you of new messages even
with the window closed, using almost no CPU.

## Features

- **Tray icon:** click to show or hide; right-click for the menu.
- **Opens fast:** the window loads in the background when Zapp starts.
- **Light:** with notifications linked, WhatsApp stays frozen in the tray (0% CPU).
- **Notifications with the window closed:** chats muted on your phone stay muted.
- **Voice and video calls** straight from the window (microphone and camera).
- **Optional password:** locks the window and hides notification content.
- **Dark or light theme.**
- **Paste photos and files** straight into the message box (Ctrl+V).
- **WhatsApp links** (group invites, `wa.me`, "Chat on WhatsApp" buttons) open in Zapp: the
  installer registers it for `whatsapp://` links if no other app handles them.
- **External links** open in your default browser. **Downloads** ask where to save (starting in `~/Downloads`).
- **Update button** in Settings: gets the latest version from GitHub and reinstalls itself.

## Requirements

- Linux with a system tray (KDE, GNOME with the AppIndicator extension, XFCE, Cinnamon etc.)
- Python 3 with PyQt6 and QtWebEngine. The installer handles this on (tested):
  - Ubuntu 24.04+ / Linux Mint 22+
  - Debian 12+
  - Arch / Manjaro
  - Fedora
  - openSUSE Tumbleweed

  Older releases (Ubuntu 22.04, Mint 21, openSUSE Leap 15) do not ship PyQt6-WebEngine
  in their repositories, so they are not supported.

## Installation

```bash
git clone https://github.com/Penoi/zapp-linux.git
cd zapp-linux
./install.sh
```

Run it as your normal user, **without `sudo`**. The script only asks for your password to
install dependencies. To start Zapp with your computer, hidden in the tray:

```bash
./install.sh --autostart
```

Then open **Zapp** from your app menu (or run `zapp` in a terminal).

## First run

1. Open Zapp and scan the WhatsApp Web QR code with your phone.
2. **Notifications with the window closed (recommended):** right-click the tray icon
   → **Settings** → **Connect**. On your phone go to *WhatsApp → Linked devices →
   Link a device* and scan the code. It shows up as **"Zapp (Linux)"**.

Without this step Zapp works normally, but WhatsApp does not freeze in the tray,
because it is the one producing the notifications.

## Settings

Right-click the tray icon → **Settings**:

| Option        | What it does                                                   |
|---------------|----------------------------------------------------------------|
| Theme         | Dark or light                                                  |
| Notifications | Links or unlinks message notifications with the window closed  |
| Password      | Sets, changes or removes the lock password                     |
| Updates       | Checks GitHub for a new version, installs it and reopens Zapp  |

To quit Zapp completely: right-click the tray icon → **Quit Zapp**.

## Updating

Right-click the tray icon → **Settings** → **Check for updates**. Zapp pulls the latest
version into the folder you cloned it to (or clones it again if that folder is gone),
reinstalls itself and reopens. Your WhatsApp session and settings are kept. The installer
log is in `~/.local/share/zapp/update.log`.

You can also update by hand: `git pull && ./install.sh` in the cloned folder. There is
no need to uninstall first.

## Privacy

- Everything stays on your computer: `~/.config/zapp` (settings) and
  `~/.local/share/zapp` (WhatsApp session), readable only by your user.
- The notifier (`zapp-notify`) only **receives** message events. It never sends messages,
  never marks them as read and never shows you as "online".
- The password is stored as a hash (scrypt), never in plain text.

## Uninstall

```bash
./uninstall.sh           # removes the app, keeps the WhatsApp session
./uninstall.sh --purge   # also removes the session and settings
```

If you linked notifications, you can also remove them on your phone under
*Linked devices*.

## Troubleshooting

- **The tray icon does not show up (GNOME):** install the
  *AppIndicator and KStatusNotifierItem Support* extension.
- **Notifications only arrive with the window open:** link notifications in
  **Settings → Connect**. The installer builds the notifier if you have Go (1.21+);
  without Go, on x86_64 it downloads the binary from the GitHub release and verifies
  its checksum. Other architectures (ARM etc.) need Go installed.
- **`zapp` is not found in the terminal:** add `~/.local/bin` to your `PATH`
  or open it from the app menu.

## Files

```
install.sh      installer
uninstall.sh    uninstaller
zapp.py         the app (tray + WhatsApp window)
zapp.svg        icon
notify/         notifier source code in Go (whatsmeow)
```

## License

MIT. Independent project, not affiliated with WhatsApp or Meta.
