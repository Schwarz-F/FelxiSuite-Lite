package main

import (
	"strings"
	"testing"
)

func TestMacSecretFits(t *testing.T) {
	key := strings.Repeat("a", 64)
	if !macSecretFits(key, "fictional-example-password") {
		t.Fatal("ordinary password must fit")
	}
	if !macSecretFits(key, strings.Repeat("a", 2500)) {
		t.Fatal("long but bounded password must fit")
	}
	if macSecretFits(key, strings.Repeat("a", 4096)) {
		t.Fatal("encoded command would exceed security CLI limit")
	}
	if macSecretFits(key, strings.Repeat("ä", 2000)) {
		t.Fatal("limit must account for UTF-8 bytes")
	}
}
