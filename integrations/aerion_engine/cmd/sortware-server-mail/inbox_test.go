package main

import (
	"crypto/tls"
	"encoding/base64"
	"fmt"
	"net"
	"strings"
	"testing"
	"time"

	imap "github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapserver"
	"github.com/emersion/go-imap/v2/imapserver/imapmemserver"
	ai "github.com/hkdb/aerion/internal/imap"
)

func TestCentralInboxReadOnly(t *testing.T) {
	serverTLS, clientTLS := tlsFixture(t)
	mem := imapmemserver.New()
	user := imapmemserver.NewUser("test", "fake-password")
	mem.AddUser(user)
	if e := user.Create("INBOX", nil); e != nil && !strings.Contains(strings.ToLower(e.Error()), "exist") {
		t.Fatal(e)
	}
	server := imapserver.New(&imapserver.Options{NewSession: func(*imapserver.Conn) (imapserver.Session, *imapserver.GreetingData, error) {
		return mem.NewSession(), nil, nil
	},
		Caps: imap.CapSet{imap.CapIMAP4rev1: {}, imap.CapUIDPlus: {}}})
	ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
	if e != nil {
		t.Fatal(e)
	}
	defer server.Close()
	go server.Serve(ln)
	port := ln.Addr().(*net.TCPAddr).Port
	cfg := ai.DefaultConfig()
	cfg.Host = "127.0.0.1"
	cfg.Port = port
	cfg.Security = ai.SecurityTLS
	cfg.Username = "test"
	cfg.Password = "fake-password"
	cfg.TLSConfig = clientTLS
	c := ai.NewClient(cfg)
	if e = c.Connect(); e != nil {
		t.Fatal(e)
	}
	if e = c.Login(); e != nil {
		t.Fatal(e)
	}
	var raw []byte
	for i := 1; i <= 53; i++ {
		raw = []byte(fmt.Sprintf("From: Sender <fake@example.invalid>\r\nTo: recipient@example.invalid\r\nSubject: Synthetic %d\r\nDate: Fri, 25 Dec 2026 20:00:00 +0000\r\n\r\nSynthetic body\r\n", i))
		// The in-memory test server advertises permanent system flags only
		// when at least one message already uses them.
		var flags []imap.Flag
		if i == 1 {
			flags = []imap.Flag{imap.FlagSeen}
		}
		if i == 53 {
			flags = []imap.Flag{imap.FlagFlagged}
		}
		if _, e = c.AppendMessage("INBOX", flags, time.Now(), raw); e != nil {
			t.Fatal(e)
		}
	}
	c.Close()
	req := Request{Protocol: 1, Op: "imap_list", Host: "127.0.0.1", Port: port, Security: "tls", Username: "test", Password: "fake-password"}
	result := inbox(req, clientTLS)
	if !result.OK || result.Inbox.Total != 53 || len(result.Inbox.Messages) != 50 {
		t.Fatalf("bad list %#v", result)
	}
	top := result.Inbox.Messages[0]
	if top.Subject != "Synthetic 53" || top.Seen {
		t.Fatal("header or seen mismatch")
	}
	req.Op = "imap_read"
	req.UID = top.UID
	req.Validity = result.Inbox.Validity
	read := inbox(req, clientTLS)
	if !read.OK {
		t.Fatalf("read failed %#v", read)
	}
	got, e := base64.StdEncoding.DecodeString(read.Message.Raw)
	if e != nil || string(got) != string(raw) {
		t.Fatal("body bytes changed")
	}
	req.Validity++
	if stale := inbox(req, clientTLS); stale.OK || stale.Code != "stale_message" {
		t.Fatal("wrong UIDVALIDITY accepted")
	}
	req.Validity = 0
	req.UID = 0
	req.Op = "imap_list"
	result = inbox(req, clientTLS)
	if !result.OK || result.Inbox.Messages[0].Seen {
		t.Fatal("BODY.PEEK changed seen")
	}
	// The only writable command is a bounded idempotent Seen assignment.
	listReq := req
	seen := true
	req.Op = "imap_seen"
	req.UID = top.UID
	req.Validity = result.Inbox.Validity + 1
	req.Seen = &seen
	if got := inbox(req, clientTLS); got.OK || got.Code != "stale_message" {
		t.Fatal("wrong validity mutation accepted")
	}
	if inbox(listReq, clientTLS).Inbox.Messages[0].Seen {
		t.Fatal("wrong validity changed Seen")
	}
	req.Validity = result.Inbox.Validity
	for i := 0; i < 2; i++ {
		if got := inbox(req, clientTLS); !got.OK || got.SeenResult == nil || !got.SeenResult.Seen || got.SeenResult.UID != req.UID {
			t.Fatalf("Seen change not confirmed %#v", got)
		}
	}
	after := inbox(listReq, clientTLS)
	if !after.Inbox.Messages[0].Seen || after.Inbox.Messages[1].Seen || after.Inbox.Total != 53 {
		t.Fatal("incorrect Seen flags or unexpected removal")
	}
	seen = false
	if got := inbox(req, clientTLS); !got.OK || got.SeenResult == nil || got.SeenResult.Seen {
		t.Fatalf("Unread not confirmed %#v", got)
	}
	if inbox(listReq, clientTLS).Inbox.Messages[0].Seen {
		t.Fatal("Unread change absent")
	}
	check := ai.NewClient(cfg)
	if e = check.Connect(); e != nil {
		t.Fatal(e)
	}
	defer check.Close()
	if e = check.Login(); e != nil {
		t.Fatal(e)
	}
	if _, e = check.RawClient().Select("INBOX", &imap.SelectOptions{ReadOnly: true}).Wait(); e != nil {
		t.Fatal(e)
	}
	var uidset imap.UIDSet
	uidset.AddNum(imap.UID(top.UID))
	flags, e := check.RawClient().Fetch(uidset, &imap.FetchOptions{UID: true, Flags: true}).Collect()
	if e != nil || len(flags) != 1 {
		t.Fatal("Unable to verify preserved flags")
	}
	flagged := false
	for _, f := range flags[0].Flags {
		if f == imap.FlagFlagged {
			flagged = true
		}
	}
	if !flagged {
		t.Fatal("Seen mutator removed unrelated Flagged flag")
	}
	req.Seen = nil
	if inbox(req, clientTLS).OK {
		t.Fatal("missing explicit flag accepted")
	}
	req = listReq
	req.Security = "none"
	if inbox(req, clientTLS).OK {
		t.Fatal("plaintext accepted")
	}
	req.Security = "tls"
	req.Op = "imap_delete"
	if handle(req).OK {
		t.Fatal("mutating command accepted")
	}
}
