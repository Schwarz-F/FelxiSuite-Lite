package main

import (
	"bufio"
	"crypto/tls"
	"encoding/base64"
	"fmt"
	"net"
	"strings"
	"testing"
	"time"
)

func multiFixture() (Request, string) {
	raw := "From: Demo <sender@example.invalid>\r\nTo: to1@example.invalid, to2@example.invalid\r\nCc: cc@example.invalid\r\nSubject: Synthetic\r\nMessage-ID: <test@example.invalid>\r\nDate: Fri, 25 Dec 2026 20:00:00 +0000\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=test\r\n\r\n--test\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nFiktiv\r\n--test--\r\n"
	return Request{Protocol: 1, Op: "smtp_send_multi", Host: "127.0.0.1", Port: 465, Security: "tls", Username: "demo", Password: "fake-password", Sender: "sender@example.invalid", To: []string{"to1@example.invalid", "to2@example.invalid"}, Cc: []string{"cc@example.invalid"}, Bcc: []string{"private@example.invalid"}, Raw: base64.StdEncoding.EncodeToString([]byte(raw))}, raw
}

func TestMultiStrictVisibilityAndEnvelope(t *testing.T) {
	r, raw := multiFixture()
	content, recipients, ok := validatedMultiMessage(r)
	if !ok || string(content) != raw || strings.Join(recipients, ",") != "to1@example.invalid,to2@example.invalid,cc@example.invalid,private@example.invalid" || strings.Contains(raw, "private@example.invalid") {
		t.Fatal("invalid envelope projection")
	}
	if got := handle(Request{Protocol: 1, Op: "send_multi_capability"}); !got.OK || got.Code != "smtp_send_multi" {
		t.Fatal("missing capability")
	}
	for _, change := range []func(*Request){
		func(r *Request) { r.Bcc = nil }, func(r *Request) { r.Recipient = "other@example.invalid" },
		func(r *Request) { r.To = []string{"to2@example.invalid", "to1@example.invalid"} },
		func(r *Request) { r.Cc = []string{"other@example.invalid"} },
		func(r *Request) { r.Bcc = []string{"TO1@example.invalid"} },
		func(r *Request) { r.Bcc = make([]string, 51) },
		func(r *Request) {
			r.Raw = base64.StdEncoding.EncodeToString([]byte(strings.Replace(raw, "Subject:", "Bcc: private@example.invalid\r\nSubject:", 1)))
		},
		func(r *Request) {
			r.Raw = base64.StdEncoding.EncodeToString([]byte(strings.Replace(raw, "Subject:", "X-Private-Bcc: private@example.invalid\r\nSubject:", 1)))
		},
		func(r *Request) {
			r.Raw = base64.StdEncoding.EncodeToString([]byte(strings.Replace(raw, "text/plain", "text/html", 1)))
		},
		func(r *Request) {
			r.Raw = base64.StdEncoding.EncodeToString([]byte(strings.Replace(raw, "--test--", "--test\r\nContent-Type: text/plain\r\n\r\nExtra\r\n--test--", 1)))
		},
	} {
		r, _ := multiFixture()
		change(&r)
		if got := sendMulti(r, nil); got.OK || got.Code != "invalid_message" {
			t.Fatal("invalid message did not fail before connection")
		}
	}
	only, raw := multiFixture()
	only.To = []string{}
	only.Cc = []string{}
	only.Raw = base64.StdEncoding.EncodeToString([]byte(strings.Replace(strings.Replace(raw, "To: to1@example.invalid, to2@example.invalid\r\n", "", 1), "Cc: cc@example.invalid\r\n", "", 1)))
	if _, recipients, ok := validatedMultiMessage(only); !ok || len(recipients) != 1 || recipients[0] != "private@example.invalid" {
		t.Fatal("Bcc-only projection invalid")
	}
	r, _ = multiFixture()
	r.Op = "smtp_send"
	if got := handle(r); got.OK || got.Code != "invalid_request" {
		t.Fatal("legacy operation accepted new envelope")
	}
}

func TestMultiAllRCPTBeforeDATA(t *testing.T) {
	testAllRCPTBeforeDATA(t, multiFixture, sendMulti)
}

func testAllRCPTBeforeDATA(t *testing.T, fixture func() (Request, string), transmit func(Request, *tls.Config) Response) {
	for _, tc := range []struct {
		name, want  string
		reject      int
		lose, trust bool
	}{
		{"accepted all", "accepted", 0, false, true}, {"second RCPT rejected", "not_sent", 2, false, true}, {"hidden RCPT rejected", "not_sent", 4, false, true}, {"lost response after DATA", "unknown", 0, true, true}, {"wrong certificate", "not_sent", 0, false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			serverTLS, clientTLS := tlsFixture(t)
			if !tc.trust {
				clientTLS = &tls.Config{ServerName: "127.0.0.1", MinVersion: tls.VersionTLS12}
			}
			ln, err := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
			if err != nil {
				t.Fatal(err)
			}
			defer ln.Close()
			type observed struct {
				rcpts []string
				data  bool
				raw   string
				reset bool
			}
			done := make(chan observed, 1)
			go func() {
				o := observed{}
				defer func() { done <- o }()
				conn, err := ln.Accept()
				if err != nil {
					return
				}
				defer conn.Close()
				_ = conn.SetDeadline(time.Now().Add(8 * time.Second))
				reader := bufio.NewReader(conn)
				say := func(s string) { fmt.Fprint(conn, s+"\r\n") }
				say("220 fake ESMTP")
				for {
					line, err := reader.ReadString('\n')
					if err != nil {
						return
					}
					line = strings.TrimSpace(line)
					upper := strings.ToUpper(line)
					switch {
					case strings.HasPrefix(upper, "EHLO"):
						say("250-fake\r\n250 AUTH PLAIN")
					case strings.HasPrefix(upper, "AUTH PLAIN"):
						say("235 ok")
					case strings.HasPrefix(upper, "MAIL FROM:"):
						say("250 ok")
					case strings.HasPrefix(upper, "RCPT TO:"):
						o.rcpts = append(o.rcpts, line)
						if tc.reject == len(o.rcpts) {
							say("550 rejected")
						} else {
							say("250 ok")
						}
					case upper == "RSET":
						o.reset = true
						say("250 reset")
					case upper == "DATA":
						o.data = true
						say("354 send")
						for {
							l, e := reader.ReadString('\n')
							if e != nil {
								return
							}
							if l == ".\r\n" {
								break
							}
							o.raw += l
						}
						if tc.lose {
							return
						}
						say("250 accepted")
					case upper == "QUIT":
						say("221 bye")
						return
					default:
						say("500 unsupported")
						return
					}
				}
			}()
			req, raw := fixture()
			req.Port = ln.Addr().(*net.TCPAddr).Port
			got := transmit(req, clientTLS)
			if !got.OK || got.State != tc.want {
				t.Fatalf("unexpected result %v", got)
			}
			select {
			case obs := <-done:
				if !tc.trust {
					if obs.data || len(obs.rcpts) != 0 {
						t.Fatal("certificate failure leaked envelope")
					}
					return
				}
				if tc.reject != 0 {
					if obs.data || len(obs.rcpts) != tc.reject || !obs.reset {
						t.Fatal("partial envelope was not reset before DATA")
					}
					return
				}
				if !obs.data || len(obs.rcpts) != 4 || !strings.Contains(obs.rcpts[3], "private@example.invalid") || obs.raw != raw || strings.Contains(obs.raw, "private@example.invalid") {
					t.Fatal("incorrect full envelope or hidden recipient leaked")
				}
			case <-time.After(9 * time.Second):
				t.Fatal("fake SMTP fixture timeout")
			}
		})
	}
}
