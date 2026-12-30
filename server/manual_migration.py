"""Manueller V11-Profiltransfer in ein neues PostgreSQL-Staging-Schema.

Kein Autostart, keine Quelle wird geaendert, keine Benutzerfreigabe.
Die Vollprofil-Fachtabellen bleiben administratives Staging, keine Laufzeitfreigabe.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import getpass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from server import migration as m

SCHEMA_PREFIX = "sortware_stage_"
SCHEMA_RE = re.compile(r"sortware_stage_[a-z0-9_]{8,40}\Z")


class ManualMigrationError(RuntimeError):
    """Sanitized operator-facing refusal."""


def source_path(value=None):
    """Resolve only an explicit or saved local profile; never initialize it."""
    if value is None:
        from core.startprofil import gespeicherter_pfad
        value = gespeicherter_pfad() or str(Path.home() / ".beleg_generator")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ManualMigrationError("Absoluten Profildatenordner angeben.")
    return m._assert_plain_dir(path)


@contextmanager
def locked_capture(source, *, include_eml=False):
    from core.profilsperre import DATEINAME, profilsperre, ProfilBelegt
    from server.profile_archive import capture_profile, ArchiveError
    source = m._assert_plain_dir(source)
    dbfile = source / "sortware.sqlite3"
    m._assert_plain_file(dbfile)
    # The running application always takes this shared lock. Refuse an
    # unrecognized profile rather than creating a lock or changing a source.
    lock = source / DATEINAME
    if not lock.is_file():
        raise ManualMigrationError("Profil-Sperrdatei fehlt. Nur ein erkanntes, geschlossenes V11-Profil verwenden.")
    m._assert_plain_file(lock)
    try:
        with profilsperre(source, exklusiv=True, existing_only=True):
            with capture_profile(source, dbfile, include_eml=include_eml) as archive:
                yield archive
    except ProfilBelegt:
        raise ManualMigrationError("Das lokale Profil ist noch offen. FelxiSuite vollstaendig schliessen.") from None
    except ArchiveError as exc:
        # Archive errors must not disclose raw record contents.
        raise ManualMigrationError("Profilarchiv konnte nicht sicher erstellt werden: " + str(exc)) from None


def build_projection(archive):
    """Use only the already verified standalone backup, not the live DB."""
    db = Path(archive.snapshot_path)
    m._assert_plain_file(db)
    if any(Path(str(db)+suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ManualMigrationError("Interner Snapshot ist nicht abgeschlossen.")
    digest = m._file_digest(db)
    namespace = str(uuid5(NAMESPACE_URL, "sortware-manual-profile:"+digest))
    conn = sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    result = m._build_manifest_from_snapshot(conn, namespace, digest, fixture_only=False)
    m._verify_manifest(result, allow_partial=True, fixture_only=False)
    if m._file_digest(db) != digest:
        raise ManualMigrationError("Snapshot hat sich waehrend der Projektion geaendert.")
    return result


def validated_projection(manifest, *, allow_partial):
    m._verify_manifest(manifest, allow_partial=allow_partial, fixture_only=False)
    from server.resources import validate_data
    for item in manifest["resources"]:
        try:
            checked = validate_data(item["kind"], item["data"])
        except ValueError:
            raise ManualMigrationError("Mindestens ein Stammdatensatz verletzt die Server-Feldvalidierung.") from None
        if m._canonical(checked) != m._canonical(item["data"]):
            raise ManualMigrationError("Stammdatenprojektion weicht von Servervalidierung ab.")
    return manifest


def staging_schema(value=None):
    name = value or (SCHEMA_PREFIX + uuid4().hex)
    if not SCHEMA_RE.fullmatch(name):
        raise ManualMigrationError("Nur neues Schema sortware_stage_<8-40 Kleinbuchstaben/Ziffern/Unterstriche> erlaubt.")
    return name


def target_dsn(raw):
    """Explicit admin endpoint; never reuse application DSN or ambient routing."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    if not raw:
        raise ManualMigrationError("Explizite administrative Ziel-DSN fehlt.")
    try:
        parts = conninfo_to_dict(raw)
    except Exception:
        raise ManualMigrationError("Ungueltige Ziel-DSN.") from None
    allowed = {"host", "hostaddr", "port", "dbname", "user", "password",
               "sslmode", "sslrootcert", "sslcert", "sslkey"}
    if set(parts) - allowed:
        raise ManualMigrationError("Nicht unterstuetzte DSN-Option (service/options/Umleitungen sind unzulaessig).")
    if any(os.environ.get(key) for key in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS")):
        raise ManualMigrationError("PGSERVICE, PGHOSTADDR und PGOPTIONS muessen fuer diesen Import leer sein.")
    host, port, dbname, user, password = (parts.get(k) for k in ("host", "port", "dbname", "user", "password"))
    if (not host or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,253}", host)
            or not port or not port.isdecimal() or not 1 <= int(port) <= 65535
            or not dbname or not user or not password):
        raise ManualMigrationError("Host, Port, Datenbank, Benutzer und Passwort ausdruecklich angeben.")
    # Numeric destinations are pinned explicitly. A private DNS endpoint
    # requires a user-supplied literal hostaddr, verified by TLS hostname.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    pin = parts.get("hostaddr") or (str(literal) if literal else "")
    try:
        address = ipaddress.ip_address(pin)
    except ValueError:
        raise ManualMigrationError("Fuer DNS-Ziele zusaetzlich die private numerische hostaddr angeben.") from None
    if literal is not None and address != literal:
        raise ManualMigrationError("host und hostaddr duerfen nicht auf verschiedene IPs zeigen.")
    allowed_networks = tuple(ipaddress.ip_network(net) for net in
                             ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
    if not address.is_loopback and not any(address in net for net in allowed_networks):
        raise ManualMigrationError("Nur Loopback oder private LAN/VPN-Ziele; keine oeffentliche DB-Verbindung.")
    sslmode = parts.get("sslmode") or ("prefer" if address.is_loopback else "verify-full")
    if not address.is_loopback and sslmode != "verify-full":
        raise ManualMigrationError("Nichtlokales PostgreSQL-Ziel erfordert sslmode=verify-full.")
    if literal is None and sslmode != "verify-full":
        raise ManualMigrationError("DNS-Ziel erfordert sslmode=verify-full.")
    pinned = {k: v for k, v in parts.items() if k in {"sslrootcert","sslcert","sslkey"}}
    return make_conninfo(host=host, hostaddr=str(address), port=port, dbname=dbname,
                         user=user,password=password,sslmode=sslmode,
                         options="-c search_path=pg_catalog",connect_timeout=5,gssencmode="disable", **pinned)


def dedicated_target(raw):
    """The actual manual CLI never writes into test/demo/system databases."""
    from psycopg.conninfo import conninfo_to_dict
    parts=conninfo_to_dict(target_dsn(raw))
    name=parts["dbname"].casefold()
    if name.startswith("felxisuite_test") or name in {"postgres","template0","template1","sortware_demo"}:
        raise ManualMigrationError("Fuer echte Profile eine neue dedizierte Migrationsdatenbank waehlen; nicht Demo/Test/System-DB.")
    return parts


def create_dedicated_database(raw, name):
    """After a separate user's typed confirmation, create only a NEW local DB.

    No automatic DROP or retry after uncertainty; the operator can inspect
    the exact generated name. No source data is written by this step.
    """
    from psycopg import connect,sql
    from psycopg.conninfo import conninfo_to_dict,make_conninfo
    if not re.fullmatch(r"sortware_migration_[0-9a-f]{32}",name):
        raise ManualMigrationError("Nur neu generierter Migrations-Datenbankname erlaubt.")
    parts=conninfo_to_dict(target_dsn(raw))
    if (parts["host"],parts["hostaddr"],parts["port"],parts["dbname"],parts["user"]) != (
            "127.0.0.1","127.0.0.1","55432","felxisuite_test","felxisuite_test"):
        raise ManualMigrationError("LocalDocker erwartet den ausdruecklich lokalen vorgesehenen Docker-Adminzugang.")
    ds=target_dsn(raw)
    with connect(ds,autocommit=True) as conn:
        if conn.execute("SELECT 1 FROM pg_catalog.pg_database WHERE datname=%s",(name,)).fetchone():
            raise ManualMigrationError("Migrationsdatenbank besteht bereits; kein Ueberschreiben.")
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
    # Reconstitute only allowed explicit DSN components; no search_path
    # option from the pinned admin connection is ever re-used as input.
    keep={k:v for k,v in parts.items() if k in {"host","hostaddr","port","user","password","sslmode","sslrootcert","sslcert","sslkey"}}
    return make_conninfo(dbname=name,**keep)


def _assert_private_schema(conn, schema):
    """Refuse unexpected default grants that would expose staged payloads."""
    schema_grants = conn.execute("""
        SELECT 1 FROM pg_catalog.pg_namespace n,
            LATERAL pg_catalog.aclexplode(COALESCE(n.nspacl,pg_catalog.acldefault('n',n.nspowner))) x
        WHERE n.nspname=%s AND x.grantee<>n.nspowner LIMIT 1
        """,(schema,)).fetchone()
    table_grants = conn.execute("""
        SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace,
            LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,pg_catalog.acldefault(
                CASE WHEN c.relkind='S' THEN 'S'::pg_catalog."char" ELSE 'r'::pg_catalog."char" END,
                c.relowner))) x
        WHERE n.nspname=%s AND c.relkind IN ('r','p','S','v','m','f')
          AND x.grantee<>c.relowner LIMIT 1
        """,(schema,)).fetchone()
    if schema_grants or table_grants:
        raise ManualMigrationError("Zielschema/Tabellen haetten unerwartete Standardfreigaben. Kein Import.")


def _initialize(conn, schema):
    from server.db import install_schema
    if conn.execute("SELECT current_schema() AS name").fetchone()["name"] != schema:
        raise ManualMigrationError("Falscher SQL-Schema-Kontext; kein Import.")
    install_schema(conn)
    if conn.execute("SELECT current_schema() AS name").fetchone()["name"] != schema:
        raise ManualMigrationError("Schema-Kontext wurde unerwartet geaendert.")


def import_stage(archive, manifest, dsn, schema, *, allow_partial=False, expected_full_sha256=None):
    """Single transaction builds and verifies a NEW, owner-only staging schema."""
    from psycopg import connect, sql
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    from server.profile_archive import store_archive
    from server.full_profile_projection import plan_full_profile,store_full_profile
    from server.resources import number_key
    schema = staging_schema(schema)
    validated_projection(manifest, allow_partial=allow_partial)
    # No external manifest substitution or tampering between planning and import.
    if build_projection(archive) != manifest:
        raise ManualMigrationError("Projektion stimmt nicht mehr mit eingefrorenem Snapshot ueberein.")
    full_plan=plan_full_profile(archive,manifest)
    if expected_full_sha256 is not None and m._digest(full_plan)!=expected_full_sha256:
        raise ManualMigrationError("Vollprofil-Plan stimmt nicht mit bestaetigtem Hash ueberein.")
    endpoint=target_dsn(dsn)
    archive_id=uuid4()
    with connect(endpoint,row_factory=dict_row) as conn:
        conn.execute("SET LOCAL statement_timeout='120s'")
        conn.execute("SET LOCAL lock_timeout='5s'")
        conn.execute("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s,0))",
                     ("sortware-manual-migration:"+schema,))
        found=conn.execute("SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname=%s",(schema,)).fetchone()
        if found:
            raise ManualMigrationError("Staging-Schema besteht bereits. Keine Wiederholung oder Ueberschreibung.")
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(sql.Identifier(schema)))
        # Every DDL/DML step is in this transaction. Never initialize an
        # active application's schema or import users/passwords/roles.
        _initialize(conn,schema)
        tenant=manifest["tenant_id"]
        conn.execute("INSERT INTO tenants(id,name) VALUES(%s,%s)",(tenant,"Migrierter lokaler Profilstand (Staging)"))
        for company in manifest["companies"]:
            conn.execute("INSERT INTO companies(id,tenant_id,name) VALUES(%s,%s,%s)",
                         (company["id"], tenant, company["name"]))
        for item in manifest["resources"]:
            conn.execute("""INSERT INTO resource_records(tenant_id,company_id,kind,id,business_number,data,revision)
                         VALUES(%s,%s,%s,%s,%s,%s,1)""",
                         (tenant,item["company_id"],item["kind"],item["id"],item["data"][number_key(item["kind"])],Jsonb(item["data"])))
        store_archive(conn,archive,archive_id)
        full_digest=store_full_profile(conn,archive,archive_id,full_plan,manifest)
        if not m._contents_match(conn,manifest):
            raise ManualMigrationError("Stammdaten-Abgleich fehlgeschlagen: Staging-Transaktion zurueckgesetzt.")
        if conn.execute("SELECT count(*) AS n FROM server_users").fetchone()["n"] or conn.execute("SELECT count(*) AS n FROM memberships").fetchone()["n"]:
            raise ManualMigrationError("Unerwartete Benutzerfreigaben im Staging-Schema.")
        conn.execute("""CREATE TABLE manual_migration_receipt (
          singleton boolean PRIMARY KEY CHECK(singleton), tenant_id uuid NOT NULL REFERENCES tenants(id),
          source_sha256 char(64) NOT NULL, master_manifest_sha256 char(64) NOT NULL,
          dataset_sha256 char(64) NOT NULL,
          archive_id uuid NOT NULL, archive_manifest_sha256 char(64) NOT NULL,
          included_counts jsonb NOT NULL, omitted_field_counts jsonb NOT NULL,
          full_profile_manifest jsonb NOT NULL, full_profile_sha256 char(64) NOT NULL,
          unresolved_count integer NOT NULL CHECK(unresolved_count >= 0),
          status text NOT NULL CHECK(status='staging_not_activated'),
          created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""INSERT INTO manual_migration_receipt
           (singleton,tenant_id,source_sha256,master_manifest_sha256,dataset_sha256,archive_id,archive_manifest_sha256,
            included_counts,omitted_field_counts,unresolved_count,full_profile_manifest,full_profile_sha256,status)
           VALUES(true,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'staging_not_activated')""",
            (tenant,manifest["source_sha256"],manifest["manifest_sha256"],manifest["dataset_sha256"],archive_id,
             archive.manifest_digest,Jsonb(manifest["included_counts"]),
             Jsonb(manifest["omitted_field_counts"]),len(manifest["unresolved"]),Jsonb(full_plan),full_digest))
        _assert_private_schema(conn,schema)
        # Byte/hash checks were performed by archive store; no API grants.
    return {"status":"staging_not_activated","schema":schema,"tenant_id":tenant,
            "archive_id":str(archive_id),"archive_manifest_sha256":archive.manifest_digest,
            "master_manifest_sha256":manifest["manifest_sha256"],
            "included_counts":manifest["included_counts"],"full_profile_sha256":full_digest,
            "full_table_counts":{t:v["count"] for t,v in full_plan["tables"].items()}, "full_assets":len(full_plan["assets"]),"full_mail_counts":{t:v["count"] for t,v in full_plan["mail"].items()}}


def verify_stage(dsn,schema,*,number_policies=None):
    """Read-only receipt, current master dataset, full domain rows and archive check."""
    from server.full_profile_projection import verify_full_profile,ProjectionError
    from psycopg import connect,sql
    from psycopg.rows import dict_row
    schema=staging_schema(schema)
    with connect(target_dsn(dsn),row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        found=conn.execute("SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname=%s",(schema,)).fetchone()
        if not found:
            return {"status":"not_found","schema":schema}
        conn.execute(sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(sql.Identifier(schema)))
        if conn.execute("SELECT current_schema() AS name").fetchone()["name"]!=schema:
            raise ManualMigrationError("Falscher SQL-Schema-Kontext.")
        if not conn.execute("SELECT pg_catalog.to_regclass('manual_migration_receipt') AS found").fetchone()["found"]:
            raise ManualMigrationError("Zielschema besteht ohne verifizierbare Migrationsquittung. Nicht erneut importieren.")
        receipt=conn.execute("SELECT * FROM manual_migration_receipt WHERE singleton=true").fetchone()
        if not receipt or receipt["status"]!="staging_not_activated":
            raise ManualMigrationError("Migrationsquittung fehlt oder wurde geaendert. Nicht erneut importieren.")
        tenant=str(receipt["tenant_id"])
        if not m._contents_match(conn,{"tenant_id":tenant,"dataset_sha256":receipt["dataset_sha256"].strip()}):
            raise ManualMigrationError("Stammdaten weichen von Migrationsquittung ab. Nicht erneut importieren.")
        archive=conn.execute("SELECT manifest,manifest_sha256 FROM profile_archives WHERE id=%s",(receipt["archive_id"],)).fetchone()
        if (not archive or archive["manifest_sha256"].strip()!=receipt["archive_manifest_sha256"].strip()
            or m._digest(archive["manifest"])!=archive["manifest_sha256"].strip()):
            raise ManualMigrationError("Archivmanifest stimmt nicht mit Migrationsquittung ueberein.")
        expected=archive["manifest"]["entries"]
        actual=conn.execute("""SELECT name,size_bytes,sha256,row_count
                      FROM profile_archive_entries WHERE archive_id=%s""",
                      (receipt["archive_id"],)).fetchall()
        found_entries=[{"name":r["name"],"size":r["size_bytes"],"sha256":r["sha256"].strip(),"count":r["row_count"]} for r in actual]
        if sorted(found_entries,key=lambda e:e["name"])!=expected:
            raise ManualMigrationError("Archiv-Eintraege stimmen nicht. Nicht erneut importieren.")
        # Verify the actual saved bytes, not just sizes or metadata. A server-
        # side cursor keeps even large archives in bounded memory.
        for entry in expected:
            digest=hashlib.sha256()
            size=0
            with conn.cursor(name="manual_verify_"+uuid4().hex[:16]) as cursor:
                cursor.itersize=8
                cursor.execute("""SELECT ordinal,content FROM profile_archive_chunks
                               WHERE archive_id=%s AND name=%s ORDER BY ordinal""",
                               (receipt["archive_id"],entry["name"]))
                for ordinal,row in enumerate(cursor):
                    data=row["content"]
                    if row["ordinal"]!=ordinal or not 1<=len(data)<=1048576:
                        raise ManualMigrationError("Archiv-Chunks unvollstaendig. Nicht erneut importieren.")
                    size+=len(data)
                    digest.update(data)
            if (size,digest.hexdigest())!=(entry["size"],entry["sha256"]):
                raise ManualMigrationError("Archiv-Hash oder Groesse stimmt nicht. Nicht erneut importieren.")
        if (conn.execute("SELECT count(*) AS n FROM memberships").fetchone()["n"]
            or conn.execute("SELECT count(*) AS n FROM server_users").fetchone()["n"]
            or conn.execute("SELECT count(*) AS n FROM tenants").fetchone()["n"]!=1
            or conn.execute("SELECT count(*) AS n FROM profile_archives").fetchone()["n"]!=1):
            raise ManualMigrationError("Staging wurde inzwischen erweitert oder freigegeben; keine unveraenderte Quittung.")
        if not receipt.get("full_profile_manifest") or not receipt.get("full_profile_sha256"):
            raise ManualMigrationError("Altes Staging ohne Vollprofil-Quittung; keine Vollprofil-Verifikation.")
        full_plan=receipt["full_profile_manifest"]
        full_digest=receipt["full_profile_sha256"].strip()
        if m._digest(full_plan)!=full_digest or full_plan.get("archive_manifest_sha256")!=archive["manifest_sha256"].strip():
            raise ManualMigrationError("Vollprofil-Quittung stimmt nicht.")
        try:
            if verify_full_profile(conn,receipt["archive_id"],full_plan)!=full_digest:
                raise ManualMigrationError("Vollprofil-Hash stimmt nicht.")
        except ProjectionError as exc:
            raise ManualMigrationError(str(exc)) from None
        from server.document_history_audit import audit_stage
        number_history=audit_stage(conn,receipt["archive_id"])
        reviewed_plan={}
        if number_policies is not None:
            from server.native_numbering_plan import plan_stage,NumberHistoryPlanError
            try:reviewed_plan["native_number_plan"]=plan_stage(conn,receipt["archive_id"],number_policies)
            except NumberHistoryPlanError as exc:raise ManualMigrationError(str(exc)) from None
        return {"status":"staging_exists_verified","schema":schema,
                "tenant_id":tenant,"archive_id":str(receipt["archive_id"]),
                "master_manifest_sha256":receipt["master_manifest_sha256"].strip(),
                "archive_manifest_sha256":receipt["archive_manifest_sha256"].strip(),
                "included_counts":receipt["included_counts"],"full_profile_sha256":full_digest,
                "full_table_counts":{t:v["count"] for t,v in full_plan["tables"].items()}, "full_assets":len(full_plan["assets"]),"full_mail_counts":{t:v["count"] for t,v in full_plan["mail"].items()}, "number_history_readiness":number_history,**reviewed_plan}


def summary(archive, manifest, *, number_policies=None):
    # No field values, names, credentials, file paths or raw archive rows.
    from server.full_profile_projection import plan_full_profile
    full_plan=plan_full_profile(archive,manifest)
    from server.document_history_audit import audit_archive
    number_history=audit_archive(archive)
    reviewed_plan={}
    if number_policies is not None:
        from server.native_numbering_plan import plan_archive,NumberHistoryPlanError
        try:reviewed_plan["native_number_plan"]=plan_archive(archive,number_policies)
        except NumberHistoryPlanError as exc:raise ManualMigrationError(str(exc)) from None
    reasons={}
    for item in manifest["unresolved"]:
        reasons[item["reason"]]=reasons.get(item["reason"],0)+1
    return {"status":"geprueft_nicht_importiert",
            "source_counts":manifest["source_counts"],
            "included_counts":manifest["included_counts"],
            "omitted_field_counts":manifest["omitted_field_counts"],
            "excluded_table_counts":manifest["excluded_table_counts"],
            "additional_excluded_table_count":manifest["additional_excluded_table_count"],
            "unresolved_reasons":reasons,
            "archive_table_counts":archive.manifest["table_source_counts"],
            "archive_decoded_content_objects":archive.manifest["decoded_content_objects"],
            "archive_omissions":archive.manifest["omissions"],
            "include_eml":archive.manifest.get("include_eml",False),
            "archive_entries":len(archive.manifest["entries"]),
            "full_profile_sha256":m._digest(full_plan),
            "full_table_counts":{t:v["count"] for t,v in full_plan["tables"].items()},
            "full_scope_counts":{t:v["scopes"] for t,v in full_plan["tables"].items() if v["scopes"]},
            "full_assets":len(full_plan["assets"]),
            "number_history_readiness":number_history,
            **reviewed_plan,
            "full_mail_counts":{t:v["count"] for t,v in full_plan["mail"].items()},
            "archive_bytes":sum(entry["size"] for entry in archive.manifest["entries"]),
            "archive_manifest_sha256":archive.manifest_digest,
            "master_manifest_sha256":manifest["manifest_sha256"]}


def _show(value):
    print(json.dumps(value,ensure_ascii=False,indent=2))


def _write_report(path, source, result):
    if path is None:
        return
    path=Path(path).expanduser().absolute()
    parent=m._assert_plain_dir(path.parent)
    if parent == source or parent.is_relative_to(source):
        raise ManualMigrationError("Bericht darf nicht in der Profilquelle angelegt werden.")
    with path.open("x",encoding="utf-8") as file:
        json.dump(result,file,ensure_ascii=False,indent=2)
        file.write("\n")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,help="Absoluter lokaler Datenordner (sonst gespeicherte lokale Startquelle)")
    parser.add_argument("--execute",action="store_true",help="Nach Pruefung und manueller Bestaetigung ins neue Staging-Schema kopieren.")
    parser.add_argument("--verify-target",action="store_true",help="Nur Zielquittung lesen, keine lokale Quelle; exaktes --schema erforderlich.")
    parser.add_argument("--local-docker",action="store_true",help="Ausdruecklich eine neue dedizierte Datenbank im lokalen Docker-Cluster anlegen.")
    parser.add_argument("--schema",help="Eindeutiger neuer Staging-Schemaname (sonst zufaellig).")
    parser.add_argument("--allow-partial",action="store_true",help="Vollprofil-Staging plus derzeit begrenzte Laufzeit-Stammdatenprojektion und ausgewiesene Ausschluesse akzeptieren.")
    parser.add_argument("--include-eml",action="store_true",help="Auch verwaltete EML-Anlagen als private opake Archivdateien, kein Mailcache.")
    parser.add_argument("--report",type=Path,help="Optionaler neuer, lokaler JSON-Bericht ausserhalb der Quelle.")
    args=parser.parse_args(argv)
    try:
        if args.verify_target:
            if args.execute or args.local_docker or args.source or not args.schema or args.allow_partial or args.include_eml or args.report:
                raise ManualMigrationError("Verify ist ein eigener, lesender Modus: ausschliesslich genaues Schema und explizite Ziel-DSN.")
            stage=staging_schema(args.schema)
            raw=os.environ.get("SORTWARE_MIGRATION_DSN") or getpass.getpass("Administrative PostgreSQL-DSN (verdeckt): ")
            parts=dedicated_target(raw)
            print("Lesendes Ziel:",parts["host"],"IP",parts["hostaddr"],"DB",parts["dbname"],"Schema",stage)
            if not sys.stdin.isatty() or input("STAGING PRUEFEN "+stage+" eingeben: ")!="STAGING PRUEFEN "+stage:
                raise ManualMigrationError("Keine manuelle Zielbestaetigung.")
            result=verify_stage(raw,stage)
            _show(result)
            return 0 if result["status"]=="staging_exists_verified" else 4
        if args.local_docker and not args.execute:
            raise ManualMigrationError("Docker-Datenbankanlage nur beim expliziten Import.")
        source=source_path(args.source)
        print("Lokale Quelle:",source)
        print("FelxiSuite muss geschlossen sein. Die Quelle bleibt unveraendert.")
        if not sys.stdin.isatty() or input("Zum Lesen des angezeigten Profils QUELLE LESEN eingeben: ") != "QUELLE LESEN":
            raise ManualMigrationError("Keine manuelle Quellenbestaetigung; abgebrochen.")
        if args.include_eml:
            print("EML-Anlagen koennen private Inhalte und Zugangsdaten enthalten. Nur als unverarbeitete Datei archiviert; kein Mailabruf/Versand/Cache.")
            if input("EML ARCHIVIEREN ausdruecklich eingeben: ")!="EML ARCHIVIEREN":
                raise ManualMigrationError("EML-Uebernahme nicht bestaetigt.")
        if args.report:
            path=args.report.expanduser().absolute()
            parent=m._assert_plain_dir(path.parent)
            if path.exists() or path.is_symlink() or parent==source or parent.is_relative_to(source):
                raise ManualMigrationError("Berichtsziel existiert bereits, ist umgeleitet oder innerhalb der Quelle.")
        with locked_capture(source,include_eml=args.include_eml) as archive:
            projection=build_projection(archive)
            info=summary(archive,projection)
            _show(info)
            print("Alle erlaubten V11-Fachzeilen und Assets werden in getrennte Vollprofil-Tabellen kopiert; keine produktive API-Freigabe.")
            print("Es wird weder das lokale Startprofil gewechselt, noch ein Benutzer freigegeben.")
            if not args.execute:
                _write_report(args.report,source,info)
                return 0
            validated_projection(projection,allow_partial=args.allow_partial)
            stage=staging_schema(args.schema)
            raw=os.environ.get("SORTWARE_MIGRATION_DSN") or getpass.getpass("Administrative PostgreSQL-DSN (verdeckt): ")
            if args.local_docker:
                name="sortware_migration_"+uuid4().hex
                print("Neue dedizierte Datenbank im lokalen Docker-Cluster:",name)
                print("Die Test-/Demo-Datenbank wird nicht mit Profildaten befuellt.")
                if input("DATENBANK ANLEGEN "+name+" eingeben: ")!="DATENBANK ANLEGEN "+name:
                    raise ManualMigrationError("Neue Datenbank nicht bestaetigt.")
                try:
                    raw=create_dedicated_database(raw,name)
                except (Exception,KeyboardInterrupt):
                    print("Datenbankanlage unklar: exakt",name,"administrativ pruefen; nicht mit anderem Namen wiederholen.",file=sys.stderr)
                    return 5
            parts=dedicated_target(raw)
            print("Ziel:",parts["host"],"IP",parts["hostaddr"],"Port",parts["port"],"DB",parts["dbname"],"Schema",stage)
            expected="STAGING IMPORT "+stage+" "+info["full_profile_sha256"][:12]
            print("Nur dieses neue, nicht freigegebene Schema wird angelegt. Bestehende Daten bleiben unveraendert.")
            print("Manuell bestaetigen:",expected)
            if input("> ")!=expected:
                raise ManualMigrationError("Import nicht bestaetigt; keine Zieltransaktion begonnen.")
            try:
                result=import_stage(archive,projection,raw,stage,allow_partial=args.allow_partial,expected_full_sha256=info["full_profile_sha256"])
            except (Exception,KeyboardInterrupt):
                # Connection loss during COMMIT may be an unknown outcome.
                print("Importergebnis unklar. Genau dieses Ziel pruefen:",parts["dbname"],stage,file=sys.stderr)
                print("Nicht mit neuem Schema wiederholen. Modus --verify-target --schema",stage,"verwenden.",file=sys.stderr)
                return 5
            _show(result)
            try:
                _write_report(args.report,source,{**info,**result})
            except (OSError,ManualMigrationError,m.MigrationError):
                print("Import ist VERIFIZIERT GESPEICHERT, nur der optionale Bericht konnte nicht geschrieben werden. Nicht erneut importieren.",file=sys.stderr)
                return 3
            return 0
    except (ManualMigrationError,m.MigrationError) as exc:
        print("Abbruch:",str(exc),file=sys.stderr)
        return 2
    except (OSError,ValueError,TypeError,RuntimeError,sqlite3.Error):
        print("Abbruch: Profil-/Snapshot-/Berichtspruefung fehlgeschlagen. Keine automatische Freigabe.",file=sys.stderr)
        return 2
    except Exception:
        # Database exceptions can include source payloads or credentials;
        # never print their raw messages or stack traces to the console.
        print("Abbruch: Zieltransaktion fehlgeschlagen. Keine automatische Freigabe.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
