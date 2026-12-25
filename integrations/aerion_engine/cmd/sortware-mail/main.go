// Sortware-specific, local typed RPC bridge for the Apache-2.0 Aerion transport.
// stdout is exclusively a single JSON response; no listener or external RPC.
package main

import (
	"bufio"
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/mail"
	"os"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"time"

	imap "github.com/emersion/go-imap/v2"
	ai "github.com/hkdb/aerion/internal/imap"
	"github.com/hkdb/aerion/internal/logging"
	as "github.com/hkdb/aerion/internal/smtp"
	"github.com/zalando/go-keyring"
)

const protocol = 1
const maxRaw = 32 * 1024 * 1024
const maxInput = 48 * 1024 * 1024
const keyService = "Sortware.Aerion.v1"

var validKey = regexp.MustCompile("^[a-f0-9]{64}$")
var token = regexp.MustCompile("^[^\x00-\x1f\x7f]+$")

type Account struct {
	ID           string `json:"id"`
	Key          string `json:"key"`
	Address      string `json:"address"`
	Name         string `json:"name"`
	Username     string `json:"username"`
	IMAPHost     string `json:"imap_host"`
	IMAPPort     int    `json:"imap_port"`
	IMAPSecurity string `json:"imap_security"`
	SMTPHost     string `json:"smtp_host"`
	SMTPPort     int    `json:"smtp_port"`
	SMTPSecurity string `json:"smtp_security"`
	SMTPUsername string `json:"smtp_username"`
	Auth         string `json:"auth"`
}
type Request struct {
	CryptoMode    string            `json:"crypto_mode,omitempty"`
	CryptoEmail   string            `json:"crypto_email,omitempty"`
	CryptoOwn     bool              `json:"crypto_own,omitempty"`
	CryptoSign    bool              `json:"crypto_sign,omitempty"`
	CryptoEncrypt bool              `json:"crypto_encrypt,omitempty"`
	CryptoKey     json.RawMessage   `json:"crypto_key,omitempty"`
	CryptoPeers   json.RawMessage   `json:"crypto_peers,omitempty"`
	Protocol      int               `json:"protocol"`
	Op            string            `json:"op"`
	Account       Account           `json:"account"`
	Password      string            `json:"password,omitempty"`
	AccessToken   string            `json:"access_token,omitempty"`
	Folder        string            `json:"folder"`
	Destination   string            `json:"destination"`
	UID           uint32            `json:"uid"`
	Validity      uint32            `json:"validity"`
	Before        uint32            `json:"before"`
	After         uint32            `json:"after"`
	Oldest        bool              `json:"oldest"`
	Limit         int               `json:"limit"`
	SearchField   string            `json:"search_field"`
	Query         string            `json:"query"`
	Flag          string            `json:"flag"`
	Enable        bool              `json:"enable"`
	Message       as.ComposeMessage `json:"message"`
	Raw           string            `json:"raw"`
	Recipients    []string          `json:"recipients"`
	SentFolder    string            `json:"sent_folder"`
}
type Response struct {
	OK   bool   `json:"ok"`
	Code string `json:"code,omitempty"`
	Data any    `json:"data,omitempty"`
}

func ok(d any) Response           { return Response{OK: true, Data: d} }
func fail(c string) Response      { return Response{Code: c} }
func safe(s string, max int) bool { return len(s) > 0 && len(s) <= max && token.MatchString(s) }
func addr(s string) bool {
	v, e := mail.ParseAddress(s)
	return e == nil && v.Address == s && safe(s, 320)
}

// The upstream macOS provider passes the base64-encoded password to
// /usr/bin/security via stdin (never argv). Its interactive command is limited
// to 4096 bytes; reject overly long inputs before spawning that process.
func macSecretFits(key, password string) bool {
	return base64.StdEncoding.EncodedLen(len(password))+len(key)+len(keyService)+128 <= 4096
}

func validAccount(a Account) bool {
	return validKey.MatchString(a.Key) && addr(a.Address) && safe(a.Username, 512) && safe(a.IMAPHost, 255) && safe(a.SMTPHost, 255) && a.IMAPPort > 0 && a.IMAPPort <= 65535 && a.SMTPPort > 0 && a.SMTPPort <= 65535 &&
		(a.IMAPSecurity == "tls" || a.IMAPSecurity == "starttls") && (a.SMTPSecurity == "tls" || a.SMTPSecurity == "starttls") && (a.Auth == "password" || a.Auth == "oauth2")
}
func imapClient(a Account, secret string) (*ai.Client, error) {
	cfg := ai.DefaultConfig()
	cfg.Host = a.IMAPHost
	cfg.Port = a.IMAPPort
	cfg.Security = ai.SecurityType(a.IMAPSecurity)
	cfg.Username = a.Username
	cfg.ConnectTimeout = 12 * time.Second
	cfg.ReadTimeout = 25 * time.Second
	cfg.WriteTimeout = 15 * time.Second
	if a.Auth == "oauth2" {
		cfg.AuthType = ai.AuthType("oauth2")
		cfg.AccessToken = secret
	} else {
		cfg.Password = secret
	}
	c := ai.NewClient(cfg)
	if e := c.Connect(); e != nil {
		c.ForceClose()
		return nil, e
	}
	if e := c.Login(); e != nil {
		c.ForceClose()
		return nil, e
	}
	return c, nil
}
func smtpClient(a Account, secret string) (*as.Client, error) {
	cfg := as.DefaultConfig()
	cfg.Host = a.SMTPHost
	cfg.Port = a.SMTPPort
	cfg.Security = as.SecurityType(a.SMTPSecurity)
	cfg.Username = a.SMTPUsername
	if cfg.Username == "" {
		cfg.Username = a.Username
	}
	cfg.ConnectTimeout = 12 * time.Second
	cfg.ReadTimeout = 30 * time.Second
	cfg.WriteTimeout = 20 * time.Second
	if a.Auth == "oauth2" {
		cfg.AuthType = as.AuthType("oauth2")
		cfg.AccessToken = secret
	} else {
		cfg.Password = secret
	}
	c := as.NewClient(cfg)
	if e := c.Connect(); e != nil {
		c.Close()
		return nil, e
	}
	if e := c.Login(); e != nil {
		c.Close()
		return nil, e
	}
	return c, nil
}

type Header struct {
	UID          uint32   `json:"uid"`
	From         string   `json:"from"`
	To           string   `json:"to"`
	Subject      string   `json:"subject"`
	Date         string   `json:"date"`
	InternalDate string   `json:"internal_date"`
	MessageID    string   `json:"message_id"`
	InReplyTo    []string `json:"in_reply_to"`
	Size         int64    `json:"size"`
	Seen         bool     `json:"seen"`
	Flagged      bool     `json:"flagged"`
	Attach       bool     `json:"attach"`
}

func addresses(v []imap.Address) string {
	var all []string
	for _, a := range v {
		if a.Mailbox != "" && a.Host != "" {
			all = append(all, (&mail.Address{Name: a.Name, Address: a.Mailbox + "@" + a.Host}).String())
		}
	}
	return strings.Join(all, ", ")
}
func headerList(c *ai.Client, req Request) Response {
	sel, e := c.RawClient().Select(req.Folder, &imap.SelectOptions{ReadOnly: true}).Wait()
	if e != nil {
		return fail("folder_unavailable")
	}
	var uidset imap.UIDSet
	limit := req.Limit
	if limit < 1 || limit > 100 {
		limit = 100
	}
	if req.Validity != 0 && req.Validity != sel.UIDValidity {
		req.After = 0
		req.Before = 0
	}
	if req.Query != "" || req.Before > 0 || req.After > 0 || req.Oldest {
		criteria := &imap.SearchCriteria{NotFlag: []imap.Flag{imap.FlagDeleted}}
		if req.Query != "" {
			if req.SearchField == "FROM" || req.SearchField == "SUBJECT" {
				criteria.Header = []imap.SearchCriteriaHeaderField{{Key: req.SearchField, Value: req.Query}}
			} else {
				criteria.Text = []string{req.Query}
			}
		}
		result, e := c.RawClient().UIDSearch(criteria, nil).Wait()
		if e != nil {
			return fail("search_failed")
		}
		ids := result.AllUIDs()
		sort.Slice(ids, func(i, j int) bool {
			if req.Oldest {
				return ids[i] < ids[j]
			}
			return ids[i] > ids[j]
		})
		n := 0
		matched := 0
		for _, uid := range ids {
			if (req.Before > 0 && uint32(uid) >= req.Before) || uint32(uid) <= req.After {
				continue
			}
			matched++
			if n >= limit {
				continue
			}
			uidset.AddNum(uid)
			n++
		}
		if n == 0 {
			return ok(map[string]any{"validity": sel.UIDValidity, "messages": []Header{}, "total": 0, "more": false})
		}
		rows, e := fetchHeaders(c, uidset)
		if e != nil {
			return fail("fetch_failed")
		}
		if req.Oldest {
			sort.Slice(rows, func(i, j int) bool { return rows[i].UID < rows[j].UID })
		}
		return ok(map[string]any{"validity": sel.UIDValidity, "messages": rows, "total": matched, "more": matched > n})
	} else {
		if sel.NumMessages == 0 {
			return ok(map[string]any{"validity": sel.UIDValidity, "messages": []Header{}, "total": 0})
		}
		lo := uint32(1)
		if sel.NumMessages > 100 {
			lo = sel.NumMessages - 99
		}
		var nums imap.SeqSet
		nums.AddRange(lo, sel.NumMessages)
		rows, e := fetchHeaders(c, nums)
		if e != nil {
			return fail("fetch_failed")
		}
		return ok(map[string]any{"validity": sel.UIDValidity, "messages": rows, "total": sel.NumMessages})
	}
	rows, e := fetchHeaders(c, uidset)
	if e != nil {
		return fail("fetch_failed")
	}
	return ok(map[string]any{"validity": sel.UIDValidity, "messages": rows, "total": sel.NumMessages})
}
func fetchHeaders(c *ai.Client, set imap.NumSet) ([]Header, error) {
	data, e := c.RawClient().Fetch(set, &imap.FetchOptions{UID: true, Envelope: true, Flags: true, InternalDate: true, RFC822Size: true, BodyStructure: &imap.FetchItemBodyStructure{Extended: true}}).Collect()
	if e != nil {
		return nil, e
	}
	rows := make([]Header, 0, len(data))
	for _, m := range data {
		deleted := false
		for _, f := range m.Flags {
			if f == imap.FlagDeleted {
				deleted = true
			}
		}
		if deleted {
			continue
		}
		h := Header{UID: uint32(m.UID), Size: m.RFC822Size, Date: m.InternalDate.Format(time.RFC3339), InternalDate: m.InternalDate.Format(time.RFC3339)}
		if m.Envelope != nil {
			v := m.Envelope
			h.From = addresses(v.From)
			h.To = addresses(v.To)
			h.Subject = v.Subject
			h.MessageID = v.MessageID
			h.InReplyTo = v.InReplyTo
			if !v.Date.IsZero() {
				h.Date = v.Date.Format(time.RFC3339)
			}
		}
		for _, f := range m.Flags {
			if f == imap.FlagSeen {
				h.Seen = true
			}
			if f == imap.FlagFlagged {
				h.Flagged = true
			}
		}
		if m.BodyStructure != nil {
			m.BodyStructure.Walk(func(_ []int, part imap.BodyStructure) bool {
				if part.Disposition() != nil && strings.EqualFold(part.Disposition().Value, "attachment") {
					h.Attach = true
				}
				return true
			})
		}
		rows = append(rows, h)
	}
	sort.Slice(rows, func(i, j int) bool { return rows[i].UID > rows[j].UID })
	return rows, nil
}
func selectUID(c *ai.Client, r Request, readonly bool) error {
	if !safe(r.Folder, 1000) || r.UID == 0 || r.Validity == 0 {
		return errors.New("invalid_ref")
	}
	sel, e := c.RawClient().Select(r.Folder, &imap.SelectOptions{ReadOnly: readonly}).Wait()
	if e != nil || sel.UIDValidity != r.Validity {
		return errors.New("stale_ref")
	}
	if !readonly {
		var set imap.UIDSet
		set.AddNum(imap.UID(r.UID))
		matches, err := c.RawClient().Fetch(set, &imap.FetchOptions{UID: true}).Collect()
		if err != nil || len(matches) != 1 || matches[0].UID != imap.UID(r.UID) {
			return errors.New("stale_ref")
		}
	}
	return nil
}
func rawMessage(c *ai.Client, r Request) Response {
	if selectUID(c, r, true) != nil {
		return fail("stale_message")
	}
	var u imap.UIDSet
	u.AddNum(imap.UID(r.UID))
	size, e := c.RawClient().Fetch(u, &imap.FetchOptions{UID: true, RFC822Size: true}).Collect()
	if e != nil || len(size) != 1 {
		return fail("not_found")
	}
	if size[0].RFC822Size > maxRaw {
		return fail("message_too_large")
	}
	section := &imap.FetchItemBodySection{Peek: true, Partial: &imap.SectionPartial{Offset: 0, Size: maxRaw + 1}}
	data, e := c.RawClient().Fetch(u, &imap.FetchOptions{UID: true, BodySection: []*imap.FetchItemBodySection{section}}).Collect()
	if e != nil || len(data) != 1 {
		return fail("fetch_failed")
	}
	raw := data[0].FindBodySection(section)
	if len(raw) == 0 || len(raw) > maxRaw || int64(len(raw)) < size[0].RFC822Size {
		return fail("message_too_large_or_incomplete")
	}
	return ok(map[string]any{"raw": base64.StdEncoding.EncodeToString(raw)})
}
func makeMessage(r Request) Response {
	m := r.Message
	if m.From.Address != r.Account.Address || !addr(m.From.Address) || !safe(m.Subject, 998) && m.Subject != "" {
		return fail("invalid_message")
	}
	if len(m.AllRecipients()) == 0 || len(m.AllRecipients()) > 100 {
		return fail("invalid_recipients")
	}
	for _, v := range m.AllRecipients() {
		if !addr(v) {
			return fail("invalid_recipients")
		}
	}
	if m.ReplyTo != nil && !addr(m.ReplyTo.Address) {
		return fail("invalid_recipients")
	}
	if m.RequestReadReceipt || m.SignMessage || m.EncryptMessage || m.PGPSignMessage || m.PGPEncryptMessage {
		return fail("unsupported_option")
	}
	if len(m.InReplyTo) > 512 || strings.ContainsAny(m.InReplyTo, "\r\n") {
		return fail("invalid_message")
	}
	for _, ref := range m.References {
		if len(ref) > 512 || strings.ContainsAny(ref, "\r\n") {
			return fail("invalid_message")
		}
	}
	n := len(m.TextBody) + len(m.HTMLBody)
	for _, att := range m.Attachments {
		n += len(att.Content) + len(att.ContentBase64)
		if !safe(att.Filename, 255) || strings.ContainsAny(att.Filename, "/\\") {
			return fail("invalid_attachment")
		}
	}
	if n > maxRaw/2 {
		return fail("message_too_large")
	}
	raw, e := m.ToRFC822()
	if e != nil || len(raw) > maxRaw {
		return fail("compose_failed")
	}
	parsed, e := mail.ReadMessage(bytes.NewReader(raw))
	if e != nil {
		return fail("compose_failed")
	}
	return ok(map[string]any{"raw": base64.StdEncoding.EncodeToString(raw), "message_id": parsed.Header.Get("Message-ID"), "recipients": m.AllRecipients()})
}
func decodeRaw(r Request) ([]byte, error) {
	raw, e := base64.StdEncoding.DecodeString(r.Raw)
	if e != nil || len(raw) == 0 || len(raw) > maxRaw {
		return nil, errors.New("invalid_raw")
	}
	m, e := mail.ReadMessage(bytes.NewReader(raw))
	if e != nil {
		return nil, e
	}
	from, e := mail.ParseAddress(m.Header.Get("From"))
	if e != nil || from.Address != r.Account.Address {
		return nil, errors.New("invalid_from")
	}
	if m.Header.Get("Message-ID") == "" || (r.Op == "send" && m.Header.Get("Bcc") != "") {
		return nil, errors.New("invalid_header")
	}
	return raw, nil
}
func handle(r Request) Response {
	if r.Protocol != protocol {
		return fail("protocol_mismatch")
	}
	if r.Op == "hello" {
		return ok(map[string]any{"protocol": protocol, "engine": "Aerion", "goos": runtime.GOOS, "goarch": runtime.GOARCH, "upstream": "3132e0a3d6a56676440e35710e8eae9f42b67fff", "capabilities": []string{"folders", "list", "search", "read", "flags", "move", "append_draft", "compose", "send", "folder_create", "folder_rename", "copy", "delete_trash", "crypto_import", "crypto_protect", "crypto_open"}})
	}
	if !validAccount(r.Account) {
		return fail("invalid_account")
	}
	if r.Op == "crypto_import" || r.Op == "crypto_protect" || r.Op == "crypto_open" {
		return cryptoHandle(r)
	}
	if r.Op == "compose" {
		return makeMessage(r)
	}
	if r.Op == "secret.set" {
		if len(r.Password) == 0 || len(r.Password) > 8192 {
			return fail("invalid_secret")
		}
		if runtime.GOOS == "darwin" && !macSecretFits(r.Account.Key, r.Password) {
			return fail("invalid_secret")
		}
		if keyring.Set(keyService, r.Account.Key, r.Password) != nil {
			return fail("vault_unavailable")
		}
		// The macOS security CLI may exit successfully even if an interactive
		// subcommand failed. Confirm the storage operation before proceeding.
		if runtime.GOOS == "darwin" {
			stored, err := keyring.Get(keyService, r.Account.Key)
			if err != nil || stored != r.Password {
				return fail("vault_unavailable")
			}
		}
		return ok(nil)
	}
	if r.Op == "secret.delete" {
		if e := keyring.Delete(keyService, r.Account.Key); e != nil && e != keyring.ErrNotFound {
			return fail("vault_unavailable")
		}
		return ok(nil)
	}
	secret := r.AccessToken
	var e error
	if secret != "" {
		if r.Account.Auth != "oauth2" || !safe(secret, 32768) {
			return fail("invalid_secret")
		}
		google := r.Account.IMAPHost == "imap.gmail.com" && r.Account.SMTPHost == "smtp.gmail.com"
		microsoft := (r.Account.IMAPHost == "outlook.office365.com" || r.Account.IMAPHost == "outlook.office.com") &&
			(r.Account.SMTPHost == "smtp.office365.com" || r.Account.SMTPHost == "smtp-mail.outlook.com")
		if !google && !microsoft {
			return fail("invalid_account")
		}
	} else {
		secret, e = keyring.Get(keyService, r.Account.Key)
		if e != nil {
			return fail("credential_missing")
		}
	}
	if r.Op == "send" {
		raw, e := decodeRaw(r)
		if e != nil || len(r.Recipients) == 0 || len(r.Recipients) > 100 {
			return fail("invalid_message")
		}
		for _, v := range r.Recipients {
			if !addr(v) {
				return fail("invalid_recipients")
			}
		}
		c, e := smtpClient(r.Account, secret)
		if e != nil {
			return ok(map[string]any{"state": "not_sent", "sent_copy": false})
		}
		defer c.Close()
		if e = c.SendMail(r.Account.Address, r.Recipients, raw); e != nil {
			return ok(map[string]any{"state": "unknown", "sent_copy": false})
		}
		copied := false
		if r.SentFolder != "" && safe(r.SentFolder, 1000) {
			if im, e := imapClient(r.Account, secret); e == nil {
				_, e = im.AppendMessage(r.SentFolder, []imap.Flag{imap.FlagSeen}, time.Now(), raw)
				copied = e == nil
				im.Close()
			}
		}
		return ok(map[string]any{"state": "accepted", "sent_copy": copied})
	}
	c, e := imapClient(r.Account, secret)
	if e != nil {
		return fail("connection_or_auth")
	}
	defer c.Close()
	if r.Op == "test" {
		sm, err := smtpClient(r.Account, secret)
		if err != nil {
			return fail("smtp_connection_or_auth")
		}
		sm.Close()
		return ok(map[string]any{"imap": true, "smtp": true})
	}
	switch r.Op {
	case "folders":
		list, e := c.ListMailboxes()
		if e != nil {
			return fail("list_failed")
		}
		rows := []map[string]any{}
		for _, m := range list {
			rows = append(rows, map[string]any{"name": m.Name, "type": m.Type, "delimiter": m.Delimiter, "attributes": m.Attributes})
		}
		return ok(rows)
	case "list":
		if !safe(r.Folder, 1000) || len(r.Query) > 300 || strings.ContainsAny(r.Query, "\r\n") {
			return fail("invalid_query")
		}
		return headerList(c, r)
	case "read":
		return rawMessage(c, r)
	case "flag":
		if selectUID(c, r, false) != nil {
			return fail("stale_message")
		}
		if r.Flag != "seen" && r.Flag != "flagged" {
			return fail("invalid_flag")
		}
		flag := imap.FlagSeen
		if r.Flag == "flagged" {
			flag = imap.FlagFlagged
		}
		if r.Enable {
			e = c.AddMessageFlags([]imap.UID{imap.UID(r.UID)}, []imap.Flag{flag})
		} else {
			e = c.RemoveMessageFlags([]imap.UID{imap.UID(r.UID)}, []imap.Flag{flag})
		}
		if e != nil {
			return fail("action_failed")
		}
		return ok(nil)
	case "move":
		if selectUID(c, r, false) != nil || !safe(r.Destination, 1000) || r.Folder == r.Destination {
			return fail("invalid_move")
		}
		// Only actual UID MOVE. Do not copy+EXPUNGE all deleted messages.
		if !c.HasCap(imap.CapMove) {
			return fail("move_unsupported")
		}
		var u imap.UIDSet
		u.AddNum(imap.UID(r.UID))
		_, e = c.RawClient().Move(u, r.Destination).Wait()
		if e != nil {
			return fail("action_unknown")
		}
		return ok(nil)
	case "copy", "delete_trash":
		return copyOrDelete(c, r)
	case "append_draft":
		raw, e := decodeRaw(r)
		if e != nil || !safe(r.Folder, 1000) {
			return fail("invalid_message")
		}
		_, e = c.AppendMessage(r.Folder, []imap.Flag{imap.FlagDraft}, time.Now(), raw)
		if e != nil {
			return fail("action_unknown")
		}
		return ok(nil)
	case "folder_create":
		if !safe(r.Folder, 1000) {
			return fail("invalid_folder")
		}
		if c.RawClient().Create(r.Folder, nil).Wait() != nil {
			return fail("action_failed")
		}
		return ok(nil)
	case "folder_rename":
		if !safe(r.Folder, 1000) || !safe(r.Destination, 1000) || strings.EqualFold(r.Folder, "INBOX") {
			return fail("invalid_folder")
		}
		if c.RawClient().Rename(r.Folder, r.Destination, nil).Wait() != nil {
			return fail("action_unknown")
		}
		return ok(nil)
	}
	return fail("unknown_operation")
}
func copyOrDelete(c *ai.Client, r Request) Response {
	var e error
	switch r.Op {
	case "copy":
		if selectUID(c, r, false) != nil || !safe(r.Destination, 1000) || r.Folder == r.Destination {
			return fail("invalid_move")
		}
		var set imap.UIDSet
		set.AddNum(imap.UID(r.UID))
		if _, e = c.RawClient().Copy(set, r.Destination).Wait(); e != nil {
			return fail("action_unknown")
		}
		return ok(nil)
	case "delete_trash":
		// Never issue an ordinary/global EXPUNGE. Server must identify trash.
		folders, e := c.ListMailboxes()
		if e != nil {
			return fail("folder_unavailable")
		}
		trash := false
		for _, f := range folders {
			if f.Name != r.Folder {
				continue
			}
			// Special-use flag is authoritative, otherwise exact common names only.
			for _, attr := range f.Attributes {
				if string(attr) == "\\Trash" {
					trash = true
				}
			}
			switch strings.ToLower(f.Name) {
			case "trash", "deleted items", "deleted messages", "papierkorb", "[gmail]/trash", "[gmail]/papierkorb", "bin":
				trash = true
			}
		}
		if !trash || !c.HasCap(imap.CapUIDPlus) {
			return fail("delete_unsupported")
		}
		if selectUID(c, r, false) != nil {
			return fail("stale_message")
		}
		if e := c.AddMessageFlags([]imap.UID{imap.UID(r.UID)}, []imap.Flag{imap.FlagDeleted}); e != nil {
			return fail("action_unknown")
		}
		var set imap.UIDSet
		set.AddNum(imap.UID(r.UID))
		if e := c.RawClient().UIDExpunge(set).Close(); e != nil {
			return fail("action_unknown")
		}
		return ok(nil)
	}
	return fail("unknown_operation")
}
func main() {
	_ = logging.Init(logging.Config{Level: "fatal"})
	r := bufio.NewReader(io.LimitReader(os.Stdin, maxInput+1))
	raw, e := io.ReadAll(r)
	resp := fail("invalid_request")
	if e == nil && len(raw) <= maxInput {
		var req Request
		dec := json.NewDecoder(bytes.NewReader(raw))
		dec.DisallowUnknownFields()
		if dec.Decode(&req) == nil {
			var extra any
			if dec.Decode(&extra) == io.EOF {
				resp = handle(req)
			}
		}
	}
	if e = json.NewEncoder(os.Stdout).Encode(resp); e != nil {
		fmt.Fprintln(os.Stderr, "response failed")
	}
}
