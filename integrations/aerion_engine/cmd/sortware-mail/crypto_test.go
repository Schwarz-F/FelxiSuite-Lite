package main

import (
	"bytes"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"github.com/ProtonMail/go-crypto/openpgp"
	"github.com/hkdb/aerion/internal/pgp"
	"math/big"
	"testing"
	"time"
)

func TestCryptoRoundTrip(t *testing.T) {
	a := exampleAccount()
	raw, _ := fixtureMessage(t)
	for _, mode := range []string{"pgp", "smime"} {
		t.Run(mode, func(t *testing.T) {
			var pub, priv string
			if mode == "pgp" {
				e, err := openpgp.NewEntity("Test", "", a.Address, nil)
				if err != nil {
					t.Fatal(err)
				}
				pub, err = pgp.ArmorPublicKey(e)
				if err != nil {
					t.Fatal(err)
				}
				priv, err = pgp.ArmorPrivateKey(e)
				if err != nil {
					t.Fatal(err)
				}
			} else {
				k, err := rsa.GenerateKey(rand.Reader, 2048)
				if err != nil {
					t.Fatal(err)
				}
				c := x509.Certificate{SerialNumber: big.NewInt(2), NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), EmailAddresses: []string{a.Address}, KeyUsage: x509.KeyUsageDigitalSignature | x509.KeyUsageKeyEncipherment, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageEmailProtection}}
				der, err := x509.CreateCertificate(rand.Reader, &c, &c, &k.PublicKey, k)
				if err != nil {
					t.Fatal(err)
				}
				pk, err := x509.MarshalPKCS8PrivateKey(k)
				if err != nil {
					t.Fatal(err)
				}
				pub = string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}))
				priv = string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: pk}))
			}
			key, _ := json.Marshal(map[string]string{"email": a.Address, "public": pub, "private": priv})
			req := Request{Protocol: 1, Op: "crypto_protect", Account: a, CryptoMode: mode, CryptoSign: true, CryptoEncrypt: true, CryptoKey: key, CryptoPeers: json.RawMessage("[]"), Recipients: []string{a.Address}, Raw: base64.StdEncoding.EncodeToString(raw)}
			missing := req
			missing.Recipients = []string{"unknown@example.invalid"}
			if handle(missing).OK {
				t.Fatal("encrypted message without recipient key")
			}
			result := handle(req)
			if !result.OK {
				t.Fatal(result.Code)
			}
			cipher := result.Data.(map[string]any)["raw"].(string)
			bytesCipher, _ := base64.StdEncoding.DecodeString(cipher)
			if bytes.Contains(bytesCipher, []byte("Nur Testdaten")) {
				t.Fatal("plaintext leaked")
			}
			req.Op = "crypto_open"
			req.Raw = cipher
			opened := handle(req)
			if !opened.OK {
				t.Fatal(opened.Code)
			}
			info := opened.Data.(map[string]any)
			if info["encrypted"] != true {
				t.Fatalf("not decrypted %#v", info["signature"])
			}
			output, _ := base64.StdEncoding.DecodeString(info["raw"].(string))
			if !bytes.Contains(output, []byte("Nur Testdaten")) {
				t.Fatal("message lost")
			}
			t.Log("verified signature status:", info["signature"])
			if mode == "pgp" && info["signature"] != "signed" {
				t.Fatal("PGP signature not verified")
			}
			if mode == "smime" && info["signature"] == "signed" {
				t.Fatal("self-signed certificate was implicitly trusted")
			}
		})
	}
}
