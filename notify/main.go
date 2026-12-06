// zapp-notify: minimal WhatsApp notifier (whatsmeow) used by Zapp.
//
// Connects as a "linked device" and only listens for incoming messages to notify Zapp.
// It never sends messages, read receipts or presence ("online").
// Talks to Zapp through JSON lines on stdout; exits when stdin closes (Zapp quit).
//
// Usage: zapp-notify --db FILE [run|logout]
package main

import (
	"context"
	"database/sql"
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"sync"
	"time"

	"github.com/skip2/go-qrcode"
	"go.mau.fi/whatsmeow"
	waE2E "go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/store"
	"go.mau.fi/whatsmeow/store/sqlstore"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	waLog "go.mau.fi/whatsmeow/util/log"
	_ "modernc.org/sqlite"
)

// Messages older than this (e.g. received while the PC was off) do not notify.
const maxAge = 10 * time.Minute

var (
	outMu  sync.Mutex
	stdout = json.NewEncoder(os.Stdout)
)

func emit(v map[string]any) {
	outMu.Lock()
	defer outMu.Unlock()
	_ = stdout.Encode(v)
}

func fail(err error) {
	emit(map[string]any{"type": "error", "error": err.Error()})
	os.Exit(1)
}

func main() {
	dbPath := flag.String("db", "", "session database file")
	flag.Parse()
	if *dbPath == "" {
		fmt.Fprintln(os.Stderr, "usage: zapp-notify --db FILE [run|logout]")
		os.Exit(2)
	}
	cmd := flag.Arg(0)
	if cmd == "" {
		cmd = "run"
	}

	// Database holds the encryption keys: owner-only access.
	f, err := os.OpenFile(*dbPath, os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		fail(err)
	}
	f.Close()
	_ = os.Chmod(*dbPath, 0o600)

	ctx := context.Background()
	db, err := sql.Open("sqlite", "file:"+*dbPath+"?_pragma=foreign_keys(1)&_pragma=busy_timeout(5000)&_pragma=journal_mode(WAL)")
	if err != nil {
		fail(err)
	}
	db.SetMaxOpenConns(1)
	container := sqlstore.NewWithDB(db, "sqlite3", waLog.Noop)
	if err = container.Upgrade(ctx); err != nil {
		fail(err)
	}
	device, err := container.GetFirstDevice(ctx)
	if err != nil {
		fail(err)
	}

	store.SetOSInfo("Zapp (Linux)", [3]uint32{1, 0, 0})
	cli := whatsmeow.NewClient(device, waLog.Noop)

	if cmd == "logout" {
		if device.ID != nil {
			if err = cli.Connect(); err == nil {
				_ = cli.Logout(ctx)
			}
		}
		emit(map[string]any{"type": "logged_out"})
		return
	}

	n := &notifier{cli: cli, groups: map[types.JID]string{}}
	cli.AddEventHandler(n.handle)

	// Exit together with Zapp.
	go func() {
		_, _ = io.Copy(io.Discard, os.Stdin)
		cli.Disconnect()
		os.Exit(0)
	}()

	if device.ID == nil {
		qrs, _ := cli.GetQRChannel(ctx)
		if err = cli.Connect(); err != nil {
			fail(err)
		}
		for item := range qrs {
			switch item.Event {
			case "code":
				png, err := qrcode.Encode(item.Code, qrcode.Medium, 320)
				if err == nil {
					emit(map[string]any{"type": "qr", "png": base64.StdEncoding.EncodeToString(png)})
				}
			case "success":
				emit(map[string]any{"type": "paired"})
			default: // timeout, error
				emit(map[string]any{"type": "qr_" + item.Event})
				os.Exit(3)
			}
		}
	} else if err = cli.Connect(); err != nil {
		fail(err)
	}
	select {}
}

type notifier struct {
	cli    *whatsmeow.Client
	mu     sync.Mutex
	groups map[types.JID]string
}

func (n *notifier) handle(evt any) {
	switch e := evt.(type) {
	case *events.Connected:
		emit(map[string]any{"type": "connected"})
	case *events.LoggedOut:
		emit(map[string]any{"type": "logged_out"})
		os.Exit(4)
	case *events.StreamReplaced:
		emit(map[string]any{"type": "error", "error": "session replaced"})
		os.Exit(5)
	case *events.Message:
		n.onMessage(e)
	}
}

func (n *notifier) onMessage(e *events.Message) {
	info := e.Info
	if info.IsFromMe || info.Chat == types.StatusBroadcastJID || time.Since(info.Timestamp) > maxAge {
		return
	}
	body := describe(e.Message)
	if body == "" {
		return // reaction, edit, protocol message etc.
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if s, err := n.cli.Store.ChatSettings.GetChatSettings(ctx, info.Chat); err == nil {
		if s.MutedUntil.After(time.Now()) {
			return // chat muted in WhatsApp
		}
	}
	title := n.contactName(ctx, info.Sender, info.PushName)
	if info.IsGroup {
		title += " @ " + n.groupName(ctx, info.Chat)
	}
	emit(map[string]any{"type": "msg", "title": title, "body": body})
}

func (n *notifier) contactName(ctx context.Context, jid types.JID, push string) string {
	if c, err := n.cli.Store.Contacts.GetContact(ctx, jid.ToNonAD()); err == nil && c.Found {
		for _, s := range []string{c.FullName, c.FirstName, c.PushName} {
			if s != "" {
				return s
			}
		}
	}
	if push != "" {
		return push
	}
	return "+" + jid.User
}

func (n *notifier) groupName(ctx context.Context, jid types.JID) string {
	n.mu.Lock()
	name, ok := n.groups[jid]
	n.mu.Unlock()
	if ok {
		return name
	}
	name = "Group"
	if g, err := n.cli.GetGroupInfo(ctx, jid); err == nil && g.Name != "" {
		name = g.Name
	}
	n.mu.Lock()
	n.groups[jid] = name
	n.mu.Unlock()
	return name
}

func describe(m *waE2E.Message) string {
	if m == nil {
		return ""
	}
	if inner := m.GetEphemeralMessage().GetMessage(); inner != nil {
		return describe(inner)
	}
	if inner := m.GetViewOnceMessage().GetMessage(); inner != nil {
		return describe(inner)
	}
	switch {
	case m.GetConversation() != "":
		return m.GetConversation()
	case m.GetExtendedTextMessage() != nil:
		return m.GetExtendedTextMessage().GetText()
	case m.GetImageMessage() != nil:
		return withCaption("📷 Photo", m.GetImageMessage().GetCaption())
	case m.GetVideoMessage() != nil:
		return withCaption("🎥 Video", m.GetVideoMessage().GetCaption())
	case m.GetAudioMessage() != nil:
		return "🎤 Audio"
	case m.GetStickerMessage() != nil:
		return "Sticker"
	case m.GetDocumentMessage() != nil:
		return "📄 " + m.GetDocumentMessage().GetFileName()
	case m.GetContactMessage() != nil:
		return "👤 Contact"
	case m.GetLocationMessage() != nil, m.GetLiveLocationMessage() != nil:
		return "📍 Location"
	case m.GetPollCreationMessage() != nil, m.GetPollCreationMessageV3() != nil:
		return "📊 Poll"
	}
	return ""
}

func withCaption(kind, caption string) string {
	if caption == "" {
		return kind
	}
	return kind + ": " + caption
}
