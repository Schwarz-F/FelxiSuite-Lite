// Explicit one-message UID MOVE. Never emulate MOVE with COPY/STORE/EXPUNGE.
// This candidate only accepts implicit TLS so its post-TLS command gate sees
// the exact plaintext commands (not an encrypted STARTTLS connection).
package main

import (
	"bytes"
	"crypto/tls"
	"errors"
	"net"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	imap "github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapclient"
)

const moveReadLimit = 8 * 1024 * 1024

var moveTag = regexp.MustCompile(`^[A-Za-z0-9]+$`)

type MoveResult struct {
	State               string `json:"state"`
	Folder              string `json:"folder"`
	UID                 uint32 `json:"uid"`
	Validity            uint32 `json:"validity"`
	Destination         string `json:"destination"`
	DestinationValidity uint32 `json:"destination_validity"`
	DestinationUID      uint32 `json:"destination_uid"`
	MoveMode            string `json:"move_mode"`
}

// Even if the library changes capability state on an unsolicited response
// between our explicit CAPABILITY check and Move(), the built-in fallback
// cannot cross this gate. Once armed only one complete exact UID MOVE command
// may reach the wire. All later writes, including fallback and logout, close.
// A partial socket write is conservatively an attempted mutation.
type moveWire struct {
	net.Conn
	mu        sync.Mutex
	armed     bool
	attempted bool
	uid       uint32
	readBytes int
}

func (w *moveWire) Read(p []byte) (int, error) {
	if w.Conn.SetReadDeadline(time.Now().Add(8*time.Second)) != nil {
		return 0, errors.New("deadline")
	}
	n, e := w.Conn.Read(p)
	w.readBytes += n
	if w.readBytes > moveReadLimit {
		w.Conn.Close()
		return 0, errors.New("move response exceeds bound")
	}
	return n, e
}
func (w *moveWire) arm(uid uint32)     { w.mu.Lock(); w.armed = true; w.uid = uid; w.mu.Unlock() }
func (w *moveWire) wasAttempted() bool { w.mu.Lock(); defer w.mu.Unlock(); return w.attempted }
func (w *moveWire) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.armed {
		if w.attempted || !exactMoveWireLine(p, w.uid) {
			w.Conn.Close()
			return 0, errors.New("non-MOVE write forbidden")
		}
		w.attempted = true
	}
	if w.Conn.SetWriteDeadline(time.Now().Add(8*time.Second)) != nil {
		return 0, errors.New("deadline")
	}
	return w.Conn.Write(p)
}

func exactMoveWireLine(p []byte, uid uint32) bool {
	if len(p) < 12 || len(p) > 2048 || !bytes.HasSuffix(p, []byte("\r\n")) || bytes.ContainsAny(p[:len(p)-2], "\r\n\x00") {
		return false
	}
	line := string(p[:len(p)-2])
	tag, res, ok := strings.Cut(line, " ")
	if !ok || !moveTag.MatchString(tag) {
		return false
	}
	prefix := "UID MOVE " + strconv.FormatUint(uint64(uid), 10) + " "
	if uid == 0 || !strings.HasPrefix(res, prefix) {
		return false
	}
	// Typed mailbox encoder normally quotes its bounded valid mailbox name.
	// Reject literal continuations to ensure one entire command write only.
	mb := strings.TrimPrefix(res, prefix)
	if mb == "INBOX" {
		return true
	}
	if len(mb) < 2 || mb[0] != '"' || mb[len(mb)-1] != '"' {
		return false
	}
	for i := 1; i < len(mb)-1; i++ {
		if mb[i] == '"' {
			return false
		}
		if mb[i] == '\\' {
			i++
			if i >= len(mb)-1 || (mb[i] != '\\' && mb[i] != '"') {
				return false
			}
		}
	}
	return true
}

func exactCapabilities(caps imap.CapSet) bool {
	_, move := caps[imap.CapMove]
	_, uidplus := caps[imap.CapUIDPlus]
	return move && uidplus
}
func moveRequest(r Request) bool {
	if r.Protocol != protocol || (r.Op != "imap_move" && r.Op != "imap_move_preflight") || !safe(r.Host, 253) || strings.ContainsAny(r.Host, " /\\@?#\t\r\n") || r.Port < 1 || r.Port > 65535 || r.Security != "tls" || !safe(r.Username, 512) || !safe(r.Password, 8192) || r.Raw != "" || r.RawSHA256 != "" || r.Attachments != nil || r.Sender != "" || r.Recipient != "" || r.To != nil || r.Cc != nil || r.Bcc != nil || r.Seen != nil {
		return false
	}
	return r.UID != 0 && r.Validity != 0 && validFolderName(r.Folder) && validFolderName(r.Destination) && folderIdentity(r.Folder) == r.Folder && folderIdentity(r.Destination) == r.Destination && r.Folder != r.Destination && (r.MoveMode == "move" || r.MoveMode == "trash") && ((r.Op == "imap_move_preflight" && r.DestinationValidity == 0) || (r.Op == "imap_move" && r.DestinationValidity > 0))
}

// Require fresh, selectable exact names, and server-designated Trash for that
// user action. Do not infer Trash from display names or create missing folders.
func moveFolders(c *imapclient.Client, wire *moveWire, source, dest, mode string) bool {
	cmd := c.List("", "*", nil)
	finished := false
	defer func() {
		if !finished {
			_ = wire.Close()
			go func() { _ = cmd.Close() }()
		}
	}()
	seen := map[string]bool{}
	sourceOK, destOK := false, false
	for row := cmd.Next(); row != nil; row = cmd.Next() {
		if len(seen) >= folderLimit {
			return false
		}
		entry, ok := folderEntry(row)
		if !ok || seen[entry.Name] {
			return false
		}
		seen[entry.Name] = true
		if entry.Name == source {
			sourceOK = entry.Selectable
		}
		if entry.Name == dest {
			trash := false
			for _, a := range entry.Attributes {
				if a == `\Trash` {
					trash = true
				}
			}
			destOK = entry.Selectable && (mode != "trash" || trash)
		}
	}
	e := cmd.Close()
	finished = true
	return e == nil && sourceOK && destOK
}

func exactSingleUID(set imap.NumSet) (uint32, bool) {
	u, ok := set.(imap.UIDSet)
	if !ok || len(u) != 1 || u[0].Start == 0 || u[0].Start != u[0].Stop {
		return 0, false
	}
	return uint32(u[0].Start), true
}

func moveMessage(r Request, tlsConfig *tls.Config) Response {
	if !moveRequest(r) {
		return Response{Code: "invalid_request"}
	}
	if tlsConfig == nil {
		tlsConfig = &tls.Config{ServerName: r.Host, MinVersion: tls.VersionTLS12}
	}
	dialer := &net.Dialer{Timeout: 8 * time.Second}
	conn, e := tls.DialWithDialer(dialer, "tcp", net.JoinHostPort(r.Host, strconv.Itoa(r.Port)), tlsConfig)
	if e != nil {
		return Response{Code: "connection_or_auth"}
	}
	wire := &moveWire{Conn: conn}
	defer wire.Close()
	c := imapclient.New(wire, &imapclient.Options{})
	defer c.Close()
	if c.WaitGreeting() != nil || c.Login(r.Username, r.Password).Wait() != nil {
		return Response{Code: "connection_or_auth"}
	}
	caps, e := c.Capability().Wait()
	if e != nil || !exactCapabilities(caps) {
		return Response{Code: "move_unsupported"}
	}
	if !moveFolders(c, wire, r.Folder, r.Destination, r.MoveMode) {
		return Response{Code: "destination_unavailable"}
	}
	dest, e := c.Status(r.Destination, &imap.StatusOptions{UIDValidity: true}).Wait()
	if e != nil || dest == nil || folderIdentity(dest.Mailbox) != r.Destination || dest.UIDValidity == 0 || (r.Op == "imap_move" && dest.UIDValidity != r.DestinationValidity) {
		return Response{Code: "destination_changed"}
	}
	selected, e := c.Select(r.Folder, &imap.SelectOptions{ReadOnly: r.Op == "imap_move_preflight"}).Wait()
	if e != nil || selected == nil || selected.UIDValidity != r.Validity {
		return Response{Code: "stale_message"}
	}
	set := imap.UIDSetNum(imap.UID(r.UID))
	rows, e := c.Fetch(set, &imap.FetchOptions{UID: true, Flags: true}).Collect()
	if e != nil || len(rows) != 1 || uint32(rows[0].UID) != r.UID {
		return Response{Code: "stale_message"}
	}
	for _, flag := range rows[0].Flags {
		if flag == imap.FlagDeleted {
			return Response{Code: "stale_message"}
		}
	}
	result := &MoveResult{State: "ready", Folder: r.Folder, UID: r.UID, Validity: r.Validity, Destination: r.Destination, DestinationValidity: dest.UIDValidity, MoveMode: r.MoveMode}
	if r.Op == "imap_move_preflight" {
		return Response{OK: true, MoveResult: result}
	}
	// Fresh capability check immediately before arming, then a wire-level
	// fallback fence regardless of event timing inside the library itself.
	caps, e = c.Capability().Wait()
	if e != nil || !exactCapabilities(caps) {
		return Response{Code: "move_unsupported"}
	}
	wire.arm(r.UID)
	moved, e := c.Move(set, r.Destination).Wait()
	if !wire.wasAttempted() {
		return Response{Code: "move_not_attempted"}
	}
	// Once any UID MOVE could be on the wire, all malformed/lost replies
	// remain unknown, including a tagged NO which might hide a partial move.
	result.State = "unknown"
	if e != nil || moved == nil || moved.UIDValidity != dest.UIDValidity {
		return Response{OK: true, MoveResult: result}
	}
	source, sok := exactSingleUID(moved.SourceUIDs)
	target, tok := exactSingleUID(moved.DestUIDs)
	if !sok || !tok || source != r.UID {
		return Response{OK: true, MoveResult: result}
	}
	result.State = "moved"
	result.DestinationUID = target
	return Response{OK: true, MoveResult: result}
}
