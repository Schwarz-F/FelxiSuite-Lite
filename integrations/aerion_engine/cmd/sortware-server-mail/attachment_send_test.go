package main

import (
	"encoding/base64"
	"strings"
	"testing"
)

func attachmentFixture() (Request, string) {
	r, raw := multiFixture()
	r.Op = "smtp_send_attachments"
	raw = strings.Replace(raw, "Content-Type: text/plain; charset=utf-8\r\n\r\n", "Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n", 1)
	raw = strings.Replace(raw, "--test--\r\n", "--test\r\nContent-Type: application/octet-stream\r\nContent-Transfer-Encoding: base64\r\nContent-Disposition: attachment; filename*=utf-8''Fiktiv%C3%A4.txt\r\nMIME-Version: 1.0\r\n\r\nRklLVElW\r\n\r\n--test--\r\n", 1)
	r.Attachments = []AttachmentDeclaration{{Filename: "Fiktivä.txt", Size: 6, SHA256: attachmentSHA([]byte("FIKTIV"))}}
	r.RawSHA256 = attachmentSHA([]byte(raw))
	r.Raw = base64.StdEncoding.EncodeToString([]byte(raw))
	return r, raw
}

func replaceAttachmentRaw(r *Request, raw, old, updated string) {
	raw = strings.Replace(raw, old, updated, 1)
	r.RawSHA256 = attachmentSHA([]byte(raw))
	r.Raw = base64.StdEncoding.EncodeToString([]byte(raw))
}

func TestAttachmentExactManifestAndRecipients(t *testing.T) {
	r, raw := attachmentFixture()
	got, recipients, ok := validatedAttachmentMessage(r)
	if !ok || string(got) != raw || strings.Join(recipients, ",") != "to1@example.invalid,to2@example.invalid,cc@example.invalid,private@example.invalid" {
		t.Fatal("valid exact MIME rejected")
	}
	if got := handle(Request{Protocol: 1, Op: "send_attachments_capability"}); !got.OK || got.Code != "smtp_send_attachments_v1" {
		t.Fatal("capability missing")
	}
	if got := handle(Request{Protocol: 1, Op: "send_attachments_capability", Host: "localhost"}); got.OK {
		t.Fatal("nonempty capability accepted")
	}
	if _, _, ok := validatedMultiMessage(r); ok {
		t.Fatal("legacy multi path accepted attachment")
	}
	for _, op := range []string{"smtp_send_multi", "smtp_send", "smtp_probe", "imap_list", "hello"} {
		bad, _ := attachmentFixture()
		bad.Op = op
		if got := handle(bad); got.OK || got.Code != "invalid_request" {
			t.Fatal("attachment metadata accepted in legacy operation")
		}
	}
	for _, change := range []func(*Request){
		func(r *Request) { r.Attachments = nil }, func(r *Request) { r.RawSHA256 = strings.Repeat("0", 64) }, func(r *Request) { r.Attachments[0].Size++ },
		func(r *Request) { r.Attachments[0].SHA256 = strings.Repeat("0", 64) }, func(r *Request) { r.Attachments[0].Filename = "other.txt" },
		func(r *Request) { r.Attachments[0].Filename = "../unsafe" }, func(r *Request) { r.Attachments[0].Filename = "CON.txt" }, func(r *Request) { r.Attachments[0].Size = attachmentByteLimit + 1 },
		func(r *Request) { r.Attachments = append(r.Attachments, r.Attachments[0]) }, func(r *Request) { r.Bcc = nil }, func(r *Request) { r.To = []string{"to2@example.invalid", "to1@example.invalid"} }, func(r *Request) { r.Bcc = []string{"TO1@example.invalid"} },
		func(r *Request) { replaceAttachmentRaw(r, raw, "Subject:", "Bcc: private@example.invalid\r\nSubject:") },
		func(r *Request) { replaceAttachmentRaw(r, raw, "application/octet-stream", "text/html") },
		func(r *Request) {
			replaceAttachmentRaw(r, raw, "Content-Disposition: attachment", "Content-Disposition: inline")
		},
		func(r *Request) { replaceAttachmentRaw(r, raw, "RklLVElW", "RklLVElX") },
		func(r *Request) { replaceAttachmentRaw(r, raw, "RklLVElW", "RklLVElW ") },
		func(r *Request) { replaceAttachmentRaw(r, raw, "RklLVElW", "RklL\r\nVElW") },
		func(r *Request) {
			replaceAttachmentRaw(r, raw, "Content-Transfer-Encoding: base64", "Content-Transfer-Encoding: base64\r\nContent-Transfer-Encoding: base64")
		},
		func(r *Request) { replaceAttachmentRaw(r, raw, "--test--\r\n", "--test--\r\nundeclared\r\n") },
		func(r *Request) {
			replaceAttachmentRaw(r, raw, "\r\n--test\r\nContent-Type: text/plain", "\r\nundeclared\r\n--test\r\nContent-Type: text/plain")
		},
		func(r *Request) {
			replaceAttachmentRaw(r, raw, "--test--", "--test\r\nContent-Type: text/plain\r\n\r\nextra\r\n--test--")
		},
	} {
		r, _ := attachmentFixture()
		change(&r)
		if res := sendAttachments(r, nil); res.OK || res.Code != "invalid_message" {
			t.Fatal("invalid attachment did not fail before connection")
		}
	}
	r, raw = attachmentFixture()
	r.To = []string{}
	r.Cc = []string{}
	replaceAttachmentRaw(&r, raw, "To: to1@example.invalid, to2@example.invalid\r\nCc: cc@example.invalid\r\n", "")
	if _, rcpts, ok := validatedAttachmentMessage(r); !ok || len(rcpts) != 1 || rcpts[0] != "private@example.invalid" {
		t.Fatal("Bcc-only message rejected")
	}
}

func TestAttachmentAllRCPTBeforeDATA(t *testing.T) {
	testAllRCPTBeforeDATA(t, attachmentFixture, sendAttachments)
}
