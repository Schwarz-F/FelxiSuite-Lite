// Separate attachment-aware protocol. Existing text and archive paths remain unchanged.
package main

import (
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"encoding/base64"
	"encoding/hex"
	"io"
	"mime"
	"mime/multipart"
	"mime/quotedprintable"
	"net/mail"
	"net/textproto"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"
)

const attachmentWireLimit = 6 * 1024 * 1024
const attachmentByteLimit = 2 * 1024 * 1024
const attachmentCountLimit = 10
const attachmentSumLimit = 10 * 1024 * 1024

type AttachmentDeclaration struct {
	Filename string `json:"filename"`
	Size     int    `json:"size"`
	SHA256   string `json:"sha256"`
}

var attachmentDigest = regexp.MustCompile(`^[0-9a-f]{64}$`)
var attachmentReserved = regexp.MustCompile(`(?i)^(CON|PRN|AUX|NUL|COM[1-9\x{b9}\x{b2}\x{b3}]|LPT[1-9\x{b9}\x{b2}\x{b3}])$`)

func attachmentSHA(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }

func attachmentFilename(name string) bool {
	if name == "" || !utf8.ValidString(name) || len(name) > 240 || utf8.RuneCountInString(name) > 180 || strings.TrimSpace(name) != name || strings.HasPrefix(name, ".") || strings.HasSuffix(name, ".") || strings.ContainsAny(name, `<>:"/\|?*`) {
		return false
	}
	for _, r := range name {
		if unicode.Is(unicode.C, r) {
			return false
		}
	}
	base, _, _ := strings.Cut(name, ".")
	return !attachmentReserved.MatchString(strings.TrimSpace(base))
}

func singleHeaders(h textproto.MIMEHeader, allowed map[string]bool) bool {
	for key, values := range h {
		if !allowed[key] || len(values) != 1 || values[0] == "" {
			return false
		}
	}
	return true
}

func exactAttachmentRecipients(r Request) ([]string, bool) {
	if r.Recipient != "" || r.To == nil || r.Cc == nil || r.Bcc == nil || !singleAddress(r.Sender) {
		return nil, false
	}
	total := len(r.To) + len(r.Cc) + len(r.Bcc)
	if total < 1 || total > maxMultiRecipients {
		return nil, false
	}
	recipients := make([]string, 0, total)
	seen := map[string]bool{}
	for _, group := range [][]string{r.To, r.Cc, r.Bcc} {
		for _, addr := range group {
			k := strings.ToLower(addr)
			if !singleAddress(addr) || seen[k] {
				return nil, false
			}
			seen[k] = true
			recipients = append(recipients, addr)
		}
	}
	return recipients, true
}

func validWire(raw []byte) bool {
	if !bytes.HasSuffix(raw, []byte("\r\n")) || bytes.IndexByte(raw, 0) >= 0 {
		return false
	}
	// SMTP wire syntax: canonical CRLF and bounded individual lines.
	for _, line := range bytes.Split(raw, []byte("\r\n")) {
		if len(line) > 998 || bytes.ContainsAny(line, "\r\n") {
			return false
		}
	}
	return true
}

func checkedBase64Part(p *multipart.Part, expected AttachmentDeclaration) bool {
	if !singleHeaders(p.Header, map[string]bool{"Content-Type": true, "Content-Transfer-Encoding": true, "Content-Disposition": true, "Mime-Version": true}) {
		return false
	}
	media, params, e := mime.ParseMediaType(p.Header.Get("Content-Type"))
	if e != nil || media != "application/octet-stream" || len(params) != 0 {
		return false
	}
	disp, params, e := mime.ParseMediaType(p.Header.Get("Content-Disposition"))
	if e != nil || disp != "attachment" || len(params) != 1 || params["filename"] != expected.Filename {
		return false
	}
	if p.Header.Get("Content-Transfer-Encoding") != "base64" {
		return false
	}
	if v := p.Header.Get("Mime-Version"); v != "" && v != "1.0" {
		return false
	}
	// Need exact bytes, not a tolerant SMTP or MIME decoder. Ignore only CRLF
	// line folding emitted by our composer; verify canonical Base64 afterwards.
	encoded, e := io.ReadAll(io.LimitReader(p, attachmentWireLimit+1))
	if e != nil || len(encoded) > attachmentWireLimit {
		return false
	}
	// EmailMessage ends its encoded body with CRLF before the MIME framing CRLF.
	encoded = bytes.TrimSuffix(encoded, []byte("\r\n"))
	lines := bytes.Split(encoded, []byte("\r\n"))
	var compact bytes.Buffer
	for i, line := range lines {
		if len(line) == 0 || len(line) > 76 || len(line)%4 != 0 || (i < len(lines)-1 && len(line) != 76) {
			return false
		}
		compact.Write(line)
	}
	b64 := compact.String()
	if len(b64) != 4*((expected.Size+2)/3) {
		return false
	}
	content, e := base64.StdEncoding.Strict().DecodeString(b64)
	return e == nil && len(content) == expected.Size && base64.StdEncoding.EncodeToString(content) == b64 && attachmentSHA(content) == expected.SHA256
}

func validatedAttachmentMessage(r Request) ([]byte, []string, bool) {
	recipients, ok := exactAttachmentRecipients(r)
	if !ok || len(r.Attachments) < 1 || len(r.Attachments) > attachmentCountLimit || len(r.Raw) > 8*1024*1024 || !attachmentDigest.MatchString(r.RawSHA256) {
		return nil, nil, false
	}
	sum := 0
	for _, a := range r.Attachments {
		if !attachmentFilename(a.Filename) || a.Size < 1 || a.Size > attachmentByteLimit || !attachmentDigest.MatchString(a.SHA256) {
			return nil, nil, false
		}
		sum += a.Size
	}
	if sum > attachmentSumLimit {
		return nil, nil, false
	}
	raw, e := base64.StdEncoding.Strict().DecodeString(r.Raw)
	if e != nil || len(raw) < 1 || len(raw) > attachmentWireLimit || base64.StdEncoding.EncodeToString(raw) != r.Raw || attachmentSHA(raw) != r.RawSHA256 || !validWire(raw) {
		return nil, nil, false
	}
	msg, e := mail.ReadMessage(bytes.NewReader(raw))
	if e != nil {
		return nil, nil, false
	}
	if !singleHeaders(textproto.MIMEHeader(msg.Header), map[string]bool{"From": true, "To": true, "Cc": true, "Subject": true, "Date": true, "Message-Id": true, "Mime-Version": true, "Content-Type": true}) {
		return nil, nil, false
	}
	for _, key := range []string{"From", "Subject", "Date", "Message-Id", "Mime-Version", "Content-Type"} {
		if msg.Header.Get(key) == "" {
			return nil, nil, false
		}
	}
	if msg.Header.Get("Mime-Version") != "1.0" {
		return nil, nil, false
	}
	from, e := mail.ParseAddress(msg.Header.Get("From"))
	if e != nil || from.Address != r.Sender || !exactHeaderRecipients(msg.Header, "To", r.To) || !exactHeaderRecipients(msg.Header, "Cc", r.Cc) {
		return nil, nil, false
	}
	media, params, e := mime.ParseMediaType(msg.Header.Get("Content-Type"))
	boundary := params["boundary"]
	if e != nil || media != "multipart/mixed" || len(params) != 1 || boundary == "" || len(boundary) > 70 {
		return nil, nil, false
	}
	body, e := io.ReadAll(io.LimitReader(msg.Body, attachmentWireLimit+1))
	if e != nil || len(body) > attachmentWireLimit {
		return nil, nil, false
	}
	// No preamble or epilogue may carry undeclared data.
	if !bytes.HasPrefix(body, []byte("--"+boundary+"\r\n")) || !bytes.HasSuffix(body, []byte("\r\n--"+boundary+"--\r\n")) {
		return nil, nil, false
	}
	delimiter := []byte("\r\n--" + boundary)
	if bytes.Count(body, delimiter) != len(r.Attachments)+1 {
		return nil, nil, false
	}
	reader := multipart.NewReader(bytes.NewReader(body), boundary)
	part, e := reader.NextRawPart()
	if e != nil {
		return nil, nil, false
	}
	if !singleHeaders(part.Header, map[string]bool{"Content-Type": true, "Content-Transfer-Encoding": true, "Mime-Version": true}) {
		return nil, nil, false
	}
	media, params, e = mime.ParseMediaType(part.Header.Get("Content-Type"))
	if e != nil || media != "text/plain" || len(params) != 1 || params["charset"] != "utf-8" || part.Header.Get("Content-Transfer-Encoding") != "quoted-printable" {
		return nil, nil, false
	}
	if v := part.Header.Get("Mime-Version"); v != "" && v != "1.0" {
		return nil, nil, false
	}
	text, e := io.ReadAll(io.LimitReader(quotedprintable.NewReader(part), 150001))
	if e != nil || len(text) > 150000 || !utf8.Valid(text) {
		return nil, nil, false
	}
	for _, a := range r.Attachments {
		part, e = reader.NextRawPart()
		if e != nil || !checkedBase64Part(part, a) {
			return nil, nil, false
		}
	}
	if _, e = reader.NextRawPart(); e != io.EOF {
		return nil, nil, false
	}
	return raw, recipients, true
}

func sendAttachments(r Request, tlsConfig *tls.Config) Response {
	if !validate(r) || r.Op != "smtp_send_attachments" || r.UID != 0 || r.Validity != 0 || r.Seen != nil || r.Folder != "" {
		return Response{Code: "invalid_request"}
	}
	raw, recipients, ok := validatedAttachmentMessage(r)
	if !ok {
		return Response{Code: "invalid_message"}
	}
	client := connect(r, tlsConfig)
	if client == nil {
		return Response{OK: true, State: "not_sent"}
	}
	defer client.Close()
	attempted, e := client.SendMailAtomic(r.Sender, recipients, raw)
	if e == nil {
		return Response{OK: true, State: "accepted"}
	}
	if attempted {
		return Response{OK: true, State: "unknown"}
	}
	return Response{OK: true, State: "not_sent"}
}
