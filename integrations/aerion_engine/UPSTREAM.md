# Aerion Mail Engine (Sortware adaptation)
Selected original IMAP/SMTP/RFC822 and log packages from hkdb/aerion,
commit 3132e0a3d6a56676440e35710e8eae9f42b67fff, Apache-2.0.
https://github.com/hkdb/aerion/tree/3132e0a3d6a56676440e35710e8eae9f42b67fff
Original LICENSE retained. Sortware-specific Go RPC adapter in cmd/sortware-mail.
No upstream GUI/credential paths, cache data or Wails extension IPC are used.


## Scope and build
This is the actual upstream transport subset, not the complete unmodified Wails client.
Included upstream packages are IMAP client, SMTP client/MIME writer, XOAUTH2
mechanisms, error helpers and logging. The local adapter adds typed IPC, bounded
list/search, PEEK, UIDVALIDITY, non-destructive UID MOVE, account-scoped OS vault
and explicit send/draft actions. Go module path stays the same for internal imports.
Original IMAP/SMTP/logging source remains unchanged. Selected original PGP and S/MIME sources now included; signer/encryptor/decryptor credential dependencies are replaced by a private in-memory credential interface. The Sortware-only sortware_memory.go files replace upstream database stores; no automatic inbound key trust or upstream credential paths. The new Go adapter and tests
are Sortware additions. Use `python tools/build_aerion_engine.py --go <Go 1.26 executable> --test`.
The development Windows executable is locally built, not a released/signed asset.
Mac/Linux require a native target build and testing; do not copy the Windows EXE.
The Python layer now offers registered-provider OAuth, bounded encrypted offline data, native local contacts/templates, read-only CardDAV/CalDAV and explicit PGP/S/MIME support. Full upstream GUI/extension parity, remote contacts/calendar writes, full sync and provider interoperability remain incomplete. Do not claim complete parity or use upstream OAuth credentials in a derived client. `go.mod/go.sum` pin the actual smaller dependency graph.
For redistribution inventory dependency licenses/NOTICE and build manifest separately.

Crypto tests use generated fictional keypairs, no real mail or credentials. Apache-2.0 upstream license retained; modifications are explicitly documented.
