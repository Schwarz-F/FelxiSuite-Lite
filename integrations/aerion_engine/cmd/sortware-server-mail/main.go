// Server-only Aerion SMTP and read-only IMAP transport. No local mail profile or keyring.
package main

import (
	"bytes"
	"crypto/tls"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/mail"
	"os"
	"strings"
	"time"

	"github.com/hkdb/aerion/internal/logging"
	as "github.com/hkdb/aerion/internal/smtp"
)

const protocol = 1

type Request struct {
	BeforeUID           uint32                  `json:"before_uid,omitempty"`
	Query               string                  `json:"query,omitempty"`
	Destination         string                  `json:"destination,omitempty"`
	DestinationValidity uint32                  `json:"destination_validity,omitempty"`
	MoveMode            string                  `json:"move_mode,omitempty"`
	Protocol            int                     `json:"protocol"`
	Op                  string                  `json:"op"`
	Host                string                  `json:"host,omitempty"`
	Port                int                     `json:"port,omitempty"`
	Security            string                  `json:"security,omitempty"`
	Username            string                  `json:"username,omitempty"`
	Password            string                  `json:"password,omitempty"`
	Sender              string                  `json:"sender,omitempty"`
	Recipient           string                  `json:"recipient,omitempty"`
	To                  []string                `json:"to,omitempty"`
	Cc                  []string                `json:"cc,omitempty"`
	Bcc                 []string                `json:"bcc,omitempty"`
	Raw                 string                  `json:"raw,omitempty"`
	RawSHA256           string                  `json:"raw_sha256,omitempty"`
	Attachments         []AttachmentDeclaration `json:"attachments,omitempty"`
	UID                 uint32                  `json:"uid,omitempty"`
	Validity            uint32                  `json:"validity,omitempty"`
	Seen                *bool                   `json:"seen,omitempty"`
	Folder              string                  `json:"folder,omitempty"`
}

type Response struct {
	History    *HistoryPage  `json:"history,omitempty"`
	MoveResult *MoveResult   `json:"move_result,omitempty"`
	OK         bool          `json:"ok"`
	Code       string        `json:"code,omitempty"`
	Protocol   int           `json:"protocol,omitempty"`
	Engine     string        `json:"engine,omitempty"`
	State      string        `json:"state,omitempty"`
	Inbox      *InboxResult  `json:"inbox,omitempty"`
	Message    *InboxMessage `json:"message,omitempty"`
	SeenResult *SeenResult   `json:"seen_result,omitempty"`
	Folders    *FolderResult `json:"folders,omitempty"`
}

func safe(value string, limit int) bool {
	if len(value) == 0 || len(value) > limit {
		return false
	}
	for _, r := range value {
		if r < 32 || r == 127 {
			return false
		}
	}
	return true
}

func validate(r Request) bool {
	return r.Protocol == protocol && (r.Op == "smtp_probe" || r.Op == "smtp_send" || r.Op == "smtp_send_multi" || r.Op == "smtp_send_attachments") &&
		safe(r.Host, 253) && !strings.ContainsAny(r.Host, " /\\@?#\t\r\n") &&
		r.Port > 0 && r.Port <= 65535 && (r.Security == "tls" || r.Security == "starttls") &&
		safe(r.Username, 512) && safe(r.Password, 8192)
}

// Test-only TLS roots can be injected by a Go test, never a request.
func connect(r Request, tlsConfig *tls.Config) *as.Client {
	cfg := as.DefaultConfig()
	cfg.Host = r.Host
	cfg.Port = r.Port
	cfg.Security = as.SecurityType(r.Security)
	cfg.Username = r.Username
	cfg.Password = r.Password
	cfg.ConnectTimeout = 8 * time.Second
	cfg.ReadTimeout = 8 * time.Second
	cfg.WriteTimeout = 8 * time.Second
	if tlsConfig == nil {
		tlsConfig = &tls.Config{ServerName: r.Host, MinVersion: tls.VersionTLS12}
	}
	cfg.TLSConfig = tlsConfig
	client := as.NewClient(cfg)
	if client.Connect() != nil {
		return nil
	}
	if client.Login() != nil {
		client.Close()
		return nil
	}
	return client
}

// Both successful and unsuccessful probes stop before MAIL FROM.
func probe(r Request, tlsConfig *tls.Config) Response {
	if !validate(r) || r.Op != "smtp_probe" || r.Raw != "" || r.Sender != "" || r.Recipient != "" || r.To != nil || r.Cc != nil || r.Bcc != nil {
		return Response{Code: "invalid_request"}
	}
	client := connect(r, tlsConfig)
	if client == nil {
		return Response{Code: "connection_or_auth"}
	}
	defer client.Close()
	return Response{OK: true, Code: "authenticated"}
}

func singleAddress(value string) bool {
	a, e := mail.ParseAddress(value)
	return e == nil && a.Address == value && a.Name == "" && safe(value, 320) && !strings.ContainsAny(value, "<> ,;\t\r\n")
}

func validatedMessage(r Request) ([]byte, bool) {
	if !singleAddress(r.Sender) || !singleAddress(r.Recipient) || len(r.Raw) > 8*1024*1024 {
		return nil, false
	}
	raw, e := base64.StdEncoding.DecodeString(r.Raw)
	if e != nil || len(raw) == 0 || len(raw) > 6*1024*1024 {
		return nil, false
	}
	msg, e := mail.ReadMessage(bytes.NewReader(raw))
	if e != nil {
		return nil, false
	}
	for _, k := range []string{"From", "To", "Subject", "Message-Id", "Date"} {
		if len(msg.Header[k]) != 1 || msg.Header.Get(k) == "" {
			return nil, false
		}
	}
	for k := range msg.Header {
		if k == "Bcc" || k == "Cc" || k == "Reply-To" || strings.HasPrefix(k, "Resent-") {
			return nil, false
		}
	}
	from, e := mail.ParseAddress(msg.Header.Get("From"))
	if e != nil || from.Address != r.Sender {
		return nil, false
	}
	recipients, e := mail.ParseAddressList(msg.Header.Get("To"))
	if e != nil || len(recipients) != 1 || recipients[0].Address != r.Recipient {
		return nil, false
	}
	if !strings.HasPrefix(msg.Header.Get("Content-Type"), "multipart/mixed;") {
		return nil, false
	}
	return raw, true
}

func send(r Request, tlsConfig *tls.Config) Response {
	if !validate(r) || r.Op != "smtp_send" || r.To != nil || r.Cc != nil || r.Bcc != nil {
		return Response{Code: "invalid_request"}
	}
	raw, valid := validatedMessage(r)
	if !valid {
		return Response{Code: "invalid_message"}
	}
	client := connect(r, tlsConfig)
	if client == nil {
		return Response{OK: true, State: "not_sent"}
	}
	defer client.Close()
	// Once MAIL FROM may be attempted, return unknown on ANY failure. No retry.
	if client.SendMail(r.Sender, []string{r.Recipient}, raw) != nil {
		return Response{OK: true, State: "unknown"}
	}
	return Response{OK: true, State: "accepted"}
}

func handle(r Request) Response {
	if r.Protocol != protocol {
		return Response{Code: "protocol_mismatch"}
	}
	if r.Op != "smtp_send_multi" && r.Op != "smtp_send_attachments" && (r.To != nil || r.Cc != nil || r.Bcc != nil) {
		return Response{Code: "invalid_request"}
	}
	if r.Op != "smtp_send_attachments" && (r.Attachments != nil || r.RawSHA256 != "") {
		return Response{Code: "invalid_request"}
	}
	if r.Op != "imap_move" && r.Op != "imap_move_preflight" && (r.Destination != "" || r.DestinationValidity != 0 || r.MoveMode != "") {
		return Response{Code: "invalid_request"}
	}
	if r.Op != "imap_history_page" && (r.BeforeUID != 0 || r.Query != "") {
		return Response{Code: "invalid_request"}
	}
	if (r.Seen != nil && r.Op != "imap_seen") || (r.Folder != "" && r.Op != "imap_folder_list" && r.Op != "imap_folder_read" && r.Op != "imap_move" && r.Op != "imap_move_preflight" && r.Op != "imap_history_page") {
		return Response{Code: "invalid_request"}
	}
	if r.Op == "hello" {
		return Response{OK: true, Protocol: protocol, Engine: "Aerion server SMTP"}
	}
	if r.Op == "imap_capability" {
		return Response{OK: true, Code: "imap_readonly"}
	}
	if r.Op == "imap_folders_capability" {
		return Response{OK: true, Code: "imap_folders_readonly"}
	}
	if r.Op == "imap_history_capability" {
		if r.Host != "" || r.Port != 0 || r.Security != "" || r.Username != "" || r.Password != "" || r.Sender != "" || r.Recipient != "" || r.Raw != "" || r.UID != 0 || r.Validity != 0 {
			return Response{Code: "invalid_request"}
		}
		return Response{OK: true, Code: "imap_history_uid_window_v1"}
	}
	if r.Op == "imap_history_page" {
		return historyPage(r, nil)
	}
	if r.Op == "imap_folder_browse_capability" {
		return Response{OK: true, Code: "imap_folder_readonly"}
	}
	if r.Op == "imap_folders" {
		return discoverFolders(r, nil)
	}
	if r.Op == "imap_seen_capability" {
		return Response{OK: true, Code: "imap_seen"}
	}
	if r.Op == "imap_list" || r.Op == "imap_read" || r.Op == "imap_seen" || r.Op == "imap_folder_list" || r.Op == "imap_folder_read" {
		return inbox(r, nil)
	}
	if r.Op == "smtp_probe" {
		return probe(r, nil)
	}
	if r.Op == "send_capability" {
		return Response{OK: true, Code: "smtp_send"}
	}
	if r.Op == "smtp_send" {
		return send(r, nil)
	}
	if r.Op == "send_multi_capability" {
		return Response{OK: true, Code: "smtp_send_multi"}
	}
	if r.Op == "smtp_send_multi" {
		return sendMulti(r, nil)
	}
	if r.Op == "send_attachments_capability" {
		if r.Host != "" || r.Port != 0 || r.Security != "" || r.Username != "" || r.Password != "" || r.Sender != "" || r.Recipient != "" || r.Raw != "" || r.UID != 0 || r.Validity != 0 {
			return Response{Code: "invalid_request"}
		}
		return Response{OK: true, Code: "smtp_send_attachments_v1"}
	}
	if r.Op == "smtp_send_attachments" {
		return sendAttachments(r, nil)
	}
	if r.Op == "imap_move_capability" {
		if r.Host != "" || r.Port != 0 || r.Security != "" || r.Username != "" || r.Password != "" || r.Sender != "" || r.Recipient != "" || r.Raw != "" || r.UID != 0 || r.Validity != 0 {
			return Response{Code: "invalid_request"}
		}
		return Response{OK: true, Code: "imap_uid_move_tls_v1"}
	}
	if r.Op == "imap_move" || r.Op == "imap_move_preflight" {
		return moveMessage(r, nil)
	}
	return Response{Code: "unsupported_operation"}
}

func main() {
	_ = logging.Init(logging.Config{Level: "fatal"})
	raw, e := io.ReadAll(io.LimitReader(os.Stdin, 10*1024*1024+1))
	answer := Response{Code: "invalid_request"}
	if e == nil && len(raw) <= 10*1024*1024 {
		var r Request
		d := json.NewDecoder(bytes.NewReader(raw))
		d.DisallowUnknownFields()
		if d.Decode(&r) == nil {
			var extra any
			if d.Decode(&extra) == io.EOF {
				answer = handle(r)
			}
		}
	}
	_ = json.NewEncoder(os.Stdout).Encode(answer)
}
