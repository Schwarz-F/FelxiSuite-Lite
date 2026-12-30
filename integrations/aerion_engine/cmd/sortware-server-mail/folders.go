// Read-only bounded IMAP folder discovery; never SELECT, FETCH or STORE.
package main

import (
	"crypto/tls"
	"sort"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	imap "github.com/emersion/go-imap/v2"
	ai "github.com/hkdb/aerion/internal/imap"
)

const folderLimit = 200
const folderNameLimit = 512

// No raw extension attributes or provider diagnostics cross the pipe.
var folderAttributes = map[string]string{
	`\noselect`: `\Noselect`, `\nonexistent`: `\NonExistent`, `\noinferiors`: `\Noinferiors`,
	`\haschildren`: `\HasChildren`, `\hasnochildren`: `\HasNoChildren`, `\marked`: `\Marked`,
	`\unmarked`: `\Unmarked`, `\subscribed`: `\Subscribed`, `\remote`: `\Remote`,
	`\all`: `\All`, `\archive`: `\Archive`, `\drafts`: `\Drafts`, `\flagged`: `\Flagged`,
	`\junk`: `\Junk`, `\sent`: `\Sent`, `\trash`: `\Trash`, `\important`: `\Important`,
}

type FolderEntry struct {
	Name       string   `json:"name"`
	Delimiter  *string  `json:"delimiter"`
	Selectable bool     `json:"selectable"`
	Attributes []string `json:"attributes"`
}
type FolderResult struct {
	Items []FolderEntry `json:"items"`
}

func folderRune(r rune) bool {
	return r != utf8.RuneError && !unicode.IsControl(r) && !unicode.Is(unicode.Cf, r) && !unicode.Is(unicode.Zl, r) && !unicode.Is(unicode.Zp, r)
}
func validFolderName(value string) bool {
	if len(value) == 0 || len(value) > folderNameLimit || !utf8.ValidString(value) || strings.TrimSpace(value) == "" {
		return false
	}
	for _, r := range value {
		if !folderRune(r) {
			return false
		}
	}
	return true
}
func folderIdentity(name string) string {
	// IMAP treats only the 5 exact ASCII INBOX letters case-insensitively.
	if len(name) == 5 && strings.EqualFold(name, "INBOX") {
		return "INBOX"
	}
	return name
}
func folderEntry(row *imap.ListData) (FolderEntry, bool) {
	result := FolderEntry{Attributes: []string{}, Selectable: true}
	if row == nil || !validFolderName(row.Mailbox) || len(row.Attrs) > 32 {
		return result, false
	}
	result.Name = folderIdentity(row.Mailbox)
	if row.Delim != 0 {
		if !utf8.ValidRune(row.Delim) || !folderRune(row.Delim) {
			return result, false
		}
		delimiter := string(row.Delim)
		result.Delimiter = &delimiter
	}
	seen := map[string]bool{}
	for _, a := range row.Attrs {
		if attr, ok := folderAttributes[strings.ToLower(string(a))]; ok {
			if seen[attr] {
				return result, false
			}
			seen[attr] = true
			result.Attributes = append(result.Attributes, attr)
		}
	}
	if seen[`\HasChildren`] && seen[`\HasNoChildren`] || seen[`\Marked`] && seen[`\Unmarked`] {
		return result, false
	}
	result.Selectable = !(seen[`\Noselect`] || seen[`\NonExistent`] || seen[`\Remote`])
	sort.Strings(result.Attributes)
	return result, true
}

func discoverFolders(r Request, tlsConfig *tls.Config) Response {
	if r.Protocol != protocol || r.Op != "imap_folders" || !safe(r.Host, 253) || strings.ContainsAny(r.Host, " /\\@?#\t\r\n") || r.Port < 1 || r.Port > 65535 ||
		(r.Security != "tls" && r.Security != "starttls") || !safe(r.Username, 512) || !safe(r.Password, 8192) || r.Raw != "" || r.Sender != "" || r.Recipient != "" || r.Folder != "" || r.UID != 0 || r.Validity != 0 || r.Seen != nil {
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
	// If the server exceeds our bounded contract, immediately close the raw
	// socket rather than draining an unlimited LIST stream or waiting for LOGOUT.
	defer c.RawClient().Close()
	if c.Login() != nil {
		return Response{Code: "connection_or_auth"}
	}
	// Fixed LIST pattern: no caller-supplied mailbox, pattern or reference.
	cmd := c.RawClient().List("", "*", nil)
	finished := false
	// go-imap Close waits for its decoder; unblock a decoder parked on the
	// bounded LIST channel before socket closure. No results are retained.
	defer func() {
		if !finished {
			go func() { _ = cmd.Close() }()
		}
	}()
	items := []FolderEntry{}
	seen := map[string]bool{}
	for row := cmd.Next(); row != nil; row = cmd.Next() {
		if len(items) >= folderLimit {
			return Response{Code: "folder_limit"}
		}
		entry, ok := folderEntry(row)
		if !ok || seen[entry.Name] {
			return Response{Code: "invalid_folders"}
		}
		seen[entry.Name] = true
		items = append(items, entry)
	}
	err := cmd.Close()
	finished = true
	if err != nil {
		return Response{Code: "folders_unavailable"}
	}
	// Do not invent INBOX or classify folders from display names. Sort only.
	sort.Slice(items, func(i, j int) bool {
		if items[i].Name == "INBOX" {
			return true
		}
		if items[j].Name == "INBOX" {
			return false
		}
		return items[i].Name < items[j].Name
	})
	return Response{OK: true, Folders: &FolderResult{Items: items}}
}
