package pgp

// Sortware adapter: ephemeral, account-bound key material only. No Aerion database.
import (
	"fmt"
	"github.com/rs/zerolog"
	"strings"
	"time"
)

type KeyMaterial struct {
	Email   string `json:"email"`
	Public  string `json:"public"`
	Private string `json:"private,omitempty"`
}
type Store struct {
	own     KeyMaterial
	peers   []KeyMaterial
	account string
}
type PrivateKeySource interface{ GetPGPPrivateKey(string) ([]byte, error) }

func NewMemoryStore(account string, own KeyMaterial, peers []KeyMaterial) *Store {
	return &Store{own: own, peers: peers, account: account}
}
func parseMaterial(m KeyMaterial) (*Key, error) {
	e, err := ParseArmoredKey(m.Public)
	if err != nil || len(e) != 1 || !KeyHasEmail(e[0], m.Email) || IsKeyExpired(e[0]) {
		return nil, fmt.Errorf("invalid key identity")
	}
	k := ExtractKeyMetadata(e[0])
	k.ID = k.Fingerprint
	return k, nil
}
func (s *Store) IdentityKey(account, email string) (*Key, string, error) {
	if account != s.account || !strings.EqualFold(email, s.own.Email) {
		return nil, "", fmt.Errorf("identity mismatch")
	}
	k, e := parseMaterial(s.own)
	return k, s.own.Public, e
}
func (s *Store) GetKeyByEmail(account, email string) (*Key, string, error) {
	return s.IdentityKey(account, email)
}
func (s *Store) GetDefaultKey(account string) (*Key, string, error) {
	return s.IdentityKey(account, s.own.Email)
}
func (s *Store) GetHideSubject(account string) (bool, error) { return true, nil }
func (s *Store) GetSenderKeyArmoreds(emails []string) (map[string]string, error) {
	out := map[string]string{}
	for _, email := range emails {
		for _, m := range append([]KeyMaterial{s.own}, s.peers...) {
			if strings.EqualFold(email, m.Email) {
				if _, e := parseMaterial(m); e == nil {
					out[email] = m.Public
				}
			}
		}
	}
	return out, nil
}
func (s *Store) ListKeys(account string) ([]*Key, error) {
	k, _, e := s.IdentityKey(account, s.own.Email)
	if e != nil {
		return nil, e
	}
	return []*Key{k}, nil
}
func (s *Store) GetPGPPrivateKey(id string) ([]byte, error) {
	k, e := parseMaterial(s.own)
	if e != nil || k.ID != id || s.own.Private == "" {
		return nil, fmt.Errorf("private key missing")
	}
	return []byte(s.own.Private), nil
}
func (s *Store) ListOwnPublicKeys() ([]string, error) {
	if s.own.Public == "" {
		return nil, nil
	}
	return []string{s.own.Public}, nil
}
func (s *Store) ListAllSenderKeys() ([]*SenderKey, error) {
	var out []*SenderKey
	for _, p := range s.peers {
		if k, e := parseMaterial(p); e == nil {
			out = append(out, &SenderKey{ID: k.ID, Email: p.Email, Fingerprint: k.Fingerprint, AddressVerified: true, CollectedAt: time.Now()})
		}
	}
	return out, nil
}
func (s *Store) GetSenderKeyArmored(id string) (string, error) {
	for _, p := range s.peers {
		if k, e := parseMaterial(p); e == nil && id == k.ID {
			return p.Public, nil
		}
	}
	return "", fmt.Errorf("unknown key")
}
func (s *Store) CacheSenderKey(email, armored, source string) error { return nil } // never promote untrusted inbound keys
func Protect(account, email string, raw []byte, recipients []string, own KeyMaterial, peers []KeyMaterial, sign, encrypt bool) ([]byte, error) {
	s := NewMemoryStore(account, own, peers)
	var e error
	if sign {
		raw, e = NewSigner(s, s, zerolog.Nop()).SignMessage(account, email, raw, encrypt)
		if e != nil {
			return nil, e
		}
	}
	if encrypt {
		raw, e = NewEncryptor(s, s, zerolog.Nop()).EncryptMessage(account, email, recipients, raw)
	}
	return raw, e
}
