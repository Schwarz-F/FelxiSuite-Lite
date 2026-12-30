// Bounded exact UID historical/read-only subject/from/to search transport.
package main

import (
	"crypto/tls"
	imap "github.com/emersion/go-imap/v2"
	ai "github.com/hkdb/aerion/internal/imap"
	"sort"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

const historyWindow uint32 = 2048

type HistoryPage struct {
	Validity   uint32        `json:"validity"`
	Total      uint32        `json:"total"`
	Low        uint32        `json:"low"`
	High       uint32        `json:"high"`
	NextBefore uint32        `json:"next_before"`
	Messages   []InboxHeader `json:"messages"`
}

func validHistoryQuery(q string) bool {
	if len(q) > 200 || !utf8.ValidString(q) || strings.TrimSpace(q) != q {
		return false
	}
	for _, r := range q {
		if unicode.IsControl(r) || unicode.Is(unicode.Cf, r) || r == ' ' || r == ' ' || r == '�' {
			return false
		}
	}
	return true
}

func boundedSearchUIDs(data *imap.SearchData, lo, hi uint32) ([]imap.UID, bool) {
	if data == nil {
		return nil, false
	}
	if data.All == nil {
		return []imap.UID{}, true
	}
	set, ok := data.All.(imap.UIDSet)
	if !ok || len(set) > int(historyWindow) {
		return nil, false
	}
	var previous uint32
	for _, r := range set {
		start, stop := uint32(r.Start), uint32(r.Stop)
		if start < lo || stop > hi || start > stop || start <= previous {
			return nil, false
		}
		previous = stop
	}
	nums, ok := set.Nums()
	if !ok || len(nums) > int(historyWindow) {
		return nil, false
	}
	sort.Slice(nums, func(i, j int) bool { return nums[i] > nums[j] })
	return nums, true
}

func historyPage(r Request, tlsConfig *tls.Config) Response {
	if r.Protocol != protocol || r.Op != "imap_history_page" || !validFolderName(r.Folder) || folderIdentity(r.Folder) != r.Folder ||
		!validHistoryQuery(r.Query) || (r.BeforeUID == 0) != (r.Validity == 0) || r.BeforeUID == 1 || r.UID != 0 || r.Seen != nil ||
		r.Raw != "" || r.Sender != "" || r.Recipient != "" || !safe(r.Host, 253) || strings.ContainsAny(r.Host, " /\\@?#\t\r\n") ||
		r.Port < 1 || r.Port > 65535 || (r.Security != "tls" && r.Security != "starttls") || !safe(r.Username, 512) || !safe(r.Password, 8192) {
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
	sel, e := c.RawClient().Select(r.Folder, &imap.SelectOptions{ReadOnly: true}).Wait()
	if e != nil || sel.UIDValidity == 0 || sel.UIDNext == 0 {
		return Response{Code: "inbox_unavailable"}
	}
	before := uint32(sel.UIDNext)
	if r.Validity != 0 {
		if r.Validity != sel.UIDValidity || r.BeforeUID > before {
			return Response{Code: "stale_message"}
		}
		before = r.BeforeUID
	}
	result := HistoryPage{Validity: sel.UIDValidity, Total: sel.NumMessages, Messages: []InboxHeader{}}
	if before == 1 {
		if sel.NumMessages != 0 {
			return Response{Code: "fetch_failed"}
		}
		return Response{OK: true, History: &result}
	}
	hi := before - 1
	lo := uint32(1)
	if hi >= historyWindow {
		lo = hi - historyWindow + 1
	}
	result.Low = lo
	result.High = hi
	var u imap.UIDSet
	u.AddRange(imap.UID(lo), imap.UID(hi))
	criteria := &imap.SearchCriteria{UID: []imap.UIDSet{u}, NotFlag: []imap.Flag{imap.FlagDeleted}}
	if r.Query != "" {
		subject := imap.SearchCriteria{Header: []imap.SearchCriteriaHeaderField{{Key: "Subject", Value: r.Query}}}
		from := imap.SearchCriteria{Header: []imap.SearchCriteriaHeaderField{{Key: "From", Value: r.Query}}}
		to := imap.SearchCriteria{Header: []imap.SearchCriteriaHeaderField{{Key: "To", Value: r.Query}}}
		criteria.Or = [][2]imap.SearchCriteria{{subject, {Or: [][2]imap.SearchCriteria{{from, to}}}}}
	}
	search, e := c.RawClient().UIDSearch(criteria, nil).Wait()
	if e != nil {
		return Response{Code: "search_failed"}
	}
	ids, ok := boundedSearchUIDs(search, lo, hi)
	if !ok || uint64(len(ids)) > uint64(sel.NumMessages) {
		return Response{Code: "search_failed"}
	}
	if len(ids) > inboxLimit {
		ids = ids[:inboxLimit]
		result.NextBefore = uint32(ids[len(ids)-1])
	} else if lo > 1 {
		result.NextBefore = lo
	}
	if len(ids) == 0 {
		return Response{OK: true, History: &result}
	}
	fetch := imap.UIDSetNum(ids...)
	rows, e := c.RawClient().Fetch(fetch, &imap.FetchOptions{UID: true, Envelope: true, Flags: true, InternalDate: true, RFC822Size: true}).Collect()
	if e != nil || len(rows) != len(ids) {
		return Response{Code: "stale_message"}
	}
	expected := map[uint32]bool{}
	for _, uid := range ids {
		expected[uint32(uid)] = true
	}
	for _, m := range rows {
		uid := uint32(m.UID)
		if !expected[uid] || m.InternalDate.IsZero() || m.RFC822Size < 0 {
			return Response{Code: "stale_message"}
		}
		delete(expected, uid)
		row := InboxHeader{UID: uid, Date: m.InternalDate.Format(time.RFC3339), Size: m.RFC822Size}
		if m.Envelope != nil {
			row.From = inboxFrom(m.Envelope.From)
			row.Subject = inboxText(m.Envelope.Subject, 500)
		}
		for _, flag := range m.Flags {
			if flag == imap.FlagDeleted {
				return Response{Code: "stale_message"}
			}
			if flag == imap.FlagSeen {
				row.Seen = true
			}
		}
		result.Messages = append(result.Messages, row)
	}
	sort.Slice(result.Messages, func(i, j int) bool { return result.Messages[i].UID > result.Messages[j].UID })
	return Response{OK: true, History: &result}
}
