// Server-only exact To/Cc/Bcc compose envelope, separate from legacy archive SMTP.
package main

import (
	"bytes"
	"crypto/tls"
	"encoding/base64"
	"io"
	"mime"
	"mime/multipart"
	"net/mail"
	"strings"
)

const maxMultiRecipients = 50

func exactHeaderRecipients(header mail.Header, key string, expected []string) bool {
	if len(expected) == 0 {
		return len(header[key]) == 0
	}
	if len(header[key]) != 1 {
		return false
	}
	addresses, err := mail.ParseAddressList(header.Get(key))
	if err != nil || len(addresses) != len(expected) {
		return false
	}
	for i, a := range addresses {
		if a.Name != "" || a.Address != expected[i] {
			return false
		}
	}
	return true
}

func validatedMultiMessage(r Request) ([]byte, []string, bool) {
	// Named arrays are mandatory even when a category is empty; never accept
	// mixed old/new envelopes or infer any envelope recipient from MIME.
	if r.Recipient != "" || r.To == nil || r.Cc == nil || r.Bcc == nil || !singleAddress(r.Sender) || len(r.Raw) > 8*1024*1024 {
		return nil, nil, false
	}
	total := len(r.To) + len(r.Cc) + len(r.Bcc)
	if total < 1 || total > maxMultiRecipients {
		return nil, nil, false
	}
	recipients := make([]string, 0, len(r.To)+len(r.Cc)+len(r.Bcc))
	seen := map[string]bool{}
	for _, group := range [][]string{r.To, r.Cc, r.Bcc} {
		for _, address := range group {
			key := strings.ToLower(address)
			if !singleAddress(address) || seen[key] || len(recipients) >= maxMultiRecipients {
				return nil, nil, false
			}
			seen[key] = true
			recipients = append(recipients, address)
		}
	}
	if len(recipients) == 0 {
		return nil, nil, false
	}
	raw, err := base64.StdEncoding.Strict().DecodeString(r.Raw)
	if err != nil || len(raw) == 0 || len(raw) > 6*1024*1024 || base64.StdEncoding.EncodeToString(raw) != r.Raw {
		return nil, nil, false
	}
	msg, err := mail.ReadMessage(bytes.NewReader(raw))
	if err != nil {
		return nil, nil, false
	}
	for _, k := range []string{"From", "Subject", "Message-Id", "Date", "Mime-Version", "Content-Type"} {
		if len(msg.Header[k]) != 1 || msg.Header.Get(k) == "" {
			return nil, nil, false
		}
	}
	// No Bcc header, resent address, extra routing metadata or attachment
	// headers. The hidden addresses exist only in the SMTP RCPT envelope.
	allowed := map[string]bool{"From": true, "To": true, "Cc": true, "Subject": true, "Message-Id": true, "Date": true, "Mime-Version": true, "Content-Type": true}
	for k := range msg.Header {
		if !allowed[k] {
			return nil, nil, false
		}
	}
	from, err := mail.ParseAddress(msg.Header.Get("From"))
	if err != nil || from.Address != r.Sender {
		return nil, nil, false
	}
	if !exactHeaderRecipients(msg.Header, "To", r.To) || !exactHeaderRecipients(msg.Header, "Cc", r.Cc) {
		return nil, nil, false
	}
	media, params, err := mime.ParseMediaType(msg.Header.Get("Content-Type"))
	if err != nil || media != "multipart/mixed" || params["boundary"] == "" {
		return nil, nil, false
	}
	reader := multipart.NewReader(msg.Body, params["boundary"])
	part, err := reader.NextPart()
	if err != nil {
		return nil, nil, false
	}
	media, _, err = mime.ParseMediaType(part.Header.Get("Content-Type"))
	if err != nil || media != "text/plain" || part.FileName() != "" {
		return nil, nil, false
	}
	for k := range part.Header {
		if k != "Content-Type" && k != "Content-Transfer-Encoding" && k != "Mime-Version" {
			return nil, nil, false
		}
	}
	if _, err = io.Copy(io.Discard, io.LimitReader(part, 6*1024*1024+1)); err != nil {
		return nil, nil, false
	}
	if _, err = reader.NextPart(); err != io.EOF {
		return nil, nil, false
	}
	return raw, recipients, true
}

func sendMulti(r Request, tlsConfig *tls.Config) Response {
	if !validate(r) || r.Op != "smtp_send_multi" || r.UID != 0 || r.Validity != 0 || r.Seen != nil || r.Folder != "" {
		return Response{Code: "invalid_request"}
	}
	raw, recipients, ok := validatedMultiMessage(r)
	if !ok {
		return Response{Code: "invalid_message"}
	}
	client := connect(r, tlsConfig)
	if client == nil {
		return Response{OK: true, State: "not_sent"}
	}
	defer client.Close()
	attempted, err := client.SendMailAtomic(r.Sender, recipients, raw)
	if err == nil {
		return Response{OK: true, State: "accepted"}
	}
	if attempted {
		return Response{OK: true, State: "unknown"}
	}
	return Response{OK: true, State: "not_sent"}
}
