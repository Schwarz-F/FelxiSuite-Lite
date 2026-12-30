"""Relational PostgreSQL staging of every allowed, sanitized V11 source row.

The independently verified custody archive remains immutable. Full-profile
rows are an administrative projection, not a live runtime/API activation.
"""
from collections import Counter
import hashlib
import json
from uuid import uuid4

from server.profile_archive import CHUNK, _canonical, _hash, _json
from server import migration as m
from server.full_profile import TABLE_COLUMNS, TABLE_ORDER, TABLE_PK, INTEGER_FIELDS, SCOPE_TABLES, JSON_FIELDS, validate_row, scope_for, build_company_index


class ProjectionError(ValueError):
    """Safe, operator-facing projection refusal without row contents."""


def _entries(archive):
    if _hash(archive.manifest) != archive.manifest_digest:
        raise ProjectionError("Vollprofil: Archivmanifest stimmt nicht.")
    entries = {e.name:e for e in archive.entries}
    expected = [{"name":e.name,"size":e.size,"sha256":e.sha256,"count":e.count}
                for e in sorted(entries.values(), key=lambda e:e.name)]
    if len(entries)!=len(archive.entries) or expected!=archive.manifest["entries"]:
        raise ProjectionError("Vollprofil: Archiv-Eintrage stimmen nicht.")
    if {n for n in entries if n.startswith("table/")}!={"table/"+t for t in TABLE_ORDER}:
        raise ProjectionError("Vollprofil: Fachtabellen fehlen oder sind unbekannt.")
    source_counts=archive.manifest["table_source_counts"]
    if set(source_counts)!=set(TABLE_ORDER)|{"content_objects"}:
        raise ProjectionError("Vollprofil: Quell-Tabellenzaehlung unvollstaendig.")
    for table in TABLE_ORDER:
        excluded=archive.manifest["omissions"].get("credential_meta_rows",0) if table=="meta" else 0
        if source_counts[table]-excluded!=entries["table/"+table].count:
            raise ProjectionError("Vollprofil: Quell-/Archiv-Zeilenanzahl widerspricht sich.")
    if any(not (n.startswith("table/") or n.startswith("asset/") or n.startswith("mail/")) for n in entries):
        raise ProjectionError("Vollprofil: unbekannter Archiv-Eintrag.")
    return entries


def _rows(entry, table):
    count=0; size=0; digest=hashlib.sha256()
    with entry.path.open("rb") as stream:
        for line in stream:
            digest.update(line); size+=len(line); count+=1
            row=_json(line)
            if _canonical(row)+b"\n"!=line:
                raise ProjectionError("Vollprofil: nichtkanonische Archivzeile.")
            yield validate_row(table,row)
    if (count,size,digest.hexdigest())!=(entry.count,entry.size,entry.sha256):
        raise ProjectionError("Vollprofil: Quell-Tabellenhash stimmt nicht.")


def _projected(table,row,companies):
    result=dict(row)
    if table in SCOPE_TABLES:
        result["scope_kind"],result["scope_company_id"]=scope_for(table,row,companies)
    return result


def _digest_rows(rows):
    # The source NDJSON is ordered by its original V11 primary key.
    # PostgreSQL uses matching integer order / explicit binary C collation
    # on text PKs, avoiding locale differences and unbounded hash lists.
    count=0; scopes=Counter(); digest=hashlib.sha256()
    for row in rows:
        digest.update(hashlib.sha256(_canonical(row)).digest())
        count+=1
        if "scope_kind" in row:
            scopes[row["scope_kind"]]+=1
    return {"count":count,"sha256":digest.hexdigest(),"scopes":dict(sorted(scopes.items()))}

def _asset_info(entries):
    return [{"name":e.name,"size_bytes":e.size,"sha256":e.sha256,"row_count":e.count,"scope_kind":"unresolved"}
            for e in sorted(entries.values(),key=lambda e:e.name) if e.name.startswith("asset/")]


def _plan(archive, entries, master, writer=None):
    companies=list(_rows(entries["table/companies"],"companies"))
    company_index=build_company_index(companies)
    summaries={}
    for table in TABLE_ORDER:
        def projected():
            for row in _rows(entries["table/"+table],table):
                out=_projected(table,row,company_index)
                if writer is not None:
                    writer(table,out)
                yield out
        summaries[table]=_digest_rows(projected())
        if summaries[table]["count"]!=entries["table/"+table].count:
            raise ProjectionError("Vollprofil: Tabellenanzahl stimmt nicht.")
    from server.full_mail_profile import plan_mail_entries
    company_ids={c["id"] for c in master["companies"]}
    mappings=[]
    for row in companies:
        mapped=m._row_id(master["namespace"],"companies",row)
        if mapped in company_ids:
            mappings.append({"source_company_id":row["id"],"server_company_id":mapped})
    if {r["server_company_id"] for r in mappings}!=company_ids or len(mappings)!=len(company_ids):
        raise ProjectionError("Vollprofil: Server-Firmenidentitaet nicht exakt zuordenbar.")
    return {"format":"sortware-full-profile-projection-v1","archive_manifest_sha256":archive.manifest_digest,
            "tables":summaries,"assets":_asset_info(entries),"mail":plan_mail_entries(entries),
            "tenant_id":master["tenant_id"],"company_bridge":sorted(mappings,key=lambda r:r["source_company_id"])}


def plan_full_profile(archive,master):
    """Read and validate the safe spool without reading the raw profile again."""
    return _plan(archive,_entries(archive),master)


def store_full_profile(conn, archive, profile_id, expected, master):
    """Inside caller's fresh transaction; never commit or grant access."""
    from psycopg import sql
    from psycopg.pq import TransactionStatus
    from psycopg.types.json import Jsonb
    if conn.info.transaction_status!=TransactionStatus.INTRANS:
        raise ProjectionError("Vollprofil: Schreibtransaktion erforderlich.")
    schema=conn.execute("SELECT current_schema() AS name").fetchone()["name"]
    if not schema.startswith("sortware_stage_"):
        raise ProjectionError("Vollprofil: isoliertes Staging-Schema erforderlich.")
    entries=_entries(archive)
    conn.execute("INSERT INTO full_profiles(id,manifest_sha256) VALUES(%s,%s)",(profile_id,archive.manifest_digest))
    def writer(table,row):
        keys=list(row)
        cols=["profile_id",*keys]
        vals=[profile_id,*[Jsonb(row[k]) if k in JSON_FIELDS else row[k] for k in keys]]
        conn.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(sql.Identifier("full_"+table),
            sql.SQL(",").join(map(sql.Identifier,cols)),sql.SQL(",").join(sql.Placeholder() for _ in cols)),vals)
    plan=_plan(archive,entries,master,writer)
    if plan!=expected:
        raise ProjectionError("Vollprofil: Projektion stimmt nicht mit geprueftem Plan.")
    for info in plan["assets"]:
        name=info["name"]
        conn.execute("INSERT INTO full_assets(profile_id,name,size_bytes,sha256,row_count,scope_kind) VALUES(%s,%s,%s,%s,%s,%s)",
                     (profile_id,name,info["size_bytes"],info["sha256"],info["row_count"],info["scope_kind"]))
        digest=hashlib.sha256(); size=0; ordinal=0
        with entries[name].path.open("rb") as stream:
            while data:=stream.read(CHUNK):
                size+=len(data);digest.update(data)
                conn.execute("INSERT INTO full_asset_chunks(profile_id,name,ordinal,content) VALUES(%s,%s,%s,%s)",(profile_id,name,ordinal,data))
                ordinal+=1
        if (size,digest.hexdigest())!=(info["size_bytes"],info["sha256"]):
            raise ProjectionError("Vollprofil: Asset-Quellhash stimmt nicht.")
    conn.execute("INSERT INTO full_profile_tenants(profile_id,tenant_id) VALUES(%s,%s)",(profile_id,plan["tenant_id"]))
    for mapping in plan["company_bridge"]:
        conn.execute("INSERT INTO full_company_scope_map(profile_id,source_company_id,tenant_id,server_company_id) VALUES(%s,%s,%s,%s)",
                     (profile_id,mapping["source_company_id"],plan["tenant_id"],mapping["server_company_id"]))
    from server.full_mail_profile import project_mail_entries
    project_mail_entries(conn,profile_id,entries,plan["mail"])
    verify_full_profile(conn,profile_id,expected)
    conn.execute("SELECT reserve_profile_customer_numbers(%s)",(profile_id,))
    return _hash(expected)


def verify_full_profile(conn,profile_id,expected):
    """Read actual relational rows, scope and asset bytes; no source access."""
    from psycopg import sql
    profile=conn.execute("SELECT id,manifest_sha256 FROM full_profiles").fetchall()
    if len(profile)!=1 or profile[0]["id"]!=profile_id or profile[0]["manifest_sha256"].strip()!=expected["archive_manifest_sha256"]:
        raise ProjectionError("Vollprofil: Profilidentitaet stimmt nicht.")
    if set(expected["tables"])!=set(TABLE_ORDER):
        raise ProjectionError("Vollprofil: unvollstaendige Quittung.")
    for table in TABLE_ORDER:
        keys=list(TABLE_COLUMNS[table])
        if table in SCOPE_TABLES:
            keys += ["scope_kind","scope_company_id"]
            changed=conn.execute(sql.SQL("SELECT 1 FROM {} WHERE profile_id=%s AND revision<>1 LIMIT 1").format(sql.Identifier("full_"+table)),(profile_id,)).fetchone()
            if changed:
                raise ProjectionError("Vollprofil: Revision wurde veraendert.")
        with conn.cursor(name="full_rows_"+uuid4().hex[:16]) as cursor:
            cursor.itersize=128
            order=sql.SQL(",").join(sql.Identifier(k) if k in INTEGER_FIELDS else sql.SQL("{} COLLATE \"C\"").format(sql.Identifier(k)) for k in TABLE_PK[table])
            cursor.execute(sql.SQL("SELECT {} FROM {} WHERE profile_id=%s ORDER BY {}").format(sql.SQL(",").join(map(sql.Identifier,keys)),sql.Identifier("full_"+table),order),(profile_id,))
            actual=_digest_rows(cursor)
        if actual!=expected["tables"][table]:
            raise ProjectionError("Vollprofil: Tabellenhash, Zeilenanzahl oder Zuordnung weicht ab.")
    found=conn.execute("SELECT name,size_bytes,sha256,row_count,scope_kind FROM full_assets WHERE profile_id=%s",(profile_id,)).fetchall()
    actual_assets=[{**r,"sha256":r["sha256"].strip()} for r in found]
    if sorted(actual_assets,key=lambda r:r["name"])!=expected["assets"]:
        raise ProjectionError("Vollprofil: Asset-Metadaten weichen ab.")
    for info in expected["assets"]:
        size=0; digest=hashlib.sha256()
        with conn.cursor(name="full_assets_"+uuid4().hex[:16]) as cursor:
            cursor.itersize=8
            cursor.execute("SELECT ordinal,content FROM full_asset_chunks WHERE profile_id=%s AND name=%s ORDER BY ordinal",(profile_id,info["name"]))
            for index,row in enumerate(cursor):
                data=row["content"]
                if row["ordinal"]!=index or not 1<=len(data)<=CHUNK:
                    raise ProjectionError("Vollprofil: Asset-Chunks unvollstaendig.")
                size+=len(data);digest.update(data)
        if (size,digest.hexdigest())!=(info["size_bytes"],info["sha256"]):
            raise ProjectionError("Vollprofil: Asset-Hash stimmt nicht.")
    bridge=conn.execute("SELECT tenant_id FROM full_profile_tenants WHERE profile_id=%s",(profile_id,)).fetchall()
    if len(bridge)!=1 or str(bridge[0]["tenant_id"])!=expected["tenant_id"]:
        raise ProjectionError("Vollprofil: Tenant-Bruecke weicht ab.")
    found=conn.execute("SELECT source_company_id,server_company_id,tenant_id FROM full_company_scope_map WHERE profile_id=%s ORDER BY source_company_id",(profile_id,)).fetchall()
    if any(str(r["tenant_id"])!=expected["tenant_id"] for r in found) or [{"source_company_id":r["source_company_id"],"server_company_id":str(r["server_company_id"])} for r in found]!=expected["company_bridge"]:
        raise ProjectionError("Vollprofil: Firmen-Bruecke weicht ab.")
    from server.full_mail_profile import verify_mail_profile
    verify_mail_profile(conn,profile_id,expected["mail"])
    return _hash(expected)
