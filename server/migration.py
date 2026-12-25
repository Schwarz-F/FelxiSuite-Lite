"""Markierter V11-Fixture-Export und PostgreSQL-Testimport (kein Echtbetrieb)."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from uuid import UUID, uuid4, uuid5

DB_FILENAME = "felxi-server-fixture.sqlite3"
MARKER_FILENAME = ".felxi-server-fixture.json"
MANIFEST_FILENAME = "fixture-manifest.json"
FORMAT = "felxi-v11-server-fixture-1"
MAX_MANIFEST = 64 * 1024 * 1024
MAX_ROWS = 100_000
COLLECTIONS = {
    "companies": ("firmen", "profiles"),
    "customers": ("kunden", "kunden"),
    "products": ("artikel", "artikel"),
    "suppliers": ("lieferanten", "lieferanten"),
}
EXCLUDED_TABLES = (
    "employees", "documents", "document_lines", "document_payments",
    "vouchers", "purchase_orders", "purchase_order_lines", "cash_groups",
    "contacts", "custom_records", "cash_ledger_entries",
    "cash_register_closures", "warehouse_movements", "content_objects",
    "data_documents", "collection_sections", "config_projection_meta",
)
NUMBERS = {"customers": "kundennr", "products": "artikelnr",
           "suppliers": "lieferantennr"}
# No free-form notes, files, company details, shared access, balances,
# supplier links, or arbitrary custom fields in this baseline pilot.
TEXT = {
    "customers": set("kundennr name name2 kundentyp strasse plz ort land adresszusatz anrede ansprechpartner email telefon ustid".split()),
    "products": set("artikelnr name ean warengruppe einheit hs_code ursprungsland gefahrenklasse".split()),
    "suppliers": set("lieferantennr name ansprechpartner strasse plz ort land telefon email web ust_id status".split()),
}
BOOL = {
    "customers": {"archiviert"},
    "products": set("pos_sichtbar steuer_umschaltbar chargenpflicht aktiv".split()),
    "suppliers": set(),
}
NUMERIC = {
    "customers": set(),
    "products": set("mwst ek_preis vk_preis min_bestand meldebestand maximalbestand gewicht".split()),
    "suppliers": set("zahlungsziel_tage skonto_prozent skonto_tage".split()),
}
META_FIELDS = {"id", "uuid", "uid", "unternehmen_profil",
               "unternehmen_id", "firma_id", "unternehmensuebergreifend"}
ALIASES = {
    "customers": {"kundennr": ("kunden_nr",), "ustid": ("ust_id",)},
    "products": {"artikelnr": ("artikelnummer", "sku"), "vk_preis": ("preis",)},
    "suppliers": {"lieferantennr": ("nummer",), "ust_id": ("ustid",)},
}
_DB_GUARD = re.compile(r"felxisuite_test(?:_[a-z0-9_]{1,40})?\Z")


class MigrationError(ValueError):
    """Sanitized, user-facing fixture-only refusal."""


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _uuid(value):
    if type(value) is not str:
        raise MigrationError("Gueltige UUID erforderlich.")
    try:
        ident = str(UUID(value))
    except ValueError:
        raise MigrationError("Gueltige UUID erforderlich.") from None
    if ident != value:
        raise MigrationError("UUID muss kanonisch sein.")
    return ident


def _namespace_id(namespace, parts):
    return str(uuid5(UUID(namespace), _canonical(parts).decode("utf-8")))


def _assert_plain_file(path):
    if path.is_symlink() or not path.is_file():
        raise MigrationError("Fixture-Datei fehlt oder ist keine regulaere Datei.")
    stat = path.stat(follow_symlinks=False)
    if stat.st_nlink != 1 or getattr(stat, "st_file_attributes", 0) & 0x400:
        raise MigrationError("Fixture-Datei darf kein Hardlink oder Reparse-Point sein.")


def _assert_plain_dir(directory):
    directory = Path(directory).absolute()
    if directory.is_symlink() or not directory.is_dir():
        raise MigrationError("Eigenstaendiges Fixture-Verzeichnis erforderlich.")
    if directory.resolve() != directory:
        raise MigrationError("Keine Umleitung des Fixture-Verzeichnisses erlaubt.")
    for part in (directory, *directory.parents):
        if getattr(part.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400:
            raise MigrationError("Keine umgeleiteten Fixture-Pfade erlaubt.")
    return directory


def _read_json(path, limit):
    _assert_plain_file(path)
    if path.stat().st_size > limit:
        raise MigrationError("Datei ist fuer den Pilot zu gross.")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise MigrationError("Doppelte JSON-Schluessel.")
            result[key] = value
        return result
    def invalid_number(_):
        raise MigrationError("Ungueltige JSON-Zahl.")
    try:
        return json.loads(path.read_text(encoding="utf-8"),
                          object_pairs_hook=unique, parse_constant=invalid_number)
    except (UnicodeError, json.JSONDecodeError):
        raise MigrationError("Ungueltige Fixture-JSON-Datei.") from None


def _fixture_marker(directory):
    directory = _assert_plain_dir(directory)
    marker = _read_json(directory / MARKER_FILENAME, 4096)
    if type(marker) is not dict or set(marker) != {"format", "fixture_only", "namespace"}:
        raise MigrationError("Fixture-Markierung fehlt oder ist ungueltig.")
    if marker["format"] != FORMAT or marker["fixture_only"] is not True:
        raise MigrationError("Nur fiktive isolierte Fixtures erlaubt.")
    return directory, _uuid(marker["namespace"])


def _exclusive_write(path, content):
    if path.exists() or path.is_symlink():
        _assert_plain_file(path)
        if path.stat().st_size == len(content) and path.read_bytes() == content:
            return
        raise MigrationError("Vorhandene Datei wird nicht ueberschrieben.")
    try:
        with path.open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
    except FileExistsError:
        raise MigrationError("Vorhandene Datei wird nicht ueberschrieben.") from None


def make_fixture(directory):
    """Create only an entirely new directory with generated fictive V11 data."""
    from core import domain_store
    directory = Path(directory).absolute()
    if directory.exists() or directory.is_symlink():
        raise MigrationError("Fixture muss in einem neuen Verzeichnis erstellt werden.")
    _assert_plain_dir(directory.parent)
    directory.mkdir()
    namespace = str(uuid4())
    now = "2026-01-01T00:00:00+00:00"
    with closing(sqlite3.connect(directory / DB_FILENAME)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        with conn:
            domain_store.create_schema(conn)
            conn.execute("INSERT INTO meta(name,value) VALUES('relational_schema_version','11')")
            domain_store.write_document(conn, "firmen", {"profiles": [
                {"id": "fx-a", "profil_name": "Fixture Nord", "name": "Fixture Nord"},
                {"id": "fx-b", "profil_name": "Fixture Sued", "name": "Fixture Sued"},
            ]}, now)
            domain_store.write_document(conn, "kunden", {"kunden": [
                {"id": "k1", "kundennr": "K-0001", "name": "Fiktiver Kunde Nord",
                 "unternehmen_id": "fx-a", "email": "nord@example.invalid"},
                {"id": "k2", "kundennr": "K-0001", "name": "Fiktiver Kunde Sued",
                 "unternehmen_id": "fx-b", "email": "sued@example.invalid"},
            ]}, now)
            domain_store.write_document(conn, "artikel", {"artikel": [
                {"id": "a1", "artikelnr": "A-001", "name": "Fiktives Produkt",
                 "unternehmen_profil": "Fixture Nord", "vk_preis": "12,34", "mwst": 19},
            ]}, now)
            domain_store.write_document(conn, "lieferanten", {"lieferanten": [
                {"id": "l1", "lieferantennr": "L-001", "name": "Fiktiver Lieferant",
                 "unternehmen_profil": "Fixture Sued"},
            ]}, now)
    _exclusive_write(directory / MARKER_FILENAME, _canonical({
        "format": FORMAT, "fixture_only": True, "namespace": namespace}) + b"\n")
    return namespace


def _snapshot(directory):
    directory, namespace = _fixture_marker(directory)
    source = directory / DB_FILENAME
    _assert_plain_file(source)
    def sidecars():
        return any(Path(str(source) + suffix).exists() or
                   Path(str(source) + suffix).is_symlink()
                   for suffix in ("-wal", "-shm", "-journal"))
    if sidecars():
        raise MigrationError("Keine laufende WAL-/Journal-Datei: zuerst konsistente isolierte Kopie erstellen.")
    if source.stat().st_size > 512 * 1024 * 1024:
        raise MigrationError("SQLite-Fixture ist fuer den Pilot zu gross.")
    before = _file_digest(source)
    # immutable only for a closed, marked fixture copy; never a live profile.
    target = sqlite3.connect(":memory:")
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1",
                                     uri=True, timeout=1)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.backup(target)
        if sidecars() or before != _file_digest(source):
            raise MigrationError("Fixture wurde waehrend des Exports geaendert.")
        target.execute("PRAGMA query_only=ON")
        target.row_factory = sqlite3.Row
        if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MigrationError("SQLite-Integritaetspruefung fehlgeschlagen.")
        if target.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise MigrationError("SQLite-Fremdschluesselpruefung fehlgeschlagen.")
        v = target.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
        if not v or v[0] != "11":
            raise MigrationError("Nur isolierte SQLite-V11-Fixtures werden unterstuetzt.")
        return target, namespace, before
    except Exception:
        target.close()
        raise


def _row_id(namespace, kind, row):
    identity = ["stable", row["stable_id"]] if row["stable_id"] else ["ordinal", row["ordinal"]]
    return _namespace_id(namespace, [kind, row["source"], row["section"], *identity])


def _nonempty(value):
    return value is not None and value != ""


def _text(value, maximum):
    if type(value) is not str or len(value) > maximum or "\x00" in value:
        raise MigrationError("invalid_text")
    return value.strip()


def _number(value, key):
    if type(value) is bool or not isinstance(value, (str, int, float)):
        raise MigrationError("invalid_number")
    if type(value) is str:
        value = value.strip()
        if not re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", value):
            raise MigrationError("ambiguous_numeric_format")
        value = value.replace(",", ".")
    try:
        dec = Decimal(str(value))
    except InvalidOperation:
        raise MigrationError("invalid_number") from None
    if not dec.is_finite() or not 0 <= dec <= 1_000_000_000:
        raise MigrationError("invalid_number")
    if key in {"mwst", "skonto_prozent"} and dec > 100:
        raise MigrationError("invalid_percentage")
    if key in {"zahlungsziel_tage", "skonto_tage"} and (dec != int(dec) or dec > 3650):
        raise MigrationError("invalid_day_count")
    if dec == int(dec):
        return int(dec)
    num = float(dec)
    if Decimal(str(num)) != dec:
        raise MigrationError("numeric_precision_loss")
    return num


def _project(kind, payload):
    fields = TEXT[kind] | BOOL[kind] | NUMERIC[kind]
    result = {}
    consumed = set(META_FIELDS)
    for field in sorted(fields):
        names = (field, *ALIASES[kind].get(field, ()))
        found = [payload[key] for key in names if key in payload and _nonempty(payload[key])]
        consumed.update(names)
        if not found:
            continue
        def convert(value):
            if field in TEXT[kind]:
                return _text(value, 160 if field == NUMBERS[kind] else 500)
            if field in BOOL[kind]:
                if type(value) is not bool:
                    raise MigrationError("invalid_boolean")
                return value
            return _number(value, field)
        values = [convert(v) for v in found]
        if any(v != values[0] for v in values[1:]):
            raise MigrationError("conflicting_aliases")
        result[field] = values[0]
    if not result.get("name") or not result.get(NUMBERS[kind]):
        raise MigrationError("missing_name_or_business_number")
    if any(ord(c) < 32 or ord(c) == 127 for c in result[NUMBERS[kind]]):
        raise MigrationError("invalid_business_number")
    return result, len(set(payload) - consumed)


def _resolve_owner(payload, stable_index, profile_index):
    if payload.get("unternehmensuebergreifend"):
        raise MigrationError("shared_scope_not_supported")
    refs = []
    for key in ("unternehmen_id", "firma_id"):
        if _nonempty(payload.get(key)):
            if not isinstance(payload[key], str):
                raise MigrationError("invalid_company_reference")
            refs.append(stable_index.get(payload[key].strip().casefold(), set()))
    if _nonempty(payload.get("unternehmen_profil")):
        if not isinstance(payload["unternehmen_profil"], str):
            raise MigrationError("invalid_company_reference")
        refs.append(profile_index.get(payload["unternehmen_profil"].strip().casefold(), set()))
    if not refs:
        raise MigrationError("unassigned_company")
    if any(len(values) != 1 for values in refs):
        raise MigrationError("missing_or_ambiguous_company")
    matches = set().union(*refs)
    if len(matches) != 1:
        raise MigrationError("conflicting_company_references")
    return matches.pop()


def _read_rows(conn, namespace, kind):
    from core import domain_store
    source, section = COLLECTIONS[kind]
    rows = conn.execute(f"""SELECT source,section,ordinal,stable_id,
                       content_sha256,payload_json FROM {kind}
                       ORDER BY source,section,ordinal LIMIT {MAX_ROWS+1}""").fetchall()
    if len(rows) > MAX_ROWS:
        raise MigrationError("Zu viele Fixture-Datensaetze.")
    for row in rows:
        ident = _row_id(namespace, kind, row)
        if (row["source"], row["section"]) != (source, section):
            yield ident, row, None, "noncanonical_collection"
            continue
        try:
            payload = domain_store._decode(conn, row["payload_json"])
            actual = domain_store._digest(payload)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise MigrationError("Fixture-Inhalt kann nicht sicher dekodiert werden.") from None
        if actual != row["content_sha256"]:
            raise MigrationError("V11-Datensatz-Hash stimmt nicht.")
        if type(payload) is not dict:
            yield ident, row, None, "not_an_object"
            continue
        if domain_store._stable_id(payload) != row["stable_id"]:
            raise MigrationError("V11-Datensatz-ID stimmt nicht.")
        yield ident, row, payload, None


def build_manifest(directory):
    """Read only the explicit fixture directory and return a manifest."""
    conn, namespace, source_hash = _snapshot(directory)
    return _build_manifest_from_snapshot(conn, namespace, source_hash, fixture_only=True)


MANUAL_FORMAT = "felxi-v11-server-manual-stage-1"


def _build_manifest_from_snapshot(conn, namespace, source_hash, *, fixture_only):
    """Pure master-data projection of a verified, independently captured SQLite snapshot.

    Takes ownership of conn. Manual callers must perform source locks,
    consistency checks and confirmation separately; this is not an import.
    """
    with closing(conn):
        counts, omitted, fallback = Counter(), Counter(), Counter()
        unresolved, companies, resources = [], [], []
        stable_index, profile_index = defaultdict(set), defaultdict(set)
        def quarantine(kind, ident, reason):
            unresolved.append({"kind": kind, "id": ident, "reason": reason})
        for ident, row, payload, reason in _read_rows(conn, namespace, "companies"):
            counts["companies"] += 1
            if reason:
                quarantine("companies", ident, reason)
                continue
            try:
                name = _text(payload.get("name") or payload.get("profil_name"), 160)
                if not name:
                    raise MigrationError("missing_name")
                profile = _text(payload.get("profil_name") or name, 160)
                if not profile:
                    raise MigrationError("missing_profile_name")
            except MigrationError as exc:
                quarantine("companies", ident, str(exc))
                continue
            companies.append({"id": ident, "name": name})
            if row["stable_id"]:
                stable_index[row["stable_id"].strip().casefold()].add(ident)
            else:
                fallback["companies"] += 1
            profile_index[profile.casefold()].add(ident)
            omitted["companies"] += len(set(payload) - META_FIELDS - {"name", "profil_name"})
        if not fixture_only:
            # A real snapshot must never assign rows to a guessed company.
            names = [c["name"].casefold() for c in companies]
            if (len(names) != len(set(names)) or
                    any(len(ids) != 1 for ids in (*stable_index.values(), *profile_index.values()))):
                raise MigrationError("Firmenname oder Profilidentitaet nicht eindeutig; kein Import.")
        for kind in NUMBERS:
            for ident, row, payload, reason in _read_rows(conn, namespace, kind):
                counts[kind] += 1
                if reason:
                    quarantine(kind, ident, reason)
                    continue
                try:
                    owner = _resolve_owner(payload, stable_index, profile_index)
                    data, n_omitted = _project(kind, payload)
                except MigrationError as exc:
                    quarantine(kind, ident, str(exc))
                    continue
                if not row["stable_id"]:
                    fallback[kind] += 1
                omitted[kind] += n_omitted
                resources.append({"id": ident, "company_id": owner,
                                  "kind": kind, "revision": 1, "data": data})
        # Conflict quarantines all competing entries, never the first row
        # or a silently renumbered legacy identity.
        duplicates = defaultdict(list)
        for item in resources:
            duplicates[(item["company_id"], item["kind"],
                        item["data"][NUMBERS[item["kind"]]].casefold())].append(item)
        safe = []
        for items in duplicates.values():
            if len(items) == 1:
                safe.extend(items)
            else:
                for item in items:
                    quarantine(item["kind"], item["id"], "duplicate_business_number")
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        excluded = {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in EXCLUDED_TABLES if table in tables}
        additional = len(tables - set(COLLECTIONS) - set(EXCLUDED_TABLES) - {"meta", "sqlite_sequence"})
        companies.sort(key=lambda c: c["id"])
        safe.sort(key=lambda r: (r["kind"], r["company_id"], r["id"]))
        unresolved.sort(key=lambda r: (r["kind"], r["id"], r["reason"]))
        imported = Counter(r["kind"] for r in safe)
        imported["companies"] = len(companies)
        body = {
            "format": FORMAT if fixture_only else MANUAL_FORMAT,
            "fixture_only": fixture_only, "namespace": namespace,
            "tenant_id": _namespace_id(namespace, ["tenant"]),
            "source_schema": 11, "source_sha256": source_hash,
            "source_counts": {kind: counts[kind] for kind in COLLECTIONS},
            "included_counts": {kind: imported[kind] for kind in COLLECTIONS},
            "omitted_field_counts": {kind: omitted[kind] for kind in COLLECTIONS},
            "ordinal_identity_counts": {kind: fallback[kind] for kind in COLLECTIONS},
            "excluded_table_counts": excluded,
            "additional_excluded_table_count": additional,
            "companies": companies, "resources": safe, "unresolved": unresolved,
        }
        body["dataset_sha256"] = _digest([companies, safe])
        return {**body, "manifest_sha256": _digest(body)}


def export_fixture(directory):
    directory, _ = _fixture_marker(directory)
    manifest = build_manifest(directory)
    _exclusive_write(directory / MANIFEST_FILENAME, _canonical(manifest) + b"\n")
    return manifest


def verify_manifest(manifest, *, allow_partial=False):
    """Validate only the explicitly marked test-fixture format."""
    return _verify_manifest(manifest, allow_partial=allow_partial, fixture_only=True)


def _verify_manifest(manifest, *, allow_partial, fixture_only):
    """Validate all structure and records before any PostgreSQL transaction."""
    if type(manifest) is not dict:
        raise MigrationError("Ungueltiges Manifest.")
    required = {"format", "fixture_only", "namespace", "tenant_id", "source_schema", "source_sha256",
                "source_counts", "included_counts", "omitted_field_counts", "ordinal_identity_counts",
                "excluded_table_counts", "additional_excluded_table_count", "companies", "resources",
                "unresolved", "dataset_sha256", "manifest_sha256"}
    if set(manifest) != required:
        raise MigrationError("Unbekannte Manifest-Struktur.")
    expected_format = FORMAT if fixture_only else MANUAL_FORMAT
    if manifest["format"] != expected_format or manifest["fixture_only"] is not fixture_only or manifest["source_schema"] != 11:
        raise MigrationError("V11-Manifest-Format passt nicht zum expliziten Migrationsmodus.")
    namespace = _uuid(manifest["namespace"])
    tenant = _uuid(manifest["tenant_id"])
    if tenant != _namespace_id(namespace, ["tenant"]):
        raise MigrationError("Tenant-ID stimmt nicht mit Fixture-Namespace ueberein.")
    body = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    if not re.fullmatch(r"[0-9a-f]{64}", str(manifest["source_sha256"])):
        raise MigrationError("Ungueltiger Quellen-Hash.")
    try:
        if _digest(body) != manifest["manifest_sha256"]:
            raise MigrationError("Manifest-Hash stimmt nicht.")
    except (ValueError, TypeError):
        raise MigrationError("Manifest-Hash stimmt nicht.") from None
    companies, resources, unresolved = (manifest[k] for k in ("companies", "resources", "unresolved"))
    if any(type(items) is not list or len(items) > MAX_ROWS for items in (companies, resources, unresolved)):
        raise MigrationError("Ungueltige Manifest-Sammlung.")
    if _digest([companies, resources]) != manifest["dataset_sha256"]:
        raise MigrationError("Datensatz-Hash stimmt nicht.")
    def valid_count(value):
        return type(value) is int and 0 <= value <= MAX_ROWS * 1000
    for key in ("source_counts", "included_counts", "omitted_field_counts", "ordinal_identity_counts"):
        if type(manifest[key]) is not dict or set(manifest[key]) != set(COLLECTIONS) or not all(
                valid_count(v) for v in manifest[key].values()):
            raise MigrationError("Ungueltige Anzahl im Manifest.")
    if type(manifest["excluded_table_counts"]) is not dict or set(manifest["excluded_table_counts"]) - set(EXCLUDED_TABLES) or not all(
            valid_count(v) for v in manifest["excluded_table_counts"].values()) or not valid_count(manifest["additional_excluded_table_count"]):
        raise MigrationError("Ungueltige Ausschluss-Anzahl.")
    company_ids = set()
    for c in companies:
        if type(c) is not dict or set(c) != {"id", "name"}:
            raise MigrationError("Ungueltige Firma im Manifest.")
        ident = _uuid(c["id"])
        if ident in company_ids or not c["name"] or _text(c["name"], 160) != c["name"]:
            raise MigrationError("Ungueltige Firmenidentitaet.")
        company_ids.add(ident)
    seen, seen_ids, counts = set(), set(), Counter()
    counts["companies"] = len(companies)
    for r in resources:
        if type(r) is not dict or set(r) != {"id", "kind", "company_id", "revision", "data"}:
            raise MigrationError("Ungueltiger Stammdatensatz.")
        kind, ident, company = r["kind"], _uuid(r["id"]), _uuid(r["company_id"])
        if kind not in NUMBERS or company not in company_ids or type(r["revision"]) is not int or r["revision"] != 1 or type(r["data"]) is not dict:
            raise MigrationError("Ungueltiger Stammdatenkontext.")
        data, omitted = _project(kind, r["data"])
        if omitted or set(data) != set(r["data"]) or _canonical(data) != _canonical(r["data"]):
            raise MigrationError("Stammdatensatz enthaelt unerlaubte Felder oder Typen.")
        number = data[NUMBERS[kind]].casefold()
        identity = (kind, ident)
        business = (company, kind, number)
        if identity in seen_ids or business in seen:
            raise MigrationError("Doppelte Identitaet oder Geschaeftsnummer.")
        seen_ids.add(identity)
        seen.add(business)
        counts[kind] += 1
    unreconciled = Counter()
    unresolved_ids = set()
    for r in unresolved:
        if type(r) is not dict or set(r) != {"kind", "id", "reason"} or r["kind"] not in COLLECTIONS or not isinstance(r["reason"], str) or not re.fullmatch(r"[a-z_]{1,80}", r["reason"]):
            raise MigrationError("Ungueltiger Ausschlussbericht.")
        key = (r["kind"], _uuid(r["id"]))
        if key in unresolved_ids or key in seen_ids or (r["kind"] == "companies" and key[1] in company_ids):
            raise MigrationError("Doppelte ausgeschlossene Identitaet.")
        unresolved_ids.add(key)
        unreconciled[r["kind"]] += 1
    for kind in COLLECTIONS:
        if manifest["included_counts"][kind] != counts[kind] or manifest["source_counts"][kind] != counts[kind] + unreconciled[kind]:
            raise MigrationError("Quellen-/Export-Anzahl stimmt nicht.")
    meaningful_excluded = sum(v for t, v in manifest["excluded_table_counts"].items()
                              if t not in {"data_documents", "collection_sections", "content_objects", "config_projection_meta"})
    if not allow_partial and (unresolved or any(manifest["omitted_field_counts"].values())
                              or meaningful_excluded or manifest["additional_excluded_table_count"]):
        raise MigrationError("Teilimport muss ausdruecklich mit --allow-partial bestaetigt werden.")
    if not companies:
        raise MigrationError("Mindestens eine eindeutig exportierte Firma erforderlich.")
    return manifest


def load_manifest(directory, *, allow_partial=False):
    directory, namespace = _fixture_marker(directory)
    m = _read_json(directory / MANIFEST_FILENAME, MAX_MANIFEST)
    verify_manifest(m, allow_partial=allow_partial)
    if m["namespace"] != namespace:
        raise MigrationError("Manifest passt nicht zur Fixture-Markierung.")
    # Rebuild from source to prove the manifest faithfully represents this
    # snapshot, not merely a hash recomputed after manual alteration.
    if m != build_manifest(directory):
        raise MigrationError("Manifest entspricht nicht der unveraenderten Fixture-Quelle.")
    return m


def _test_database(dsn):
    """No production DSN fallback; only literal loopback and dedicated names."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    if not dsn:
        raise MigrationError("SORTWARE_TEST_DSN muss ausdruecklich gesetzt sein.")
    try:
        parts = conninfo_to_dict(dsn)
    except Exception:
        raise MigrationError("Ungueltige Test-DSN.") from None
    if (parts.get("host") not in {"127.0.0.1", "::1"}
            or parts.get("hostaddr", parts.get("host")) != parts.get("host")
            or not _DB_GUARD.fullmatch(parts.get("dbname", ""))
            or parts.get("service") or parts.get("options")
            or not parts.get("port", "").isdigit()
            or not 1 <= int(parts["port"]) <= 65535
            or not parts.get("user")):
        raise MigrationError("Nur lokaler, eindeutig benannter PostgreSQL-Testserver erlaubt.")
    from server.config import Config
    from server.db import Database
    # hostaddr/port explicitly pin libpq to the validated endpoint even when
    # PGHOSTADDR/PGPORT/PGSERVICE/PGOPTIONS are in the ambient environment.
    # No caller-supplied search_path or arbitrary connection options.
    pinned = make_conninfo(
        host=parts["host"], hostaddr=parts["host"], port=parts["port"],
        dbname=parts["dbname"], user=parts["user"],
        password=parts.get("password", ""), options="-c search_path=public,pg_catalog",
        sslmode=parts.get("sslmode", "prefer"))
    return Database(Config(pinned))


def _lock_guard(conn):
    conn.execute("SELECT pg_advisory_xact_lock(19052245)")
    name = conn.execute("SELECT current_database() AS name").fetchone()["name"]
    if not _DB_GUARD.fullmatch(name):
        raise MigrationError("Kein eindeutig benanntes Testziel.")
    # Serialize racing pilot bootstrap/import. A test baseline must not
    # be written after real accounts, memberships or commands exist.
    conn.execute("""LOCK TABLE tenants, companies, server_users, memberships,
                    auth_sessions, resource_records, resource_scope_cursor,
                    resource_events, resource_commands IN SHARE ROW EXCLUSIVE MODE""")


def _empty(conn, tables):
    for table in tables:
        if conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise MigrationError("Fixture-Import erfordert ein leeres Testziel ohne Nutzer oder Fachvorgaenge.")


def mark_target(directory, dsn, *, allow_partial=False):
    """Explicitly create a fixture-only receiving tenant in an empty test DB."""
    manifest = load_manifest(directory, allow_partial=allow_partial)
    db = _test_database(dsn)
    with db.connection() as conn:
        _lock_guard(conn)
        _empty(conn, ("tenants", "companies", "server_users", "memberships",
                      "auth_sessions", "resource_records", "resource_scope_cursor", "resource_events", "resource_commands"))
        conn.execute("""CREATE TABLE IF NOT EXISTS fixture_migration_guard (
            singleton boolean PRIMARY KEY CHECK(singleton),
            tenant_id uuid NOT NULL UNIQUE REFERENCES tenants(id),
            namespace uuid NOT NULL UNIQUE,
            imported_sha256 char(64)
        )""")
        if conn.execute("SELECT 1 FROM fixture_migration_guard LIMIT 1").fetchone():
            raise MigrationError("Testziel ist bereits markiert.")
        conn.execute("INSERT INTO tenants(id,name) VALUES(%s,%s)",
                     (manifest["tenant_id"], "Isoliertes V11-Testfixture"))
        conn.execute("INSERT INTO fixture_migration_guard(singleton,tenant_id,namespace) VALUES(true,%s,%s)",
                     (manifest["tenant_id"], manifest["namespace"]))
    return manifest["tenant_id"]


def _contents_match(conn, manifest):
    companies = [{"id": str(r["id"]), "name": r["name"]}
                 for r in conn.execute("SELECT id,name FROM companies WHERE tenant_id=%s ORDER BY id",
                                      (manifest["tenant_id"],)).fetchall()]
    resources = []
    for row in conn.execute("""SELECT id,company_id,kind,revision,data,business_number
                   FROM resource_records WHERE tenant_id=%s ORDER BY kind,company_id,id""",
                   (manifest["tenant_id"],)).fetchall():
        if row["data"].get(NUMBERS[row["kind"]]) != row["business_number"]:
            return False
        resources.append({"id": str(row["id"]), "company_id": str(row["company_id"]),
                          "kind": row["kind"], "revision": row["revision"], "data": row["data"]})
    return _digest([companies, resources]) == manifest["dataset_sha256"]


def import_fixture(directory, dsn, *, allow_partial=False):
    """Atomic initial snapshot; exact repeat is a verified no-op."""
    manifest = load_manifest(directory, allow_partial=allow_partial)
    from server.resources import validate_data, number_key
    from psycopg.types.json import Jsonb
    for item in manifest["resources"]:
        try:
            validated = validate_data(item["kind"], item["data"])
        except ValueError:
            raise MigrationError("Fixture besteht API-Validierung nicht.") from None
        if _canonical(validated) != _canonical(item["data"]):
            raise MigrationError("Fixture und API-Validierung weichen voneinander ab.")
    db = _test_database(dsn)
    with db.connection() as conn:
        _lock_guard(conn)
        if not conn.execute("SELECT to_regclass('fixture_migration_guard') AS found").fetchone()["found"]:
            raise MigrationError("Testziel wurde nicht explizit markiert.")
        guard = conn.execute("SELECT * FROM fixture_migration_guard WHERE singleton=true FOR UPDATE").fetchone()
        if not guard or str(guard["tenant_id"]) != manifest["tenant_id"] or str(guard["namespace"]) != manifest["namespace"]:
            raise MigrationError("Fixture passt nicht zum markierten Testziel.")
        if guard["imported_sha256"]:
            if guard["imported_sha256"].strip() != manifest["manifest_sha256"] or not _contents_match(conn, manifest):
                raise MigrationError("Bereits importierter Stand weicht ab; keine Ueberschreibung.")
            return {"status": "already_imported", "counts": manifest["included_counts"]}
        _empty(conn, ("companies", "server_users", "memberships", "auth_sessions", "resource_records",
                      "resource_scope_cursor", "resource_events", "resource_commands"))
        tenant_rows = conn.execute("SELECT id FROM tenants").fetchall()
        if [str(r["id"]) for r in tenant_rows] != [manifest["tenant_id"]]:
            raise MigrationError("Testziel enthaelt andere Mandanten.")
        for company in manifest["companies"]:
            conn.execute("INSERT INTO companies(id,tenant_id,name) VALUES(%s,%s,%s)",
                         (company["id"], manifest["tenant_id"], company["name"]))
        for item in manifest["resources"]:
            conn.execute("""INSERT INTO resource_records(tenant_id,company_id,kind,id,business_number,data,revision)
                         VALUES(%s,%s,%s,%s,%s,%s,1)""",
                         (manifest["tenant_id"], item["company_id"], item["kind"], item["id"],
                          item["data"][number_key(item["kind"])], Jsonb(item["data"])))
        if not _contents_match(conn, manifest):
            raise MigrationError("Import-Abgleich fehlgeschlagen; keine Daten geschrieben.")
        # Baseline snapshot before any user/client exists. No forged user
        # event; the receipt is its audit. Later edits must use the API.
        conn.execute("UPDATE fixture_migration_guard SET imported_sha256=%s WHERE singleton=true",
                     (manifest["manifest_sha256"],))
    return {"status": "imported", "counts": manifest["included_counts"]}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    for name in ("make-fixture", "export", "verify", "mark-target", "import"):
        parser = sub.add_parser(name)
        parser.add_argument("fixture_directory", type=Path)
        if name in {"verify", "mark-target", "import"}:
            parser.add_argument("--allow-partial", action="store_true")
        if name in {"mark-target", "import"}:
            parser.add_argument("--fixture-only", action="store_true", required=True)
    args = cli.parse_args(argv)
    try:
        if args.command == "make-fixture":
            result = {"namespace": make_fixture(args.fixture_directory)}
        elif args.command == "export":
            m = export_fixture(args.fixture_directory)
            result = {k: m[k] for k in ("manifest_sha256", "tenant_id", "source_counts", "included_counts",
                                       "omitted_field_counts", "excluded_table_counts", "unresolved")}
        elif args.command == "verify":
            m = load_manifest(args.fixture_directory, allow_partial=args.allow_partial)
            result = {"status": "verified", "manifest_sha256": m["manifest_sha256"]}
        elif args.command == "mark-target":
            result = {"tenant_id": mark_target(args.fixture_directory, os.environ.get("SORTWARE_TEST_DSN"),
                                                 allow_partial=args.allow_partial)}
        else:
            result = import_fixture(args.fixture_directory, os.environ.get("SORTWARE_TEST_DSN"),
                                    allow_partial=args.allow_partial)
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
        return 0
    except MigrationError as exc:
        print(f"Fixture-Migration abgebrochen: {exc}", file=sys.stderr)
        return 2
    except Exception:
        # Connection strings, SQL details, paths and fixture values may
        # contain secrets. Never print uncaught driver exceptions to CLI.
        print("Fixture-Migration fehlgeschlagen; keine vertraulichen Details werden ausgegeben.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
