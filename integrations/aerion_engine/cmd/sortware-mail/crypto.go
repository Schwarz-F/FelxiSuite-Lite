package main

// Local crypto bridge; input keys only on the inherited pipe, no network.
import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"github.com/hkdb/aerion/internal/pgp"
	"github.com/hkdb/aerion/internal/smime"
	"github.com/rs/zerolog"
	"net/mail"
	"strings"
)

func cryptoHandle(r Request) Response {
	if r.CryptoMode != "pgp" && r.CryptoMode != "smime" {
		return fail("crypto_mode")
	}
	raw, e := base64.StdEncoding.DecodeString(r.Raw)
	if e != nil || len(raw) == 0 || len(raw) > maxRaw {
		return fail("invalid_raw")
	}
	if r.Op == "crypto_import" {
		if len(raw) > 1024*1024 {
			return fail("message_too_large")
		}
		if r.CryptoMode == "pgp" {
			if r.CryptoOwn {
				priv, pub, k, e := pgp.ImportKey(raw, r.Password)
				if e != nil || priv == "" || !hasEmail(k.Emails, r.Account.Address) {
					return fail("crypto_identity")
				}
				return ok(map[string]any{"email": r.Account.Address, "public": pub, "private": priv, "fingerprint": k.Fingerprint, "emails": k.Emails})
			}
			pub, k, e := pgp.ImportPublicKey(raw)
			if e != nil || !hasEmail(k.Emails, r.CryptoEmail) {
				return fail("crypto_identity")
			}
			return ok(map[string]any{"email": r.CryptoEmail, "public": pub, "fingerprint": k.Fingerprint, "emails": k.Emails})
		}
		if r.CryptoOwn {
			priv, pub, c, e := smime.ImportPKCS12(raw, r.Password)
			if e != nil || !strings.EqualFold(c.Email, r.Account.Address) {
				return fail("crypto_identity")
			}
			return ok(map[string]any{"email": r.Account.Address, "public": pub, "private": string(priv), "fingerprint": c.Fingerprint})
		}
		pub, c, e := smime.ImportPublic(raw)
		if e != nil || !strings.EqualFold(c.Email, r.CryptoEmail) {
			return fail("crypto_identity")
		}
		return ok(map[string]any{"email": r.CryptoEmail, "public": pub, "fingerprint": c.Fingerprint})
	}
	if r.Op == "crypto_protect" {
		if !r.CryptoSign && !r.CryptoEncrypt {
			return fail("crypto_mode")
		}
		// The authoritative SMTP envelope is passed separately. All recipients must have keys.
		if _, e = decodeRaw(r); e != nil {
			return fail("invalid_raw")
		}
		if len(r.Recipients) < 1 || len(r.Recipients) > 100 {
			return fail("invalid_recipients")
		}
		for _, address := range r.Recipients {
			if !addr(address) {
				return fail("invalid_recipients")
			}
		}
		if r.CryptoMode == "pgp" {
			var own pgp.KeyMaterial
			var peers []pgp.KeyMaterial
			if json.Unmarshal(r.CryptoKey, &own) != nil || json.Unmarshal(r.CryptoPeers, &peers) != nil {
				return fail("crypto_key")
			}
			raw, e = pgp.Protect(r.Account.ID, r.Account.Address, raw, r.Recipients, own, peers, r.CryptoSign, r.CryptoEncrypt)
		} else {
			var own smime.KeyMaterial
			var peers []smime.KeyMaterial
			if json.Unmarshal(r.CryptoKey, &own) != nil || json.Unmarshal(r.CryptoPeers, &peers) != nil {
				return fail("crypto_key")
			}
			raw, e = smime.Protect(r.Account.ID, r.Account.Address, raw, r.Recipients, own, peers, r.CryptoSign, r.CryptoEncrypt)
		}
		if e != nil || len(raw) > maxRaw {
			return fail("crypto_failed")
		}
		return ok(map[string]any{"raw": base64.StdEncoding.EncodeToString(raw)})
	}
	outer, e := mail.ReadMessage(bytes.NewReader(raw))
	if e != nil {
		return fail("invalid_raw")
	}
	encrypted := false
	status := ""
	signer := ""
	subject := ""
	if r.CryptoMode == "pgp" {
		var own pgp.KeyMaterial
		var peers []pgp.KeyMaterial
		if json.Unmarshal(r.CryptoKey, &own) != nil || json.Unmarshal(r.CryptoPeers, &peers) != nil {
			return fail("crypto_key")
		}
		s := pgp.NewMemoryStore(r.Account.ID, own, peers)
		decoded, enc, err := pgp.NewDecryptor(s, s, zerolog.Nop()).DecryptMessage(r.Account.ID, r.Account.Address, raw)
		if err != nil {
			return fail("crypto_decrypt")
		}
		if enc {
			raw = decoded
			encrypted = true
			var ph pgp.ProtectedHeaders
			raw, ph = pgp.StripProtectedHeaders(raw)
			subject = ph.Subject
		}
		result, unwrapped := pgp.NewVerifier(s, zerolog.Nop()).VerifyAndUnwrap(raw)
		if result != nil {
			status = string(result.Status)
			signer = result.SignerEmail
			if status == "signed" {
				from, _ := mail.ParseAddress(outer.Header.Get("From"))
				if from == nil || !hasEmail(result.SignerEmails, from.Address) {
					status = "signer_mismatch"
				}
			}
			if len(unwrapped) > 0 {
				raw = unwrapped
				var ph pgp.ProtectedHeaders
				raw, ph = pgp.StripProtectedHeaders(raw)
				if ph.Subject != "" {
					subject = ph.Subject
				}
			}
		}
	} else {
		var own smime.KeyMaterial
		var peers []smime.KeyMaterial
		if json.Unmarshal(r.CryptoKey, &own) != nil || json.Unmarshal(r.CryptoPeers, &peers) != nil {
			return fail("crypto_key")
		}
		s := smime.NewMemoryStore(r.Account.ID, own, peers)
		decoded, enc, err := smime.NewDecryptor(s, s, zerolog.Nop()).DecryptMessage(r.Account.ID, r.Account.Address, raw)
		if err != nil {
			return fail("crypto_decrypt")
		}
		if enc {
			raw = decoded
			encrypted = true
		}
		result, unwrapped := smime.NewVerifier(s, zerolog.Nop()).VerifyAndUnwrap(raw)
		if result != nil {
			status = string(result.Status)
			signer = result.SignerEmail
			if status == "signed" {
				from, _ := mail.ParseAddress(outer.Header.Get("From"))
				if from == nil || !strings.EqualFold(from.Address, signer) {
					status = "signer_mismatch"
				}
			}
			if len(unwrapped) > 0 {
				raw = unwrapped
			}
		}
	}
	if len(raw) > maxRaw {
		return fail("message_too_large")
	}
	return ok(map[string]any{"raw": base64.StdEncoding.EncodeToString(raw), "encrypted": encrypted, "signature": status, "signer": signer, "subject": subject})
}
func hasEmail(emails []string, address string) bool {
	for _, a := range emails {
		if strings.EqualFold(a, address) {
			return true
		}
	}
	return false
}
