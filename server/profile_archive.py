"""Manual migration custody: sanitized logical V11 archive, no runtime API.

Only invoked by the explicit manual migration. Caller must hold the local
profile lock and a fresh/admin-only destination database transaction.
Never imports core.storage or accesses QSettings/keyring.
"""
from __future__ import annotations

import base64
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
from uuid import UUID

FORMAT = "sortware-profile-archive-v1"
MARKER = "__sortware_content_sha256_v9__"
CHUNK = 1024 * 1024
MAX_SNAPSHOT = 20 * 1024**3
MAX_ENTRY = 512 * 1024**2
MAX_TOTAL = 20 * 1024**3
MAX_ASSETS = 100_000
TABLES = {
    "meta", "data_documents", "collection_sections", "companies", "customers",
    "suppliers", "employees", "products", "documents", "vouchers",
    "purchase_orders", "cash_groups", "contacts", "custom_records",
    "document_lines", "purchase_order_lines", "document_payments",
    "config_projection_meta", "cash_ledger_entries",
    "cash_register_closures", "warehouse_movements", "content_objects",
}
ASSET_ROOTS = {"anhaenge", "artikelbilder", "vorlagen", "word_templates",
               "reportlab_sources", "themes", "vertraege", "mandate",
               "output", "pdfs", "kommunikation", "fotos", "lohn", "payroll",
               "importe", "kunden_dateien", "docx_vorlagen"}
ASSET_TYPES = {".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg", ".bmp",
               ".tif", ".tiff", ".webp", ".gif", ".json", ".txt"}
ROOT_JSON = {"reportlab_layouts.json", "interne_mailanlagen.json",
             "kunden_nummern_reserviert.json", "auftragsarten.json",
             "auftragstypen.json", "dokumenttypen.json", "design.json",
             "ui_layout.json", "mail_vorlagen.json", "workflows.json"}
SECRET_KEYS = {"password", "passwort", "passwd", "pwd", "pin", "pinhash",
               "pinsalt", "passwordhash", "passwordsalt", "passworthash",
               "passwortsalt", "access_token", "refresh_token", "id_token",
               "accesstoken", "refreshtoken", "idtoken", "authorization",
               "clientsecret", "privatekey", "secret", "token", "apikey",
               "credentials", "credential", "oauthstate", "oauthcredentials",
               "githubreadtoken", "githubwritetoken", "githubissuetoken",
               "sumupapikey", "sumupaffiliatekey", "imappasswort",
               "smtppasswort", "imappassword", "smtppassword", "bindpassword",
               "bindpasswort", "tsekidprivate",
               # Native ReportLab PDF protection secrets (spec.build).
               "user_password", "owner_password"}
SECRET_KEYS = {re.sub("[^a-z0-9]", "", n.casefold()) for n in SECRET_KEYS}
# These are nonsecret reference/metadata names, not authentication values.
SAFE_META = {"passwortwechselerforderlich", "passwortgesetzt", "passwordset",
             "pinvorhanden", "tokenart", "tokenname", "tokenkey",
             "tokenreferenz", "secretname", "secretkey", "keyringkey",
             "credentialkey", "authmethod", "auth", "tokentype",
             "codeverifierrequired", "oauthclientid", "clientid", "oauth2",
             "authentifizierung", "publickey", "publickeypem"}
SECRET_PREFIXES = ("tokenscope", "tokenshared", "tokenpersonal", "githubissuetoken",
                   "githubreadtoken", "githubwritetoken", "sumupapikey", "sumupaffiliatekey")
SUSPICIOUS = re.compile(r"(passwort|password|passwd|secret|credential|privatekey|apikey|accesskey|bearer|keyring|token|authenticationkey)")
VALUE_SECRET = re.compile(
    r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{15,}|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|Bearer [A-Za-z0-9._~-]{20,}|"
    r"(?:https?|postgres(?:ql)?|ftp)://[^\s/@:]+:[^\s/@]+@",
    re.IGNORECASE)
SHA = re.compile(r"[a-f0-9]{64}\Z")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


class ArchiveError(ValueError):
    """Sanitized refusal: no secret/path/row values in messages."""


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _hash(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _plain(path, directory=False):
    st = path.stat(follow_symlinks=False)
    if path.is_symlink() or getattr(st, "st_file_attributes", 0) & 0x400:
        raise ArchiveError("Umgeleitete Quelldatei/Verzeichnis ist unzulässig.")
    if directory:
        if not path.is_dir():
            raise ArchiveError("Quellordner ist kein Verzeichnis.")
    elif not path.is_file() or st.st_nlink != 1:
        raise ArchiveError("Quelldatei fehlt oder ist keine eigenständige reguläre Datei.")
    return st


def _root(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        _plain(part, True)
    if path.resolve() != path:
        raise ArchiveError("Umgeleiteter Profilpfad ist unzulässig.")
    return path


def _sig(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _copy_unchanged(src, dst, limit):
    before = _plain(src)
    if before.st_size > limit:
        raise ArchiveError("Quelldatei überschreitet die Archivgrenze.")
    digest = hashlib.sha256()
    size = 0
    with src.open("rb") as reader, dst.open("xb") as writer:
        # Match the checked directory entry to the actual opened handle.
        # This also detects most path-replacement races on Windows.
        opened = os.fstat(reader.fileno())
        # Compare actual file identity and byte size across the path/handle APIs.
        # Windows can report a different cached path timestamp from fstat even for
        # the same file. Check each observation source independently for changes.
        if (_sig(opened)[:3] != _sig(before)[:3] or not opened.st_ino
                or not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                or getattr(opened, "st_file_attributes", 0) & 0x400):
            raise ArchiveError("Quelldatei wurde beim Öffnen ersetzt.")
        while chunk := reader.read(CHUNK):
            size += len(chunk)
            if size > limit:
                raise ArchiveError("Quelldatei überschreitet die Archivgrenze.")
            digest.update(chunk)
            writer.write(chunk)
        if _sig(os.fstat(reader.fileno())) != _sig(opened):
            raise ArchiveError("Quelldatei wurde während des Lesens verändert.")
    after = _plain(src)
    if _sig(before) != _sig(after) or size != before.st_size:
        raise ArchiveError("Quelldatei wurde während des Lesens verändert.")
    return size, digest.hexdigest()


def _snapshot(source, database, temp):
    database = Path(database).absolute()
    if database.parent != source or database.name not in {"sortware.sqlite3", "felxi-server-fixture.sqlite3"}:
        raise ArchiveError("Explizite Sortware-SQLite-Datei direkt im Profilordner erforderlich.")
    # Copy closed profile DB + any WAL to a private replica. Opening SQLite
    # directly on the live source could create sidecar files; never do that.
    srcs = [database]
    wal = database.with_name(database.name + "-wal")
    journal = database.with_name(database.name + "-journal")
    if journal.exists() or journal.is_symlink():
        raise ArchiveError("Rollback-Journal vorhanden; Profil sauber schließen.")
    if wal.exists() or wal.is_symlink():
        srcs.append(wal)
    signatures = {p: _sig(_plain(p)) for p in srcs}
    if sum(s[2] for s in signatures.values()) > MAX_SNAPSHOT:
        raise ArchiveError("Profil-Datenbank überschreitet Archivgrenze.")
    replica = temp / "replica.sqlite3"
    _copy_unchanged(database, replica, MAX_SNAPSHOT)
    if wal in srcs:
        _copy_unchanged(wal, replica.with_name(replica.name + "-wal"), MAX_SNAPSHOT)
    if any(_sig(_plain(p)) != sig for p, sig in signatures.items()) or (wal.exists() != (wal in srcs)) or journal.exists():
        raise ArchiveError("Profil war nicht stabil; Anwendung vollständig schließen.")
    snap = temp / "snapshot.sqlite3"
    with closing(sqlite3.connect(replica)) as db, closing(sqlite3.connect(snap)) as out:
        db.execute("PRAGMA query_only=ON")
        db.backup(out, pages=128)
    # Backup is standalone; no original WAL or credential store is sent.
    with closing(sqlite3.connect(snap.as_uri()+"?mode=ro&immutable=1", uri=True)) as conn:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ArchiveError("SQLite-Integritätsprüfung fehlgeschlagen.")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ArchiveError("SQLite-Fremdschlüsselprüfung fehlgeschlagen.")
        row = conn.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
        if not row or str(row[0]) != "11":
            raise ArchiveError("Nur geschlossenes aktuelles V11-Profil wird migriert.")
    return snap


def _json(text):
    def no_dupes(pairs):
        d = {}
        for k, v in pairs:
            if k in d:
                raise ArchiveError("Doppelte JSON-Schlüssel in Quelldatensatz.")
            d[k] = v
        return d
    def no_nan(_):
        raise ArchiveError("Nicht-endliche JSON-Zahl in Quelldatensatz.")
    try:
        return json.loads(text, object_pairs_hook=no_dupes, parse_constant=no_nan)
    except (ValueError, UnicodeError, RecursionError):
        raise ArchiveError("Ungültiges JSON im Quelldatensatz.") from None


def _norm(name):
    return re.sub("[^a-z0-9]", "", name.casefold())


def _sanitize(value, conn, omitted, referenced, *, auth=False, depth=0):
    if depth > 120:
        raise ArchiveError("Verschachtelter Quelldatensatz überschreitet Archivgrenze.")
    if isinstance(value, dict):
        if set(value) == {MARKER}:
            sha = value[MARKER]
            if type(sha) is not str or not SHA.fullmatch(sha) or conn is None:
                raise ArchiveError("Ungültiger ausgelagerter Dateninhalt.")
            row = conn.execute("SELECT value,value_blob,encoding FROM content_objects WHERE sha256=?", (sha,)).fetchone()
            if row is None:
                raise ArchiveError("Ausgelagerter Dateninhalt fehlt.")
            if row[2] == "text" and isinstance(row[0],str) and row[1] is None:
                data = row[0]
            elif row[2] == "base64-image" and isinstance(row[1], bytes) and row[0] is None:
                data = base64.b64encode(row[1]).decode("ascii")
            else:
                raise ArchiveError("Ungültige Kodierung ausgelagerter Daten.")
            if hashlib.sha256(data.encode("utf-8")).hexdigest()!=sha:
                raise ArchiveError("Ausgelagerter Dateninhalt ist beschädigt.")
            referenced.add(sha)
            return _sanitize(data, conn, omitted, referenced, auth=auth, depth=depth+1)
        result = {}
        for key, data in value.items():
            n = _norm(key)
            child_auth = auth or n in {"benutzer", "users", "accounts", "login", "usercredentials", "ldap"}
            if n in SECRET_KEYS or n.startswith(SECRET_PREFIXES) or (auth and n in {"salt","hash","pwdhash","pwdsalt"}):
                # Field is absent, not a redaction string that can be used as password.
                omitted["credential_fields"] += 1
                continue
            unknown = SUSPICIOUS.search(n)
            if n not in SAFE_META and unknown:
                # Never print a dynamic JSON key: it may itself contain a name,
                # arbitrary identifier or credential. A normalized fingerprint
                # allows matching known source-code literals without seeing data.
                fingerprint = hashlib.sha256(n.encode("ascii")).hexdigest()
                raise ArchiveError("Nicht klassifizierter möglicherweise sensibler Feldname; "
                                   f"Kategorie={unknown.group(0)}, Schlüsselfingerabdruck={fingerprint}; "
                                   "Migration gestoppt.")
            if VALUE_SECRET.search(key):
                raise ArchiveError("Möglicher Zugangswert in JSON-Schlüssel; Migration gestoppt.")
            result[key] = _sanitize(data, conn, omitted, referenced, auth=child_auth, depth=depth+1)
        return result
    if isinstance(value,list):
        return [_sanitize(v,conn,omitted,referenced,auth=auth,depth=depth+1) for v in value]
    if isinstance(value,str):
        if VALUE_SECRET.search(value):
            raise ArchiveError("Möglicher Zugangswert in Dateninhalt; Migration gestoppt.")
        return value
    if isinstance(value, bytes):
        # Unclassified raw bytes in arbitrary SQLite columns cannot be inspected.
        raise ArchiveError("Nicht klassifizierter Binärwert in Fachtabelle.")
    if value is None or type(value) in (bool,int,float):
        return value
    raise ArchiveError("Nicht unterstützter Quelldatentyp.")


@dataclass(frozen=True)
class ArchiveEntry:
    name: str
    path: Path
    size: int
    sha256: str
    count: int


@dataclass(frozen=True)
class ProfileArchive:
    snapshot_path: Path
    manifest: dict
    manifest_digest: str
    entries: tuple[ArchiveEntry, ...]


def _spool_table(conn, table, path, omitted, referenced):
    cols = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    names = [c[1] for c in cols]
    if not names or not all(IDENT.fullmatch(n) for n in names):
        raise ArchiveError("Nicht unterstützte Tabellenstruktur.")
    # No dynamically named credential columns may bypass recursive filtering.
    if any(SUSPICIOUS.search(_norm(n)) and _norm(n) not in SAFE_META for n in names):
        raise ArchiveError("Nicht klassifizierte sensible SQL-Spalte; Migration gestoppt.")
    pk = [c[1] for c in sorted((c for c in cols if c[5]), key=lambda c:c[5])]
    if not pk:
        raise ArchiveError("Tabelle ohne deterministischen Primärschlüssel.")
    order = ",".join('"'+n+'"' for n in pk)
    count, size, digest = 0, 0, hashlib.sha256()
    with path.open("xb") as out:
        for record in conn.execute(f'SELECT * FROM "{table}" ORDER BY {order}'):
            row = dict(zip(names, record))
            auth = row.get("source")=="personal" and row.get("section")=="benutzer"
            # Legacy meta may contain secrets keyed by name, never copy such values.
            if table=="meta" and (SUSPICIOUS.search(_norm(str(row.get("name",""))))):
                omitted["credential_meta_rows"] += 1
                continue
            for field in ("path","source"):
                if isinstance(row.get(field),str) and SUSPICIOUS.search(_norm(row[field])):
                    raise ArchiveError("Nicht klassifizierter möglicherweise sensibler Dokumentpfad.")
            before_omitted=omitted["credential_fields"]
            for key, value in list(row.items()):
                if key in {"config_json", "payload_json"}:
                    row[key] = _sanitize(_json(value),conn,omitted,referenced,auth=auth)
                else:
                    row[key] = _sanitize(value,conn,omitted,referenced,auth=auth)
            # A source record digest over removed credentials is not needed by
            # this logical archive; never preserve it as an indirect verifier.
            if omitted["credential_fields"]!=before_omitted and "content_sha256" in row:
                row["content_sha256"]=_hash(row["payload_json"])
                omitted["source_digest_recomputed"]+=1
            if table=="config_projection_meta":
                row.pop("digest",None)
                omitted["derived_config_digest_omitted"]+=1
            line = _canonical(row)+b"\n"
            size += len(line)
            if len(line)>MAX_ENTRY or size>MAX_TOTAL:
                raise ArchiveError("Archivtabellen überschreiten Größenlimit.")
            digest.update(line);out.write(line);count+=1
    return ArchiveEntry("table/"+table,path,size,digest.hexdigest(),count)


def _safe_asset_name(rel):
    if any(p in {"",".",".."} or p.endswith((" ",".")) or
           any(ord(c)<32 or c in ':\\' for c in p) for p in rel.parts):
        raise ArchiveError("Unzulässiger Asset-Dateiname.")
    if VALUE_SECRET.search(rel.as_posix()):
        raise ArchiveError("Möglicher Zugangswert im Asset-Namen.")
    return rel.as_posix()


def _asset_entries(source,temp,omitted,referenced,include_eml=False):
    """Only known business artifact directories; do not read excluded caches/keys."""
    index=0
    total=0
    def walk(directory):
        _plain(directory, True)
        for file in sorted(directory.iterdir(),key=lambda p:p.name):
            if file.is_symlink() or getattr(file.stat(follow_symlinks=False),"st_file_attributes",0)&0x400:
                raise ArchiveError("Umgeleitetes Asset im erlaubten Verzeichnis.")
            if file.is_dir():
                # Do not enter private key/cache subfolders even in an artifact root.
                key=_norm(file.name)
                if key in {"keys","secrets","credentials","oauth","cache","tmp","logs"} or SUSPICIOUS.search(key):
                    omitted["asset_excluded_subdirectories"]+=1
                else:
                    yield from walk(file)
            elif file.is_file():
                yield file
            else:
                raise ArchiveError("Nicht reguläres Asset im erlaubten Ordner.")
    for item in sorted(source.iterdir(),key=lambda p:p.name):
        if item.name in ASSET_ROOTS:
            candidates=walk(item)
        elif item.name in ROOT_JSON:
            candidates=(item,)
        else:
            # No traversal of unknown folders, TSE stores, OAuth, mail caches, backups.
            if not (item.name in {"sortware.sqlite3","felxi-server-fixture.sqlite3",
                                  "sortware.sqlite3-wal","sortware.sqlite3-shm",
                                  ".felxi-profil.lock"}):
                omitted["unclassified_root_entries"]+=1
            continue
        for file in candidates:
            suffix=file.suffix.lower()
            allowed_eml=suffix==".eml" and include_eml and item.name=="anhaenge"
            allowed_csv = suffix == ".csv" and item.name in {"lohn", "importe", "kunden_dateien"}
            if (suffix not in ASSET_TYPES and not allowed_eml and not allowed_csv) or SUSPICIOUS.search(_norm(file.stem)):
                omitted["asset_type_or_sensitive_name"]+=1
                # Explicitly report unmatched business file candidates rather
                # than pretending the profile's attachments are complete.
                if item.name in {"lohn", "importe", "kunden_dateien", "docx_vorlagen"}:
                    omitted["business_asset_unclassified_or_sensitive"]+=1
                continue
            name=_safe_asset_name(file.relative_to(source))
            index+=1
            if index>MAX_ASSETS:
                raise ArchiveError("Zu viele Asset-Dateien im Profil.")
            dest=temp/f"asset-{index:08d}"
            size,digest=_copy_unchanged(file,dest,MAX_ENTRY)
            if suffix==".json":
                # Sanitized JSON content in the archive; no credential keys.
                data=_sanitize(_json(dest.read_text(encoding="utf-8")),None,omitted,referenced)
                encoded=_canonical(data)+b"\n"
                dest.write_bytes(encoded)
                size=len(encoded);digest=hashlib.sha256(encoded).hexdigest()
            elif suffix in {".txt", ".csv"}:
                data=dest.read_text(encoding="utf-8")
                if VALUE_SECRET.search(data):
                    raise ArchiveError("Möglicher Zugangswert in Text-Asset.")
            total+=size
            if total>MAX_TOTAL:
                raise ArchiveError("Asset-Archiv überschreitet Gesamtgrößenlimit.")
            yield ArchiveEntry("asset/"+name,dest,size,digest,1)


@contextmanager
def capture_profile(source_dir, database, *, include_assets=True, include_eml=False):
    """Capture only when manually invoked and source lock held by caller."""
    if type(include_assets) is not bool or type(include_eml) is not bool or (include_eml and not include_assets):
        raise ArchiveError("EML-Archiv erfordert ausdrückliche Asset-Auswahl.")
    source=_root(source_dir)
    with tempfile.TemporaryDirectory(prefix="sortware-profile-archive-") as directory:
        temp=Path(directory)
        snap=_snapshot(source,database,temp)
        omitted=Counter()
        referenced=set()
        entries=[]
        table_counts={}
        with closing(sqlite3.connect(snap.as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
            tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables!=TABLES:
                raise ArchiveError("Unbekannte oder fehlende V11-Fachtabellen; Schema muss geprüft werden.")
            for table in sorted(tables):
                table_counts[table]=conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
                if table!="content_objects":
                    entries.append(_spool_table(conn,table,temp/("table-"+table),omitted,referenced))
            omitted["content_objects_not_copied_raw"]=table_counts["content_objects"]
            omitted["content_objects_unreferenced_or_redacted"]=table_counts["content_objects"]-len(referenced)
            # Relevant value bytes were verified and stored inline in decoded rows.
        from server.full_mail_profile import capture_mail_entries
        entries.extend(capture_mail_entries(source, temp, omitted))
        if include_assets:
            entries.extend(_asset_entries(source,temp,omitted,referenced,include_eml))
        else:
            omitted["assets_not_requested"]+=1
        manifest={"format":FORMAT,"schema":11,"include_assets":include_assets,
                  "include_eml":include_eml,
                  "table_source_counts":dict(sorted(table_counts.items())),
                  "decoded_content_objects":len(referenced),"omissions":dict(sorted(omitted.items())),
                  "entries":[{"name":e.name,"size":e.size,"sha256":e.sha256,"count":e.count}
                             for e in sorted(entries,key=lambda e:e.name)],
                  "limitations":["Logical archive only; not active migrated transactions.",
                                 "Credentials, encrypted private mail store/cache, TSE keys/stores and unknown files not copied.",
                                 "Durable mail metadata preserved separately, unresolved; new authentication required.",
                                 "Payroll files and other business assets are administrative-only and unresolved, no runtime grant.",
                                 ("Managed EML explicitly opted in: opaque business files may contain private/credential data."
                                  if include_eml else "Managed EML omitted by default."),
                                 "Binary business files are opaque, not secret- or malware-scanned.",
                                 "Attachments outside the explicit profile are not read.",
                                 "Raw deduplication objects replaced by verified decoded values."]}
        if sum(e.size for e in entries)>MAX_TOTAL:
            raise ArchiveError("Gesamtarchiv überschreitet Größenlimit.")
        yield ProfileArchive(snap,manifest,_hash(manifest),tuple(sorted(entries,key=lambda e:e.name)))


def store_archive(conn, archive, archive_id):
    """Store in caller transaction only; archive cannot be used by runtime API."""
    from psycopg.pq import TransactionStatus
    from psycopg.types.json import Jsonb
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise ArchiveError("Aktive administrative Migrations-Transaktion erforderlich.")
    ident=UUID(str(archive_id))
    if _hash(archive.manifest)!=archive.manifest_digest:
        raise ArchiveError("Archivmanifest stimmt nicht.")
    expected=[{"name":e.name,"size":e.size,"sha256":e.sha256,"count":e.count} for e in archive.entries]
    if expected!=archive.manifest["entries"]:
        raise ArchiveError("Archiv-Einträge stimmen nicht mit Manifest überein.")
    with conn.transaction():  # savepoint; caller owns final commit
        row=conn.execute("SELECT current_schema() AS schema").fetchone()
        schema=row["schema"] if isinstance(row,dict) else row[0]
        if not schema or schema in {"public","pg_catalog","information_schema"}:
            raise ArchiveError("Archiv nur in explizit isoliertem Migrationsschema.")
        conn.execute((Path(__file__).parent/"migration_archive.sql").read_text(encoding="utf-8"))
        # Default privileges in a destination database can silently grant a
        # runtime role SELECT. Verify exact owner-only ACLs before writes.
        row=conn.execute("""SELECT count(*) AS n FROM pg_class c JOIN pg_namespace n
               ON n.oid=c.relnamespace
               WHERE n.nspname=current_schema() AND c.relname IN
                 ('profile_archives','profile_archive_entries','profile_archive_chunks')
               AND (c.relowner<> (SELECT oid FROM pg_roles WHERE rolname=current_user)
                    OR EXISTS(SELECT 1 FROM aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                              WHERE a.grantee<>c.relowner))""").fetchone()
        if (row["n"] if isinstance(row,dict) else row[0])!=0:
            raise ArchiveError("Archivtabellen besitzen unerwartete Datenbankrechte.")
        prior=conn.execute("SELECT 1 FROM profile_archives WHERE id=%s",(ident,)).fetchone()
        if prior:
            raise ArchiveError("Archiv-ID existiert bereits; kein Überschreiben.")
        conn.execute("INSERT INTO profile_archives(id,manifest,manifest_sha256) VALUES(%s,%s,%s)",
                     (ident,Jsonb(archive.manifest),archive.manifest_digest))
        for entry in archive.entries:
            conn.execute("INSERT INTO profile_archive_entries(archive_id,name,size_bytes,sha256,row_count) VALUES(%s,%s,%s,%s,%s)",
                         (ident,entry.name,entry.size,entry.sha256,entry.count))
            size=0;digest=hashlib.sha256()
            with entry.path.open("rb") as stream:
                ordinal=0
                while data:=stream.read(CHUNK):
                    size+=len(data);digest.update(data)
                    conn.execute("INSERT INTO profile_archive_chunks(archive_id,name,ordinal,content) VALUES(%s,%s,%s,%s)",
                                 (ident,entry.name,ordinal,data))
                    ordinal+=1
            if (size,digest.hexdigest())!=(entry.size,entry.sha256):
                raise ArchiveError("Lokaler Archiv-Eintrag hat sich verändert.")
            # Independent DB readback, bounded cursor/result batches.
            digest=hashlib.sha256();size=0
            with conn.cursor(name="profile_archive_verify_"+UUID(str(archive_id)).hex[:12]) as cursor:
                cursor.execute("SELECT content FROM profile_archive_chunks WHERE archive_id=%s AND name=%s ORDER BY ordinal",
                               (ident,entry.name))
                for row in cursor:
                    data=row["content"] if isinstance(row,dict) else row[0]
                    digest.update(data);size+=len(data)
            if (size,digest.hexdigest())!=(entry.size,entry.sha256):
                raise ArchiveError("Archiv-Prüfsumme nach Serverkopie abweichend.")
    return archive.manifest_digest
