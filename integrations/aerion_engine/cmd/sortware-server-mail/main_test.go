package main

import (
	"bufio"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"fmt"
	"math/big"
	"net"
	"strings"
	"testing"
	"time"
)

func tlsFixture(t *testing.T) (*tls.Config, *tls.Config) {
	t.Helper()
	key, e := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if e != nil {
		t.Fatal(e)
	}
	tmpl := x509.Certificate{SerialNumber: big.NewInt(9), NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), IPAddresses: []net.IP{net.ParseIP("127.0.0.1")}, KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, IsCA: true, BasicConstraintsValid: true}
	der, e := x509.CreateCertificate(rand.Reader, &tmpl, &tmpl, &key.PublicKey, key)
	if e != nil {
		t.Fatal(e)
	}
	cert, e := x509.ParseCertificate(der)
	if e != nil {
		t.Fatal(e)
	}
	roots := x509.NewCertPool()
	roots.AddCert(cert)
	return &tls.Config{Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}}, MinVersion: tls.VersionTLS12}, &tls.Config{RootCAs: roots, ServerName: "127.0.0.1", MinVersion: tls.VersionTLS12}
}

func TestSMTPProbeAuthenticatesWithoutEnvelope(t *testing.T) {
	for _, tc := range []struct {
		name, security          string
		trust, accept, offerTLS bool
	}{
		{"implicit TLS", "tls", true, true, true}, {"auth denied", "tls", true, false, true},
		{"wrong CA", "tls", false, true, true}, {"STARTTLS", "starttls", true, true, true}, {"STARTTLS stripped", "starttls", true, true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			serverTLS, clientTLS := tlsFixture(t)
			if !tc.trust {
				clientTLS = &tls.Config{ServerName: "127.0.0.1", MinVersion: tls.VersionTLS12}
			}
			ln, e := net.Listen("tcp", "127.0.0.1:0")
			if e != nil {
				t.Fatal(e)
			}
			defer ln.Close()
			observed := make(chan []string, 1)
			go func() {
				var commands []string
				defer func() { observed <- commands }()
				raw, e := ln.Accept()
				if e != nil {
					return
				}
				defer raw.Close()
				raw.SetDeadline(time.Now().Add(5 * time.Second))
				var conn net.Conn = raw
				encrypted := tc.security == "tls"
				if encrypted {
					conn = tls.Server(raw, serverTLS)
				}
				r := bufio.NewReader(conn)
				say := func(s string) { fmt.Fprint(conn, s+"\r\n") }
				say("220 fake ESMTP")
				for {
					line, e := r.ReadString('\n')
					if e != nil {
						return
					}
					line = strings.TrimSpace(line)
					upper := strings.ToUpper(line)
					commands = append(commands, line)
					switch {
					case strings.HasPrefix(upper, "EHLO"):
						if encrypted {
							say("250-fake\r\n250 AUTH PLAIN")
						} else if tc.offerTLS {
							say("250-fake\r\n250 STARTTLS")
						} else {
							say("250 fake")
						}
					case upper == "STARTTLS":
						say("220 Ready for TLS")
						conn = tls.Server(raw, serverTLS)
						r = bufio.NewReader(conn)
						encrypted = true
					case strings.HasPrefix(upper, "AUTH PLAIN"):
						parts := strings.Split(line, " ")
						if len(parts) != 3 {
							say("535 rejected")
							continue
						}
						decoded, _ := base64.StdEncoding.DecodeString(parts[2])
						if encrypted && tc.accept && string(decoded) == "\x00demo\x00fake-password" {
							say("235 ok")
						} else {
							say("535 rejected")
						}
					case upper == "QUIT":
						say("221 bye")
						return
					default:
						say("500 unsupported")
						return
					}
				}
			}()
			req := Request{Protocol: 1, Op: "smtp_probe", Host: "127.0.0.1", Port: ln.Addr().(*net.TCPAddr).Port, Security: tc.security, Username: "demo", Password: "fake-password"}
			got := probe(req, clientTLS)
			want := tc.trust && tc.accept && tc.offerTLS
			if got.OK != want {
				t.Fatalf("probe result: %#v", got)
			}
			select {
			case lines := <-observed:
				for _, line := range lines {
					u := strings.ToUpper(line)
					if strings.HasPrefix(u, "MAIL FROM") || strings.HasPrefix(u, "RCPT TO") || u == "DATA" {
						t.Fatal("probe submitted envelope")
					}
					if (!tc.trust || !tc.offerTLS) && strings.HasPrefix(u, "AUTH") {
						t.Fatal("auth leaked before TLS")
					}
				}
			case <-time.After(7 * time.Second):
				t.Fatal("fixture did not stop")
			}
		})
	}
}

func TestRejectsPlainAndUnsupported(t *testing.T) {
	r := Request{Protocol: 1, Op: "smtp_probe", Host: "127.0.0.1", Port: 465, Security: "none", Username: "demo", Password: "fake-password"}
	if handle(r).OK {
		t.Fatal("plaintext accepted")
	}
	r.Op = "send"
	r.Security = "tls"
	if handle(r).OK {
		t.Fatal("send enabled")
	}
	if !handle(Request{Protocol: 1, Op: "hello"}).OK {
		t.Fatal("handshake")
	}
}

func TestExplicitSendAndUncertainResult(t *testing.T) {
	raw := "From: Demo <sender@example.invalid>\r\nTo: receiver@example.invalid\r\nSubject: Synthetic\r\nMessage-ID: <test@example.invalid>\r\nDate: Fri, 25 Dec 2026 20:00:00 +0000\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=test\r\n\r\n--test\r\nContent-Type: text/plain\r\n\r\nFiktiv\r\n--test--\r\n"
	for _, tc := range []struct {
		name, want            string
		allowAuth, acceptData bool
	}{
		{"accepted", "accepted", true, true}, {"authentication refused", "not_sent", false, false}, {"lost response after DATA", "unknown", true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			serverTLS, clientTLS := tlsFixture(t)
			ln, e := tls.Listen("tcp", "127.0.0.1:0", serverTLS)
			if e != nil {
				t.Fatal(e)
			}
			defer ln.Close()
			observed := make(chan string, 1)
			go func() {
				conn, e := ln.Accept()
				if e != nil {
					return
				}
				defer conn.Close()
				conn.SetDeadline(time.Now().Add(5 * time.Second))
				r := bufio.NewReader(conn)
				say := func(s string) { fmt.Fprint(conn, s+"\r\n") }
				var records strings.Builder
				defer func() { observed <- records.String() }()
				say("220 fake ESMTP")
				for {
					line, e := r.ReadString('\n')
					if e != nil {
						return
					}
					line = strings.TrimSpace(line)
					upper := strings.ToUpper(line)
					switch {
					case strings.HasPrefix(upper, "EHLO"):
						say("250-fake\r\n250 AUTH PLAIN")
					case strings.HasPrefix(upper, "AUTH PLAIN"):
						if tc.allowAuth {
							say("235 ok")
						} else {
							say("535 auth rejected")
						}
					case strings.HasPrefix(upper, "MAIL FROM:"):
						records.WriteString(line + "\n")
						say("250 ok")
					case strings.HasPrefix(upper, "RCPT TO:"):
						records.WriteString(line + "\n")
						say("250 ok")
					case upper == "DATA":
						say("354 data")
						for {
							l, e := r.ReadString('\n')
							if e != nil {
								return
							}
							if l == ".\r\n" {
								break
							}
							records.WriteString(l)
						}
						if !tc.acceptData {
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
			req := Request{Protocol: 1, Op: "smtp_send", Host: "127.0.0.1", Port: ln.Addr().(*net.TCPAddr).Port, Security: "tls", Username: "demo", Password: "fake-password",
				Sender: "sender@example.invalid", Recipient: "receiver@example.invalid", Raw: base64.StdEncoding.EncodeToString([]byte(raw))}
			result := send(req, clientTLS)
			if !result.OK || result.State != tc.want {
				t.Fatalf("send result %#v", result)
			}
			select {
			case got := <-observed:
				if tc.allowAuth {
					if strings.Count(got, "MAIL FROM:") != 1 || strings.Count(got, "RCPT TO:") != 1 || !strings.Contains(got, raw) {
						t.Fatalf("unexpected envelope/message")
					}
				} else if got != "" {
					t.Fatal("authentication failure submitted envelope")
				}
			case <-time.After(7 * time.Second):
				t.Fatal("fixture did not stop")
			}
			req.Recipient = "another@example.invalid"
			if result = send(req, nil); result.OK || result.Code != "invalid_message" {
				t.Fatal("recipient mismatch not rejected before connecting")
			}
		})
	}
}
