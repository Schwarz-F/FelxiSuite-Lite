package main

import (
	"bufio"
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"net"
	"net/mail"
	"strconv"
	"strings"
	"testing"
	"time"

	imap "github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapserver"
	"github.com/emersion/go-imap/v2/imapserver/imapmemserver"
	ai "github.com/hkdb/aerion/internal/imap"
	as "github.com/hkdb/aerion/internal/smtp"
)

func testTLS(t *testing.T) (*tls.Config, *tls.Config) {
	t.Helper()
	key, e := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if e != nil {
		t.Fatal(e)
	}
	tmpl := x509.Certificate{SerialNumber: big.NewInt(1), NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), IPAddresses: []net.IP{net.ParseIP("127.0.0.1")}, KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, IsCA: true, BasicConstraintsValid: true}
	der, e := x509.CreateCertificate(rand.Reader, &tmpl, &tmpl, &key.PublicKey, key)
	if e != nil {
		t.Fatal(e)
	}
	cert, e := x509.ParseCertificate(der)
	if e != nil {
		t.Fatal(e)
	}
	pool := x509.NewCertPool()
	pool.AddCert(cert)
	return &tls.Config{Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}}}, &tls.Config{RootCAs: pool, ServerName: "127.0.0.1"}
}
func exampleAccount() Account {
	return Account{ID: "test", Key: strings.Repeat("a", 64), Address: "sender@example.invalid", Name: "Sortware Test", Username: "test", IMAPHost: "127.0.0.1", IMAPPort: 993, IMAPSecurity: "tls", SMTPHost: "127.0.0.1", SMTPPort: 465, SMTPSecurity: "tls", Auth: "password"}
}
func fixtureMessage(t *testing.T) ([]byte, []string) {
	t.Helper()
	a := exampleAccount()
	r := Request{Protocol: 1, Op: "compose", Account: a, Message: as.ComposeMessage{From: as.Address{Address: a.Address}, To: []as.Address{{Address: "receiver@example.invalid"}}, Bcc: []as.Address{{Address: "blind@example.invalid"}}, Subject: "Fiktive Nachricht", TextBody: "Nur Testdaten", Attachments: []as.Attachment{{Filename: "test.txt", ContentType: "text/plain", Content: []byte("FIKTIV")}}}}
	answer := handle(r)
	if !answer.OK {
		t.Fatal(answer.Code)
	}
	data := answer.Data.(map[string]any)
	raw, e := base64.StdEncoding.DecodeString(data["raw"].(string))
	if e != nil {
		t.Fatal(e)
	}
	m, e := mail.ReadMessage(bytes.NewReader(raw))
	if e != nil || m.Header.Get("Bcc") != "" || m.Header.Get("Message-ID") == "" {
		t.Fatalf("invalid MIME headers %v", e)
	}
	return raw, data["recipients"].([]string)
}

func TestProtocolAndCredentialProtection(t *testing.T) {
	if !handle(Request{Protocol: 1, Op: "hello"}).OK {
		t.Fatal("handshake")
	}
	if handle(Request{Protocol: 2, Op: "hello"}).OK {
		t.Fatal("must not accept wrong protocol")
	}
	a := exampleAccount()
	a.IMAPSecurity = "none"
	if handle(Request{Protocol: 1, Op: "list", Account: a}).OK {
		t.Fatal("plaintext accepted")
	}
	r := Request{Protocol: 1, Op: "compose", Account: exampleAccount(), Message: as.ComposeMessage{From: as.Address{Address: "other@example.invalid"}, To: []as.Address{{Address: "receiver@example.invalid"}}, Subject: "Test"}}
	if handle(r).OK {
		t.Fatal("wrong sender accepted")
	}
	raw, _ := fixtureMessage(t)
	// Composer does not contact the vault or network. Raw RFC822 has no Bcc.
	if !bytes.Contains(raw, []byte("test.txt")) {
		t.Fatal("missing attachment")
	}
	if _, e := json.Marshal(handle(Request{Protocol: 1, Op: "hello"})); e != nil {
		t.Fatal(e)
	}
}

func TestRealAerionIMAPTLS(t *testing.T) {
	serverTLS, clientTLS := testTLS(t)
	mem := imapmemserver.New()
	user := imapmemserver.NewUser("test", "fake-password")
	mem.AddUser(user)
	if e := user.Create("INBOX", nil); e != nil && !strings.Contains(strings.ToLower(e.Error()), "exist") {
		t.Fatal(e)
	}
	if e := user.Create("Archive", nil); e != nil {
		t.Fatal(e)
	}
	server := imapserver.New(&imapserver.Options{NewSession: func(*imapserver.Conn) (imapserver.Session, *imapserver.GreetingData, error) {
		return mem.NewSession(), nil, nil
	},
		Caps: imap.CapSet{imap.CapIMAP4rev1: {}, imap.CapUIDPlus: {}, imap.CapMove: {}}})
	ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
	if e != nil {
		t.Fatal(e)
	}
	defer server.Close()
	go server.Serve(ln)
	cfg := ai.DefaultConfig()
	cfg.Host = "127.0.0.1"
	cfg.Port = ln.Addr().(*net.TCPAddr).Port
	cfg.Security = ai.SecurityTLS
	cfg.Username = "test"
	cfg.Password = "fake-password"
	cfg.TLSConfig = clientTLS
	cfg.ReadTimeout = 5 * time.Second
	c := ai.NewClient(cfg)
	if e = c.Connect(); e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	if e = c.Login(); e != nil {
		t.Fatal(e)
	}
	raw, _ := fixtureMessage(t)
	uid, e := c.AppendMessage("INBOX", nil, time.Now(), raw)
	if e != nil {
		t.Fatal(e)
	}
	ls, e := c.ListMailboxes()
	if e != nil || len(ls) < 2 {
		t.Fatalf("list %v %d", e, len(ls))
	}
	resp := headerList(c, Request{Folder: "INBOX", Query: "Fiktive", SearchField: "SUBJECT"})
	if !resp.OK {
		t.Fatalf("headers %s", resp.Code)
	}
	data := resp.Data.(map[string]any)
	rows := data["messages"].([]Header)
	if len(rows) != 1 || rows[0].Seen || !rows[0].Attach || rows[0].UID != uint32(uid) {
		t.Fatalf("unexpected headers %#v", rows)
	}
	validity := data["validity"].(uint32)
	got := rawMessage(c, Request{Folder: "INBOX", UID: uint32(uid), Validity: validity})
	if !got.OK {
		t.Fatalf("raw %s", got.Code)
	}
	decoded, _ := base64.StdEncoding.DecodeString(got.Data.(map[string]any)["raw"].(string))
	if !bytes.Equal(decoded, raw) {
		t.Fatal("BODY.PEEK bytes differ")
	}
	data = headerList(c, Request{Folder: "INBOX"}).Data.(map[string]any)
	if data["messages"].([]Header)[0].Seen {
		t.Fatal("PEEK changed read flag")
	}
	if selectUID(c, Request{Folder: "INBOX", UID: uint32(uid), Validity: validity + 1}, false) == nil {
		t.Fatal("stale UID accepted")
	}
	if selectUID(c, Request{Folder: "INBOX", UID: uint32(uid), Validity: validity}, false) != nil {
		t.Fatal("select")
	}
	if e = c.AddMessageFlags([]imap.UID{uid}, []imap.Flag{imap.FlagFlagged}); e != nil {
		t.Fatal(e)
	}
	d := headerList(c, Request{Folder: "INBOX"}).Data.(map[string]any)
	if !d["messages"].([]Header)[0].Flagged {
		t.Fatal("flag not persisted")
	}
	if selectUID(c, Request{Folder: "INBOX", UID: uint32(uid), Validity: validity}, false) != nil {
		t.Fatal("select")
	}
	var set imap.UIDSet
	set.AddNum(uid)
	if _, e = c.RawClient().Move(set, "Archive").Wait(); e != nil {
		t.Fatal(e)
	}
	if len(headerList(c, Request{Folder: "Archive"}).Data.(map[string]any)["messages"].([]Header)) != 1 {
		t.Fatal("move missing")
	}
	if e = user.Create("Trash", nil); e != nil {
		t.Fatal(e)
	}
	ar := headerList(c, Request{Folder: "Archive"}).Data.(map[string]any)
	auid := ar["messages"].([]Header)[0].UID
	av := ar["validity"].(uint32)
	if selectUID(c, Request{Folder: "Archive", UID: auid + 100, Validity: av}, false) == nil {
		t.Fatal("missing UID accepted")
	}
	if !copyOrDelete(c, Request{Op: "copy", Folder: "Archive", Destination: "Trash", UID: auid, Validity: av}).OK {
		t.Fatal("copy failed")
	}
	other, e := c.AppendMessage("Trash", []imap.Flag{imap.FlagDeleted}, time.Now(), raw)
	if e != nil {
		t.Fatal(e)
	}
	tr := headerList(c, Request{Folder: "Trash"}).Data.(map[string]any)
	tv := tr["validity"].(uint32)
	var target uint32
	for _, r := range tr["messages"].([]Header) {
		if r.UID != uint32(other) {
			target = r.UID
		}
	}
	if target == 0 {
		t.Fatal("copy missing")
	}
	if copyOrDelete(c, Request{Op: "delete_trash", Folder: "Archive", UID: auid, Validity: av}).OK {
		t.Fatal("delete outside trash")
	}
	if !copyOrDelete(c, Request{Op: "delete_trash", Folder: "Trash", UID: target, Validity: tv}).OK {
		t.Fatal("targeted delete failed")
	}
	if !rawMessage(c, Request{Folder: "Trash", UID: uint32(other), Validity: tv}).OK {
		t.Fatal("unrelated deleted message incorrectly expunged")
	}
}

func TestRealAerionSMTPTLS(t *testing.T) {
	serverTLS, clientTLS := testTLS(t)
	ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
	if e != nil {
		t.Fatal(e)
	}
	defer ln.Close()
	raw, rcpts := fixtureMessage(t)
	captured := make(chan string, 1)
	go func() {
		conn, e := ln.Accept()
		if e != nil {
			return
		}
		defer conn.Close()
		conn.SetDeadline(time.Now().Add(10 * time.Second))
		r := bufio.NewReader(conn)
		w := bufio.NewWriter(conn)
		say := func(s string) { fmt.Fprint(w, s+"\r\n"); w.Flush() }
		say("220 localhost ESMTP")
		var envelope []string
		for {
			line, e := r.ReadString('\n')
			if e != nil {
				return
			}
			line = strings.TrimSpace(line)
			upper := strings.ToUpper(line)
			switch {
			case strings.HasPrefix(upper, "EHLO"):
				say("250-localhost\r\n250 AUTH PLAIN")
			case strings.HasPrefix(upper, "AUTH PLAIN"):
				say("235 2.7.0 ok")
			case strings.HasPrefix(upper, "MAIL FROM:"):
				envelope = append(envelope, line)
				say("250 ok")
			case strings.HasPrefix(upper, "RCPT TO:"):
				envelope = append(envelope, line)
				say("250 ok")
			case upper == "DATA":
				say("354 end with dot")
				var msg strings.Builder
				for {
					l, e := r.ReadString('\n')
					if e != nil {
						return
					}
					if l == ".\r\n" {
						break
					}
					msg.WriteString(l)
				}
				captured <- strings.Join(envelope, "\n") + "\n" + msg.String()
				say("250 accepted")
			case upper == "QUIT":
				say("221 bye")
				return
			default:
				say("250 ok")
			}
		}
	}()
	_, port, _ := net.SplitHostPort(ln.Addr().String())
	n, _ := strconv.Atoi(port)
	cfg := as.DefaultConfig()
	cfg.Host = "127.0.0.1"
	cfg.Port = n
	cfg.Security = as.SecurityTLS
	cfg.Username = "test"
	cfg.Password = "fake-password"
	cfg.TLSConfig = clientTLS
	cfg.ReadTimeout = 5 * time.Second
	c := as.NewClient(cfg)
	if e = c.Connect(); e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	if e = c.Login(); e != nil {
		t.Fatal(e)
	}
	if e = c.SendMail("sender@example.invalid", rcpts, raw); e != nil {
		t.Fatal(e)
	}
	select {
	case data := <-captured:
		if !strings.Contains(data, "RCPT TO:<blind@example.invalid>") || strings.Contains(data, "\r\nBcc:") {
			t.Fatal("BCC mismatch")
		}
		if !strings.Contains(data, "test.txt") {
			t.Fatal("attachment missing")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("mail not received")
	}
	_ = io.Discard
}
