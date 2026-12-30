package main

import (
	"bufio"
	"crypto/tls"
	"fmt"
	imap "github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapserver"
	"github.com/emersion/go-imap/v2/imapserver/imapmemserver"
	"io"
	"net"
	"strings"
	"testing"
	"time"
)

func moveFixture() Request {
	return Request{Protocol: 1, Op: "imap_move", Host: "127.0.0.1", Port: 993, Security: "tls", Username: "fictional", Password: "fictional", Folder: "INBOX", UID: 9, Validity: 77, Destination: "Trash", DestinationValidity: 88, MoveMode: "trash"}
}

func TestMoveWireRejectsLibraryFallback(t *testing.T) {
	for _, line := range []string{"A5 UID COPY 9 \"Trash\"\r\n", "A5 UID STORE 9 +FLAGS.SILENT (\\Deleted)\r\n", "A5 EXPUNGE\r\n", "A5 CLOSE\r\n", "A5 MOVE 9 \"Trash\"\r\n", "A5 UID MOVE 8 \"Trash\"\r\n", "A5 UID MOVE 9:10 \"Trash\"\r\n", "A5 UID MOVE 9 {5}\r\n", "A5 UID MOVE 9 \"Trash\"\r\nA6 UID EXPUNGE 9\r\n"} {
		a, b := net.Pipe()
		wire := &moveWire{Conn: a}
		wire.arm(9)
		if n, e := wire.Write([]byte(line)); n != 0 || e == nil || wire.wasAttempted() {
			t.Fatalf("blocked command emitted: %q", line)
		}
		data, _ := io.ReadAll(b)
		b.Close()
		if len(data) != 0 {
			t.Fatal("fallback reached fake peer")
		}
	}
	a, b := net.Pipe()
	wire := &moveWire{Conn: a}
	wire.arm(9)
	done := make(chan string, 1)
	go func() { raw, _ := io.ReadAll(b); done <- string(raw) }()
	line := "A5 UID MOVE 9 \"Folder &- \\\"quote\\\"\"\r\n"
	if n, e := wire.Write([]byte(line)); n != len(line) || e != nil || !wire.wasAttempted() {
		t.Fatal("single exact move denied")
	}
	if n, e := wire.Write([]byte("A6 UID MOVE 9 \"Folder\"\r\n")); n != 0 || e == nil {
		t.Fatal("second write accepted")
	}
	if observed := <-done; observed != line {
		t.Fatal("unexpected wire bytes")
	}
	b.Close()
}

func TestMoveInputAndCapabilityStrict(t *testing.T) {
	if cap := handle(Request{Protocol: 1, Op: "imap_move_capability"}); !cap.OK || cap.Code != "imap_uid_move_tls_v1" {
		t.Fatal(cap)
	}
	if cap := handle(Request{Protocol: 1, Op: "imap_move_capability", Host: "localhost"}); cap.OK {
		t.Fatal("nonempty capability allowed")
	}
	for _, change := range []func(*Request){func(r *Request) { r.Security = "starttls" }, func(r *Request) { r.Folder = "inbox" }, func(r *Request) { r.Destination = "INBOX" }, func(r *Request) { r.Destination = "X\r\nA003 DELETE INBOX" }, func(r *Request) { r.Destination = "X\u202eY" }, func(r *Request) { r.UID = 0 }, func(r *Request) { r.Validity = 0 }, func(r *Request) { r.DestinationValidity = 0 }, func(r *Request) { r.MoveMode = "delete" }, func(r *Request) { r.Recipient = "other@example.invalid" }} {
		r := moveFixture()
		change(&r)
		res := moveMessage(r, nil)
		if res.OK || res.Code != "invalid_request" {
			t.Fatal("invalid move input reached connection")
		}
	}
	for _, op := range []string{"imap_seen", "imap_list", "smtp_send", "hello"} {
		r := moveFixture()
		r.Op = op
		if res := handle(r); res.OK || res.Code != "invalid_request" {
			t.Fatal("move fields accepted by other operation")
		}
	}
}

type moveCase struct {
	name                     string
	srcValidity, dstValidity int
	caps, finalCaps, trash   bool
	mode, receipt, want      string
	preflight                bool
}

func TestMoveExactUIDLoopback(t *testing.T) {
	for _, tc := range []moveCase{
		{"ready preflight", 77, 88, true, true, true, "trash", "exact", "ready", true},
		{"moved", 77, 88, true, true, true, "trash", "exact", "moved", false},
		{"move folder", 77, 88, true, true, false, "move", "exact", "moved", false},
		{"source stale", 76, 88, true, true, true, "trash", "exact", "stale_message", false},
		{"destination stale", 77, 89, true, true, true, "trash", "exact", "destination_changed", false},
		{"no MOVE", 77, 88, false, false, true, "trash", "exact", "move_unsupported", false},
		{"capability changed", 77, 88, true, false, true, "trash", "exact", "move_unsupported", false},
		{"not Trash", 77, 88, true, true, false, "trash", "exact", "destination_unavailable", false},
		{"lost response", 77, 88, true, true, true, "trash", "lost", "unknown", false},
		{"wrong mapping", 77, 88, true, true, true, "trash", "wrong", "unknown", false},
		{"wrong destination validity", 77, 88, true, true, true, "trash", "wrongvalidity", "unknown", false},
		{"missing copyuid", 77, 88, true, true, true, "trash", "missing", "unknown", false},
		{"NO after command", 77, 88, true, true, true, "trash", "no", "unknown", false},
		{"COPYUID and EXPUNGE then tagged NO", 77, 88, true, true, true, "trash", "no_after_copy", "unknown", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			serverTLS, roots := tlsFixture(t)
			ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
			if e != nil {
				t.Fatal(e)
			}
			defer ln.Close()
			done := make(chan []string, 1)
			go func() {
				commands := []string{}
				defer func() { done <- commands }()
				conn, e := ln.Accept()
				if e != nil {
					return
				}
				defer conn.Close()
				_ = conn.SetDeadline(time.Now().Add(8 * time.Second))
				rd := bufio.NewReader(conn)
				say := func(x string) { fmt.Fprint(conn, x+"\r\n") }
				say("* OK fake IMAP")
				checked := 0
				for {
					line, e := rd.ReadString('\n')
					if e != nil {
						return
					}
					line = strings.TrimSuffix(line, "\r\n")
					tag, cmd, ok := strings.Cut(line, " ")
					if !ok {
						return
					}
					commands = append(commands, cmd)
					switch {
					case cmd == "CAPABILITY":
						checked++
						enable := tc.caps && (checked < 2 || tc.finalCaps)
						caps := "IMAP4rev1 UIDPLUS"
						if enable {
							caps += " MOVE"
						}
						say("* CAPABILITY " + caps)
						say(tag + " OK capability")
					case strings.HasPrefix(cmd, "LOGIN "):
						say(tag + " OK login")
					case strings.HasPrefix(cmd, "LIST "):
						say(`* LIST () "/" "INBOX"`)
						attrs := ""
						if tc.trash {
							attrs = `\Trash`
						}
						say(`* LIST (` + attrs + `) "/" "Trash"`)
						say(tag + " OK list")
					case strings.HasPrefix(cmd, "STATUS "):
						say(fmt.Sprintf(`* STATUS "Trash" (UIDVALIDITY %d)`, tc.dstValidity))
						say(tag + " OK status")
					case strings.HasPrefix(cmd, "SELECT "), strings.HasPrefix(cmd, "EXAMINE "):
						say("* FLAGS (\\Seen \\Deleted)")
						say("* 1 EXISTS")
						say(fmt.Sprintf("* OK [UIDVALIDITY %d] valid", tc.srcValidity))
						say("* OK [UIDNEXT 10] next")
						say(tag + " OK [READ-WRITE] selected")
					case strings.HasPrefix(cmd, "UID FETCH 9 "):
						say("* 1 FETCH (UID 9 FLAGS (\\Seen))")
						say(tag + " OK fetch")
					case strings.HasPrefix(cmd, "UID MOVE "):
						if tc.receipt == "lost" {
							return
						}
						if tc.receipt == "wrong" {
							say("* OK [COPYUID 88 8 44] copy")
						} else if tc.receipt == "wrongvalidity" {
							say("* OK [COPYUID 89 9 44] copy")
						} else if tc.receipt == "exact" || tc.receipt == "no_after_copy" {
							say("* OK [COPYUID 88 9 44] copy")
						}
						say("* 1 EXPUNGE")
						if tc.receipt == "no" || tc.receipt == "no_after_copy" {
							say(tag + " NO failed")
						} else {
							say(tag + " OK moved")
						}
					default:
						say(tag + " BAD unexpected")
						return
					}
				}
			}()
			req := moveFixture()
			req.Port = ln.Addr().(*net.TCPAddr).Port
			req.MoveMode = tc.mode
			if tc.preflight {
				req.Op = "imap_move_preflight"
				req.DestinationValidity = 0
			}
			result := moveMessage(req, roots)
			state := result.Code
			if result.MoveResult != nil {
				state = result.MoveResult.State
			}
			if state != tc.want {
				t.Fatalf("result %s, expected %s %#v", state, tc.want, result)
			}
			if state == "moved" && (result.MoveResult.DestinationUID != 44 || result.MoveResult.DestinationValidity != 88 || result.MoveResult.UID != 9) {
				t.Fatal("not exact receipt")
			}
			if state == "unknown" && result.MoveResult.DestinationUID != 0 {
				t.Fatal("uncertain mapping ordinal guessed")
			}
			select {
			case commands := <-done:
				moves := 0
				for _, cmd := range commands {
					if strings.HasPrefix(cmd, "UID MOVE ") {
						moves++
						if cmd != `UID MOVE 9 "Trash"` {
							t.Fatalf("wrong MOVE %q", cmd)
						}
					}
					for _, forbidden := range []string{"COPY", "STORE", "EXPUNGE", "CLOSE", "DELETE"} {
						if strings.HasPrefix(cmd, forbidden) || strings.HasPrefix(cmd, "UID "+forbidden) {
							t.Fatalf("fallback %q", cmd)
						}
					}
				}
				if (state == "moved" || state == "unknown") && moves != 1 {
					t.Fatal("expected exactly one mutation")
				}
				if state != "moved" && state != "unknown" && moves != 0 {
					t.Fatal("sent MOVE before validation")
				}
			case <-time.After(9 * time.Second):
				t.Fatal("fake IMAP timeout")
			}
		})
	}
}

func TestMoveExactUnicodeFolders(t *testing.T) {
	serverTLS, roots := tlsFixture(t)
	mem := imapmemserver.New()
	user := imapmemserver.NewUser("test", "fake-password")
	mem.AddUser(user)
	source := `Quelle/Grüße & "quote" \ slash`
	dest := `Ziel/Über & "quotes" \ slash`
	for _, folder := range []string{source, dest} {
		if e := user.Create(folder, nil); e != nil {
			t.Fatal(e)
		}
	}
	body := "From: fake@example.invalid\r\nTo: recipient@example.invalid\r\nSubject: Synthetic move\r\n\r\nFiktiv\r\n"
	if _, e := user.Append(source, strings.NewReader(body), &imap.AppendOptions{Time: time.Now()}); e != nil {
		t.Fatal(e)
	}
	server := imapserver.New(&imapserver.Options{NewSession: func(*imapserver.Conn) (imapserver.Session, *imapserver.GreetingData, error) {
		return mem.NewSession(), nil, nil
	}, Caps: imap.CapSet{imap.CapIMAP4rev1: {}, imap.CapUIDPlus: {}, imap.CapMove: {}}})
	ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
	if e != nil {
		t.Fatal(e)
	}
	defer server.Close()
	go server.Serve(ln)
	req := Request{Protocol: 1, Op: "imap_folder_list", Host: "127.0.0.1", Port: ln.Addr().(*net.TCPAddr).Port, Security: "tls", Username: "test", Password: "fake-password", Folder: source}
	before := inbox(req, roots)
	if !before.OK || len(before.Inbox.Messages) != 1 {
		t.Fatalf("source before %#v", before)
	}
	req.Op = "imap_move_preflight"
	req.UID = before.Inbox.Messages[0].UID
	req.Validity = before.Inbox.Validity
	req.Destination = dest
	req.MoveMode = "move"
	preview := moveMessage(req, roots)
	if !preview.OK || preview.MoveResult.State != "ready" {
		t.Fatalf("invalid preview %#v", preview)
	}
	req.Op = "imap_move"
	req.DestinationValidity = preview.MoveResult.DestinationValidity
	moved := moveMessage(req, roots)
	if !moved.OK || moved.MoveResult.State != "moved" {
		t.Fatalf("not moved %#v", moved)
	}
	listReq := Request{Protocol: 1, Op: "imap_folder_list", Host: req.Host, Port: req.Port, Security: req.Security, Username: req.Username, Password: req.Password, Folder: source}
	after := inbox(listReq, roots)
	if !after.OK || len(after.Inbox.Messages) != 0 {
		t.Fatal("source still populated")
	}
	listReq.Folder = dest
	after = inbox(listReq, roots)
	if !after.OK || len(after.Inbox.Messages) != 1 || after.Inbox.Messages[0].UID != moved.MoveResult.DestinationUID || after.Inbox.Messages[0].Seen {
		t.Fatal("destination mapping or flags incorrect")
	}
}

func TestMoveExplicitCapabilities(t *testing.T) {
	for _, caps := range []imap.CapSet{{imap.CapMove: {}}, {imap.CapUIDPlus: {}}, {imap.CapIMAP4rev2: {}}} {
		if exactCapabilities(caps) {
			t.Fatal("implicit capabilities allowed")
		}
	}
	if !exactCapabilities(imap.CapSet{imap.CapMove: {}, imap.CapUIDPlus: {}}) {
		t.Fatal("exact capabilities denied")
	}
}
