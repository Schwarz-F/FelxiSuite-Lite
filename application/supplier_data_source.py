"""Mandantengebundene, standardmäßig lesende Quelle für das vorhandene LieferantenPanel.

Der Controller lädt über ServerClient.list(..., "suppliers") außerhalb des
GUI-Threads. Der Datenspeicher übernimmt ausschließlich vollständige,
validierte Antworten der aktuellen Scope-Generation.
"""
from copy import deepcopy
from math import isfinite
from uuid import UUID, uuid4

TEXT_FIELDS = frozenset(
    "lieferantennr name ansprechpartner strasse plz ort land telefon email web ust_id "
    "lieferkonditionen notizen status".split()
)
NUMERIC_FIELDS = frozenset("zahlungsziel_tage skonto_prozent skonto_tage".split())


class ServerSupplierDataSource:
    read_only = True

    def __init__(self, *, reference_edit=False):
        self.reference_edit=bool(reference_edit)
        self._scope = None
        self.read_only = True
        self._can_write = False
        self._source_writes=frozenset()
        self._generation = 0
        self._rows = []
        self._records = {}
        self._reference_rows=[]
        self.truncated = False

    def clear(self):
        self._generation += 1
        self.read_only = True
        self._can_write = False
        self._source_writes=frozenset()
        self._scope = None
        self._rows = []
        self._records = {}
        self._reference_rows=[]
        self.truncated = False

    def begin(self, session):
        self.clear()
        if not session or not session.allowed("suppliers", "read"):
            raise PermissionError("Lieferantenbereich nicht freigegeben.")
        scope = str(UUID(session.tenant_id)), str(UUID(session.company_id))
        matches = [m for m in session.memberships
                   if (m.get("tenant_id"), m.get("company_id")) == scope]
        if len(matches) != 1:
            raise ValueError("Unternehmenskontext nicht eindeutig.")
        self._scope = scope
        self._can_write = session.allowed("suppliers", "write")
        self._source_writes=frozenset(kind for kind in ("customers","company-profile") if session.allowed(kind,"write"))
        return self._generation, scope

    def receive(self, ticket, result):
        if self._scope is None or ticket != (self._generation, self._scope):
            return False
        rows, truncated = result[:2]
        from services.server_supplier_references import checked_registry
        references,ref_truncated = checked_registry(result[2],self._scope) if len(result)==3 else ([],False)
        if type(rows) is not list or type(truncated) is not bool:
            raise ValueError("Ungueltige Lieferantenliste.")
        records, received, identities = {}, [], set()
        for entry in rows:
            if (type(entry) is not dict or type(entry.get("data")) is not dict
                    or type(entry.get("revision")) is not int or entry["revision"] < 1
                    or entry.get("deleted") is not False):
                raise ValueError("Ungueltiger Lieferantendatensatz.")
            ident = str(UUID(entry["id"]))
            data = entry["data"]
            if set(data) - TEXT_FIELDS - NUMERIC_FIELDS:
                raise ValueError("Nicht freigegebene Lieferantenfelder.")
            for key, value in data.items():
                if key in TEXT_FIELDS:
                    if type(value) is not str:
                        raise ValueError("Ungueltige Lieferantenstammdaten.")
                else:
                    limit = 100 if key == "skonto_prozent" else 3650
                    if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= limit:
                        raise ValueError("Ungueltige Lieferantenkonditionen.")
                    if key.endswith("_tage") and value != int(value):
                        raise ValueError("Ungueltige Tagesanzahl.")
            nr = data.get("lieferantennr", "")
            if not nr.strip() or not data.get("name", "").strip() or nr in records or ident in identities:
                raise ValueError("Lieferantenidentitaet nicht eindeutig.")
            identities.add(ident)
            records[nr] = {"id":ident, "revision":entry["revision"], "data":deepcopy(data)}
            received.append({**data, "id": ident})
        self._records, self._rows = records, received
        self._reference_rows=references
        self.truncated = truncated or ref_truncated
        return True

    def suppliers(self):
        return deepcopy(self._rows)

    def register_suppliers(self):
        # Purchasing receives only canonical suppliers via suppliers().
        return deepcopy(self._rows+self._reference_rows)

    def reference_fields(self, record):
        from services.server_supplier_references import edit_fields
        if not self.reference_edit or self.read_only or self._scope is None or record.get("source_kind") not in self._source_writes:
            return frozenset()
        if sum(r==record for r in self._reference_rows)!=1:return frozenset()
        return edit_fields(record["source_kind"])

    def prepare_reference(self, record, changes, *, revoke=False):
        fields=self.reference_fields(record)
        if not fields:raise PermissionError("Keine Berechtigung fuer den Ursprung.")
        if type(revoke) is not bool or type(changes) is not dict or set(changes)-fields or revoke==bool(changes):
            raise ValueError("Ungueltige Referenzaenderung.")
        if any(type(v) is not str or len(v)>500 or "\x00" in v for v in changes.values()):
            raise ValueError("Ungueltiges Referenzfeld.")
        return {"resource":"supplier-reference","source_kind":record["source_kind"],"ident":record["source_id"],
                "revision":record["source_revision"],"data":{"changes":dict(changes),"revoke":revoke},
                "key":str(uuid4()),"in_flight":False}

    def revision(self, number):
        record = self._records.get(number)
        return record["revision"] if record else None

    def enable_writes(self):
        if self._scope is None or not self._can_write:
            raise PermissionError("Keine Schreibberechtigung.")
        self.read_only = False

    def prepare_save(self, values, original_number, revision, *, auto_number=False):
        if self.read_only or self._scope is None or not self._can_write:
            raise PermissionError("Keine Schreibberechtigung.")
        if original_number:
            record = self._records.get(original_number)
            if not record or type(revision) is not int or record["revision"] != revision:
                raise ValueError("Datensatz wurde geändert. Bitte neu laden.")
            data = deepcopy(record["data"])
            ident = record["id"]
        else:
            if not auto_number:
                raise ValueError("Serverseitige Lieferantennummernvergabe noch nicht verfuegbar.")
            data, ident, revision = {"lieferantennr":""}, str(uuid4()), None
        if type(values) is not dict or set(values) - TEXT_FIELDS - NUMERIC_FIELDS:
            raise ValueError("Nicht freigegebene Lieferantenfelder.")
        if "lieferantennr" in values and values["lieferantennr"] != data["lieferantennr"]:
            raise ValueError("Lieferantennummer nicht änderbar.")
        for key,value in values.items():
            if key in TEXT_FIELDS:
                length = 8000 if key in ("lieferkonditionen","notizen") else 160 if key == "lieferantennr" else 500
                if type(value) is not str or len(value) > length or "\x00" in value:
                    raise ValueError("Ungültiges Lieferantenfeld.")
            else:
                limit = 100 if key == "skonto_prozent" else 3650
                if type(value) not in (int,float) or not 0 <= value <= limit or not isfinite(value):
                    raise ValueError("Ungültige Lieferantenkonditionen.")
                if key.endswith("_tage") and value != int(value):
                    raise ValueError("Ungültige Tagesanzahl.")
            data[key] = value
        if not str(data.get("name") or "").strip():
            raise ValueError("Bitte einen Namen eingeben.")
        return {"resource":"suppliers", "ident":ident, "data":data, "revision":revision,
                "key":str(uuid4()), "in_flight":False}
