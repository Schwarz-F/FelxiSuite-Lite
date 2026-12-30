package main

import (
	"crypto/tls"
	"fmt"
	"net"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	imap "github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapserver"
)

// Only login, one fixed LIST and close are implemented: any SELECT, STATUS,
// FETCH, APPEND, STORE or mailbox mutation would hit a nil session method.
type folderFixture struct {
	imapserver.Session
	rows  []*imap.ListData
	calls *atomic.Int32
	fail  bool
}

func (f *folderFixture) Close() error                              { return nil }
func (f *folderFixture) Poll(*imapserver.UpdateWriter, bool) error { return nil }
func (f *folderFixture) Login(user, pass string) error {
	if user != "test" || pass != "fake-password" {
		return imapserver.ErrAuthFailed
	}
	return nil
}
func (f *folderFixture) List(w *imapserver.ListWriter, ref string, patterns []string, opts *imap.ListOptions) error {
	f.calls.Add(1)
	if ref != "" || !reflect.DeepEqual(patterns, []string{"*"}) || opts == nil || *opts != (imap.ListOptions{}) {
		return fmt.Errorf("unexpected LIST parameters")
	}
	for _, row := range f.rows {
		if err := w.WriteList(row); err != nil {
			return err
		}
	}
	if f.fail {
		return fmt.Errorf("synthetic LIST error")
	}
	return nil
}
func folderServer(t *testing.T, rows []*imap.ListData, fail bool) (Request, *tls.Config, *atomic.Int32) {
	t.Helper()
	serverTLS, clientTLS := tlsFixture(t)
	calls := &atomic.Int32{}
	server := imapserver.New(&imapserver.Options{NewSession: func(*imapserver.Conn) (imapserver.Session, *imapserver.GreetingData, error) {
		return &folderFixture{rows: rows, calls: calls, fail: fail}, nil, nil
	}, Caps: imap.CapSet{imap.CapIMAP4rev1: {}}})
	ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { server.Close() })
	go server.Serve(ln)
	return Request{Protocol: 1, Op: "imap_folders", Host: "127.0.0.1", Port: ln.Addr().(*net.TCPAddr).Port, Security: "tls", Username: "test", Password: "fake-password"}, clientTLS, calls
}
func TestFolderDiscoveryReadOnlyTLS(t *testing.T) {
	req, roots, calls := folderServer(t, []*imap.ListData{
		{Mailbox: "Reisen/Grüße & 2026", Delim: '/', Attrs: []imap.MailboxAttr{imap.MailboxAttrArchive}},
		{Mailbox: "inbox", Delim: '/'},
		{Mailbox: "Container", Delim: '/', Attrs: []imap.MailboxAttr{imap.MailboxAttrNoSelect, imap.MailboxAttrHasChildren}},
		{Mailbox: "Flat", Attrs: []imap.MailboxAttr{imap.MailboxAttrSent}},
		{Mailbox: "Reisen/Case", Delim: '/'}, {Mailbox: "Reisen/case", Delim: '/'},
	}, false)
	if cap := handle(Request{Protocol: 1, Op: "imap_folders_capability"}); !cap.OK || cap.Code != "imap_folders_readonly" {
		t.Fatal(cap)
	}
	answer := discoverFolders(req, roots)
	if !answer.OK || answer.Folders == nil || len(answer.Folders.Items) != 6 || calls.Load() != 1 {
		t.Fatalf("bad response %#v", answer)
	}
	byName := map[string]FolderEntry{}
	for _, row := range answer.Folders.Items {
		byName[row.Name] = row
	}
	if answer.Folders.Items[0].Name != "INBOX" || !byName["INBOX"].Selectable || byName["Container"].Selectable || byName["Flat"].Delimiter != nil || !reflect.DeepEqual(byName["Reisen/Grüße & 2026"].Attributes, []string{`\Archive`}) || *byName["Reisen/Grüße & 2026"].Delimiter != "/" {
		t.Fatal(answer.Folders.Items)
	}
	if result := discoverFolders(req, nil); result.OK || calls.Load() != 1 {
		t.Fatal("Untrusted TLS accepted")
	}
	req.Password = "wrong"
	if discoverFolders(req, roots).OK || calls.Load() != 1 {
		t.Fatal("Bad auth accepted")
	}
	req.Password = "fake-password"
	for _, bad := range []Request{{Op: "imap_folders", Seen: new(bool)}, {Op: "imap_folders", UID: 1}, {Op: "imap_folders", Validity: 1}, {Op: "imap_folders", Raw: "x"}, {Op: "imap_folders", Recipient: "x"}} {
		copy := req
		copy.Seen = bad.Seen
		copy.UID = bad.UID
		copy.Validity = bad.Validity
		copy.Raw = bad.Raw
		copy.Recipient = bad.Recipient
		if discoverFolders(copy, roots).OK {
			t.Fatal("Invalid request accepted")
		}
	}
	req.Security = "none"
	if discoverFolders(req, roots).OK || calls.Load() != 1 {
		t.Fatal("Plaintext accepted")
	}
	req.Op = "imap_create"
	if handle(req).OK {
		t.Fatal("Mutation exposed")
	}
}
func TestFolderDiscoveryLimitsAndFailures(t *testing.T) {
	rows := []*imap.ListData{}
	for i := 0; i < folderLimit+100; i++ {
		rows = append(rows, &imap.ListData{Mailbox: fmt.Sprintf("F%04d", i), Delim: '/'})
	}
	for _, tc := range []struct {
		name string
		rows []*imap.ListData
		fail bool
		code string
	}{
		{"limit", rows, false, "folder_limit"},
		{"duplicate", []*imap.ListData{{Mailbox: "INBOX"}, {Mailbox: "inbox"}}, false, "invalid_folders"},
		{"partial-failure", []*imap.ListData{{Mailbox: "valid"}}, true, "folders_unavailable"},
		{"overlong", []*imap.ListData{{Mailbox: strings.Repeat("x", folderNameLimit+1)}}, false, "invalid_folders"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			req, roots, _ := folderServer(t, tc.rows, tc.fail)
			done := make(chan Response, 1)
			go func() { done <- discoverFolders(req, roots) }()
			select {
			case r := <-done:
				if r.OK || r.Folders != nil || r.Code != tc.code {
					t.Fatal(r)
				}
			case <-time.After(5 * time.Second):
				t.Fatal("LIST did not terminate")
			}
		})
	}
}
func TestFolderMetadataRejectsUnsafeIdentity(t *testing.T) {
	for _, row := range []*imap.ListData{{Mailbox: "\n"}, {Mailbox: "A\u202eB"}, {Mailbox: "A", Delim: '\r'}, {Mailbox: "A", Attrs: []imap.MailboxAttr{imap.MailboxAttrMarked, imap.MailboxAttrUnmarked}}, {Mailbox: "A", Attrs: []imap.MailboxAttr{imap.MailboxAttrHasChildren, imap.MailboxAttrHasNoChildren}}} {
		if _, ok := folderEntry(row); ok {
			t.Fatalf("accepted %#v", row)
		}
	}
	row, ok := folderEntry(&imap.ListData{Mailbox: "Folder", Attrs: []imap.MailboxAttr{imap.MailboxAttrRemote, `\Unknown`}})
	if !ok || row.Selectable || !reflect.DeepEqual(row.Attributes, []string{`\Remote`}) {
		t.Fatal(row)
	}
}
