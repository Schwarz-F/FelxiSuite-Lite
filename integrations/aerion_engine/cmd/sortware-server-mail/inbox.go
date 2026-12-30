// Bounded central INBOX: EXAMINE for reads; only explicit, exact Seen mutation uses SELECT.
package main

import (
	"crypto/tls"
	"encoding/base64"
	"net/mail"
	"sort"
	"strings"
	"time"

	imap "github.com/emersion/go-imap/v2"
	ai "github.com/hkdb/aerion/internal/imap"
)

const maxInboxRaw = 2 * 1024 * 1024
const inboxLimit = 50

type InboxHeader struct {
	UID     uint32 `json:"uid"`
	From    string `json:"from"`
	Subject string `json:"subject"`
	Date    string `json:"date"`
	Size    int64  `json:"size"`
	Seen    bool   `json:"seen"`
}
type InboxResult struct {
	Validity uint32        `json:"validity"`
	Total    uint32        `json:"total"`
	Messages []InboxHeader `json:"messages"`
}
type InboxMessage struct {
	Validity uint32 `json:"validity"`
	UID      uint32 `json:"uid"`
	Raw      string `json:"raw"`
}
type SeenResult struct {
	UID      uint32 `json:"uid"`
	Validity uint32 `json:"validity"`
	Seen     bool   `json:"seen"`
}

func inboxText(s string, limit int) string {
	var b strings.Builder
	for i, r := range []rune(s) {
		if i >= limit {
			break
		}
		if r < 32 || r == 127 {
			r = ' '
		}
		b.WriteRune(r)
	}
	return b.String()
}

func inboxFrom(v []imap.Address) string {
	var all []string
	for _, a := range v {
		if len(all) >= 10 {
			break
		}
		if a.Mailbox != "" && a.Host != "" {
			all = append(all, (&mail.Address{Name: inboxText(a.Name, 120), Address: inboxText(a.Mailbox+"@"+a.Host, 320)}).String())
		}
	}
	return inboxText(strings.Join(all, ", "), 500)
}

func inbox(r Request, tlsConfig *tls.Config) Response {
	mailbox := "INBOX"
	switch r.Op {
	case "imap_folder_list", "imap_folder_read":
		// Only a literal, exact folder from the bound provider LIST cache is
		// accepted by the HTTP caller. Here validate Unicode/length and pass
		// it to the typed IMAP encoder, never format a command string.
		if !validFolderName(r.Folder) || folderIdentity(r.Folder) != r.Folder || r.Seen != nil {
			return Response{Code: "invalid_request"}
		}
		mailbox = r.Folder
		if r.Op == "imap_folder_list" {
			r.Op = "imap_list"
		} else {
			r.Op = "imap_read"
		}
	default:
		if r.Folder != "" {
			return Response{Code: "invalid_request"}
		}
	}
	if r.Protocol != protocol || (r.Op != "imap_list" && r.Op != "imap_read" && r.Op != "imap_seen") ||
		!safe(r.Host, 253) || strings.ContainsAny(r.Host, " /\\@?#\t\r\n") || r.Port < 1 || r.Port > 65535 ||
		(r.Security != "tls" && r.Security != "starttls") || !safe(r.Username, 512) || !safe(r.Password, 8192) ||
		r.Raw != "" || r.Sender != "" || r.Recipient != "" || (r.Op != "imap_list" && (r.UID == 0 || r.Validity == 0)) ||
		(r.Op == "imap_seen") != (r.Seen != nil) ||
		(r.Op == "imap_list" && (r.UID != 0 || r.Validity != 0)) {
		return Response{Code: "invalid_request"}
	}
	cfg := ai.DefaultConfig()
	cfg.Host = r.Host
	cfg.Port = r.Port
	cfg.Security = ai.SecurityType(r.Security)
	cfg.Username = r.Username
	cfg.Password = r.Password
	cfg.ConnectTimeout = 8 * time.Second
	cfg.ReadTimeout = 8 * time.Second
	cfg.WriteTimeout = 8 * time.Second
	if tlsConfig == nil {
		tlsConfig = &tls.Config{ServerName: r.Host, MinVersion: tls.VersionTLS12}
	}
	cfg.TLSConfig = tlsConfig
	c := ai.NewClient(cfg)
	if c.Connect() != nil {
		c.ForceClose()
		return Response{Code: "connection_or_auth"}
	}
	defer c.Close()
	if c.Login() != nil {
		return Response{Code: "connection_or_auth"}
	}
	sel, e := c.RawClient().Select(mailbox, &imap.SelectOptions{ReadOnly: r.Op != "imap_seen"}).Wait()
	if e != nil || sel.UIDValidity == 0 {
		return Response{Code: "inbox_unavailable"}
	}
	if r.Op == "imap_list" {
		result := InboxResult{Validity: sel.UIDValidity, Total: sel.NumMessages, Messages: []InboxHeader{}}
		if sel.NumMessages == 0 {
			return Response{OK: true, Inbox: &result}
		}
		lo := uint32(1)
		if sel.NumMessages > inboxLimit {
			lo = sel.NumMessages - inboxLimit + 1
		}
		var nums imap.SeqSet
		nums.AddRange(lo, sel.NumMessages)
		rows, e := c.RawClient().Fetch(nums, &imap.FetchOptions{UID: true, Envelope: true, Flags: true, InternalDate: true, RFC822Size: true}).Collect()
		if e != nil || len(rows) > inboxLimit {
			return Response{Code: "fetch_failed"}
		}
		seenUID := map[uint32]bool{}
		for _, m := range rows {
			uid := uint32(m.UID)
			if uid == 0 || seenUID[uid] || m.InternalDate.IsZero() || m.RFC822Size < 0 {
				return Response{Code: "fetch_failed"}
			}
			seenUID[uid] = true
			row := InboxHeader{UID: uid, Date: m.InternalDate.Format(time.RFC3339), Size: m.RFC822Size}
			if m.Envelope != nil {
				row.From = inboxFrom(m.Envelope.From)
				row.Subject = inboxText(m.Envelope.Subject, 500)
			}
			deleted := false
			for _, f := range m.Flags {
				if f == imap.FlagSeen {
					row.Seen = true
				}
				if f == imap.FlagDeleted {
					deleted = true
				}
			}
			if !deleted {
				result.Messages = append(result.Messages, row)
			}
		}
		sort.Slice(result.Messages, func(i, j int) bool { return result.Messages[i].UID > result.Messages[j].UID })
		return Response{OK: true, Inbox: &result}
	}
	if sel.UIDValidity != r.Validity {
		return Response{Code: "stale_message"}
	}
	var u imap.UIDSet
	u.AddNum(imap.UID(r.UID))
	size, e := c.RawClient().Fetch(u, &imap.FetchOptions{UID: true, RFC822Size: true, Flags: true}).Collect()
	if e != nil || len(size) != 1 || uint32(size[0].UID) != r.UID {
		return Response{Code: "stale_message"}
	}
	for _, f := range size[0].Flags {
		if f == imap.FlagDeleted {
			return Response{Code: "stale_message"}
		}
	}
	if r.Op == "imap_seen" {
		// A session-only flag would look confirmed until logout but would not
		// persist. Require the mailbox's permanent Seen capability explicitly.
		permanent := false
		for _, flag := range sel.PermanentFlags {
			if flag == imap.FlagSeen {
				permanent = true
			}
		}
		if !permanent {
			return Response{Code: "seen_unconfirmed"}
		}
		// Add/remove only Seen; never replace the mailbox flag set.
		op := imap.StoreFlagsDel
		if *r.Seen {
			op = imap.StoreFlagsAdd
		}
		if c.RawClient().Store(u, &imap.StoreFlags{Op: op, Flags: []imap.Flag{imap.FlagSeen}, Silent: true}, nil).Close() != nil {
			return Response{Code: "seen_unconfirmed"}
		}
		confirmed, e := c.RawClient().Fetch(u, &imap.FetchOptions{UID: true, Flags: true}).Collect()
		if e != nil || len(confirmed) != 1 || uint32(confirmed[0].UID) != r.UID {
			return Response{Code: "seen_unconfirmed"}
		}
		seen := false
		for _, f := range confirmed[0].Flags {
			if f == imap.FlagDeleted {
				return Response{Code: "stale_message"}
			}
			if f == imap.FlagSeen {
				seen = true
			}
		}
		if seen != *r.Seen {
			return Response{Code: "seen_unconfirmed"}
		}
		return Response{OK: true, SeenResult: &SeenResult{UID: r.UID, Validity: r.Validity, Seen: seen}}
	}
	if size[0].RFC822Size <= 0 || size[0].RFC822Size > maxInboxRaw {
		return Response{Code: "message_too_large"}
	}
	section := &imap.FetchItemBodySection{Peek: true, Partial: &imap.SectionPartial{Offset: 0, Size: maxInboxRaw + 1}}
	data, e := c.RawClient().Fetch(u, &imap.FetchOptions{UID: true, BodySection: []*imap.FetchItemBodySection{section}}).Collect()
	if e != nil || len(data) != 1 || uint32(data[0].UID) != r.UID {
		return Response{Code: "stale_message"}
	}
	raw := data[0].FindBodySection(section)
	if int64(len(raw)) != size[0].RFC822Size || len(raw) > maxInboxRaw {
		return Response{Code: "message_incomplete"}
	}
	return Response{OK: true, Message: &InboxMessage{Validity: sel.UIDValidity, UID: r.UID, Raw: base64.StdEncoding.EncodeToString(raw)}}
}
