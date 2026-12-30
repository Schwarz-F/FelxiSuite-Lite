package main

import (
	"crypto/tls"
	"fmt"
	imap "github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapserver"
	"github.com/emersion/go-imap/v2/imapserver/imapmemserver"
	"net"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestHistoryUIDWindowReadOnly(t *testing.T) {
	serverTLS, roots := tlsFixture(t)
	mem := imapmemserver.New()
	user := imapmemserver.NewUser("test", "fake-password")
	mem.AddUser(user)
	folder := "Historie/Belege"
	if e := user.Create(folder, nil); e != nil {
		t.Fatal(e)
	}
	for i := 1; i <= 125; i++ {
		to := "ordinary@example.invalid"
		if i == 10 {
			to = "old-target@example.invalid"
		}
		raw := fmt.Sprintf("From: fake@example.invalid\r\nTo: %s\r\nSubject: Synthetic %d\r\n\r\nSynthetic body\r\n", to, i)
		if _, e := user.Append(folder, strings.NewReader(raw), &imap.AppendOptions{Time: time.Now()}); e != nil {
			t.Fatal(e)
		}
	}
	var selects, bodies, stores atomic.Int32
	server := imapserver.New(&imapserver.Options{NewSession: func(*imapserver.Conn) (imapserver.Session, *imapserver.GreetingData, error) {
		return &browseAudit{Session: mem.NewSession(), expected: folder, selects: &selects, bodies: &bodies, stores: &stores}, nil, nil
	}, Caps: imap.CapSet{imap.CapIMAP4rev1: {}, imap.CapUIDPlus: {}}})
	ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
	if e != nil {
		t.Fatal(e)
	}
	defer server.Close()
	go server.Serve(ln)
	req := Request{Protocol: 1, Op: "imap_history_page", Host: "127.0.0.1", Port: ln.Addr().(*net.TCPAddr).Port, Security: "tls", Username: "test", Password: "fake-password", Folder: folder}
	if cap := handle(Request{Protocol: 1, Op: "imap_history_capability"}); !cap.OK || cap.Code != "imap_history_uid_window_v1" {
		t.Fatal(cap)
	}
	first := historyPage(req, roots)
	if !first.OK || len(first.History.Messages) != 50 || first.History.Messages[0].UID != 125 || first.History.NextBefore != 76 {
		t.Fatalf("first %#v", first)
	}
	req.BeforeUID = first.History.NextBefore
	req.Validity = first.History.Validity
	second := historyPage(req, roots)
	if !second.OK || len(second.History.Messages) != 50 || second.History.Messages[0].UID != 75 || second.History.NextBefore != 26 {
		t.Fatalf("second %#v", second)
	}
	req.BeforeUID = second.History.NextBefore
	third := historyPage(req, roots)
	if !third.OK || len(third.History.Messages) != 25 || third.History.Messages[0].UID != 25 || third.History.NextBefore != 0 {
		t.Fatalf("third %#v", third)
	}
	req.Query = "old-target"
	req.Validity = 0
	req.BeforeUID = 0
	hit := historyPage(req, roots)
	if !hit.OK || len(hit.History.Messages) != 1 || hit.History.Messages[0].UID != 10 || hit.History.NextBefore != 0 {
		t.Fatalf("search %#v", hit)
	}
	req.Query = "not-existing"
	empty := historyPage(req, roots)
	if !empty.OK || len(empty.History.Messages) != 0 {
		t.Fatalf("empty %#v", empty)
	}
	req.Query = ""
	req.Validity = first.History.Validity + 1
	req.BeforeUID = 76
	if stale := historyPage(req, roots); stale.OK || stale.Code != "stale_message" {
		t.Fatal(stale)
	}
	if bodies.Load() != 0 || stores.Load() != 0 || selects.Load() != 6 {
		t.Fatal(bodies.Load(), stores.Load(), selects.Load())
	}
	req.Query = "x\r\nBAD"
	if historyPage(req, roots).OK || selects.Load() != 6 {
		t.Fatal("unsafe query reached provider")
	}
	old := req
	old.Op = "imap_folder_list"
	if handle(old).OK {
		t.Fatal("legacy operation accepted new query/cursor")
	}
	// Reject dynamic or out-of-window ranges before any expansion.
	for _, set := range []imap.UIDSet{{{Start: 1, Stop: 4294967295}}, {{Start: 0, Stop: 0}}, {{Start: 2, Stop: 1}}} {
		if _, ok := boundedSearchUIDs(&imap.SearchData{All: set}, 1, 125); ok {
			t.Fatal("invalid search set")
		}
	}
}
