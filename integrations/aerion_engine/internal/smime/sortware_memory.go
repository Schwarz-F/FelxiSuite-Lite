package smime

// Ephemeral Sortware adapter to the original S/MIME implementation.
import (
	"crypto/x509"
	"encoding/pem"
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
type PrivateKeySource interface{ GetSMIMEPrivateKey(string) ([]byte, error) }

func NewMemoryStore(account string, own KeyMaterial, peers []KeyMaterial) *Store {
	return &Store{own: own, peers: peers, account: account}
}
func ImportPublic(data []byte) (string, *Certificate, error) {
	cert, err := parseCertificateFromPEM(string(data))
	if err != nil {
		cert, err = x509.ParseCertificate(data)
	}
	if err != nil {
		return "", nil, err
	}
	pub := string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: cert.Raw}))
	m, e := parseMaterial(KeyMaterial{Email: extractEmailFromCert(cert), Public: pub})
	return pub, m, e
}
func parseMaterial(m KeyMaterial) (*Certificate, error) {
	c, e := parseCertificateFromPEM(m.Public)
	if e != nil || m.Email == "" || time.Now().Before(c.NotBefore) || time.Now().After(c.NotAfter) || !allowsEmailProtection(c) {
		return nil, fmt.Errorf("invalid certificate")
	}
	found := false
	for _, addr := range c.EmailAddresses {
		if strings.EqualFold(addr, m.Email) {
			found = true
		}
	}
	if !found {
		return nil, fmt.Errorf("certificate email mismatch")
	}
	fp := certificateFingerprint(c.Raw)
	return &Certificate{ID: fp, Email: m.Email, Fingerprint: fp, NotBefore: c.NotBefore, NotAfter: c.NotAfter, Subject: c.Subject.String()}, nil
}
func (s *Store) IdentityCertificate(account, email string) (*Certificate, string, error) {
	if account != s.account || !strings.EqualFold(email, s.own.Email) {
		return nil, "", fmt.Errorf("identity mismatch")
	}
	c, e := parseMaterial(s.own)
	return c, s.own.Public, e
}
func (s *Store) GetCertificateByEmail(account, email string) (*Certificate, string, error) {
	return s.IdentityCertificate(account, email)
}
func (s *Store) GetDefaultCertificate(account string) (*Certificate, string, error) {
	return s.IdentityCertificate(account, s.own.Email)
}
func (s *Store) ListCertificates(account string) ([]*Certificate, error) {
	c, _, e := s.IdentityCertificate(account, s.own.Email)
	if e != nil {
		return nil, e
	}
	return []*Certificate{c}, nil
}
func (s *Store) GetCertificate(id string) (*Certificate, string, error) {
	c, p, e := s.IdentityCertificate(s.account, s.own.Email)
	if e != nil || c.ID != id {
		return nil, "", fmt.Errorf("unknown cert")
	}
	return c, p, nil
}
func (s *Store) GetSMIMEPrivateKey(id string) ([]byte, error) {
	_, _, e := s.GetCertificate(id)
	if e != nil || s.own.Private == "" {
		return nil, fmt.Errorf("private key missing")
	}
	return []byte(s.own.Private), nil
}
func (s *Store) GetSenderCertPEMs(emails []string) (map[string]string, error) {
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
func (s *Store) CacheSenderCert(email, cert string) error { return nil } // do not persist unknown sender certificates
func Protect(account, email string, raw []byte, recipients []string, own KeyMaterial, peers []KeyMaterial, sign, encrypt bool) ([]byte, error) {
	s := NewMemoryStore(account, own, peers)
	var e error
	if sign {
		raw, e = NewSigner(s, s, zerolog.Nop()).SignMessage(account, email, raw)
		if e != nil {
			return nil, e
		}
	}
	if encrypt {
		raw, e = NewEncryptor(s, s, zerolog.Nop()).EncryptMessage(account, email, recipients, raw)
	}
	return raw, e
}
