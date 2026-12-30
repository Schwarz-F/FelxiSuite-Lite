"""Data-source seam for the existing KundenTab, not a second UI.

Remote snapshots are only populated by a completed authenticated request off
of the GUI thread. No implicit local read, write, keyring or fallback exists.
Only the current API-supported customer fields are editable; other fields
and domains remain guarded until their explicit server services exist.
"""
from copy import deepcopy
from uuid import UUID,uuid4
from core.customer_property_fields import empty,value_map,normalize,TARGETS

TEXT_FIELDS=frozenset("kundennr name name2 kundentyp strasse plz ort land adresszusatz anrede ansprechpartner email telefon ustid notiz".split())

class ServerCustomerDataSource:
    read_only=True
    def __init__(self, *, supplier_references=False):
        self.supplier_references=bool(supplier_references)
        self._scope=None
        self._company=""
        self._generation=0
        self._rows=[]
        self._records={}
        self.read_only=True
        self.truncated=False
        self._property_config=empty();self.property_revision=None

    def clear(self):
        self._generation+=1
        self._scope=None
        self._company=""
        self._rows=[]
        self._records={}
        self.read_only=True
        self.truncated=False
        self._property_config=empty();self.property_revision=None

    def begin(self,session):
        self.clear()
        if not session or not session.allowed("customers","read"):
            raise PermissionError("Kundenbereich nicht freigegeben.")
        scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
        matches=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==scope]
        if len(matches)!=1 or not str(matches[0].get("company_name") or "").strip():
            raise ValueError("Unternehmenskontext nicht eindeutig.")
        self._scope=scope
        self._company=str(matches[0]["company_name"])
        self.read_only=not session.allowed("customers","write")
        return self._generation,scope

    def receive(self,ticket,result):
        if ticket!=(self._generation,self._scope) or self._scope is None:
            return False
        rows,truncated=result[:2]
        config=result[2] if len(result)==3 else None
        if config is not None:
            if (config["tenant_id"],config["company_id"])!=self._scope or type(config["revision"]) is not int or normalize(config["data"])!=config["data"]:raise ValueError("Ungültige Eigenschaftskonfiguration.")
        if type(rows) is not list or type(truncated) is not bool:
            raise ValueError("Ungueltige Kundenliste.")
        received=[];records={};numbers=set();identities=set()
        for entry in rows:
            if type(entry) is not dict or type(entry.get("data")) is not dict or type(entry.get("revision")) is not int or entry["revision"]<1 or entry.get("deleted") is not False:
                raise ValueError("Ungueltiger Kundendatensatz.")
            ident=str(UUID(entry["id"]))
            raw=entry["data"]
            if set(raw)-TEXT_FIELDS-{"archiviert","kann_als_lieferant"}-set(TARGETS.values()):
                raise ValueError("Nicht freigegebene Kundenfelder.")
            for field in set(TARGETS.values())&set(raw):value_map(raw[field])
            if any(type(v) is not str for k,v in raw.items() if k in TEXT_FIELDS) or any(k in raw and type(raw[k]) is not bool for k in ("archiviert","kann_als_lieferant")):
                raise ValueError("Ungueltige Kundendaten.")
            nr=raw.get("kundennr","")
            if not nr or not raw.get("name") or nr in numbers or ident in identities:
                raise ValueError("Kundenidentitaet nicht eindeutig.")
            numbers.add(nr);identities.add(ident)
            records[nr]={"id":ident,"revision":entry["revision"],"data":deepcopy(raw)}
            received.append({**raw,"id":ident,"unternehmen_profil":self._company,"unternehmensuebergreifend":False})
        self._rows=received
        self._records=records
        self.truncated=truncated
        self._property_config=deepcopy(config["data"]) if config is not None else empty()
        self.property_revision=config["revision"] if config is not None else None
        return True

    def customers(self):
        return deepcopy(self._rows)

    def profiles(self):
        return [{"profil_name":self._company}] if self._scope else []

    def company(self):
        return self._company

    def contacts(self):
        # Not a substitute for a server contacts endpoint; UI hides this tab.
        return []

    def properties(self, target):
        return deepcopy(self._property_config.get(target,{"tabs":["Eigenschaften"],"felder":[]}))

    def revision(self,number):
        entry=self._records.get(number)
        return entry["revision"] if entry else None

    def history_selection(self,number,revision):
        """Opaque identity, never match history by a customer name or number alone."""
        entry=self._records.get(number)
        if self._scope is None or entry is None or entry['revision']!=revision:return None
        return self._generation,self._scope,entry['id'],entry['revision']

    def prepare_archive(self,number,revision,archived):
        """Change only the archive flag on an exact authoritative snapshot."""
        if self.read_only or self._scope is None:raise PermissionError("Keine Schreibberechtigung.")
        record=self._records.get(number)
        if not record or record["revision"]!=revision:raise ValueError("Datensatz wurde geändert. Bitte neu laden.")
        if type(archived) is not bool or bool(record["data"].get("archiviert"))==archived:
            raise ValueError("Kundenstatus unverändert oder ungültig.")
        data=deepcopy(record["data"])
        # The server retains inactive and active custom values verbatim when
        # no property keys or configuration revision are submitted.
        for field in TARGETS.values():data.pop(field,None)
        data["archiviert"]=archived
        return {"resource":"customers","ident":record["id"],"data":data,"revision":revision,
                "key":str(uuid4()),"in_flight":False,"customer_archive":True}

    def prepare_save(self,values,original_number,revision,*,auto_number):
        if self.read_only or self._scope is None:raise PermissionError("Keine Schreibberechtigung.")
        if original_number:
            record=self._records.get(original_number)
            if not record or record["revision"]!=revision:raise ValueError("Datensatz wurde geändert. Bitte neu laden.")
            if values.get("kundennr")!=original_number:raise ValueError("Kundennummer nicht änderbar.")
            data=deepcopy(record["data"]);ident=record["id"]
        else:
            if not auto_number:raise ValueError("Serverseitige Kundennummernvergabe noch nicht verfügbar.")
            data={"kundennr":""};ident=str(uuid4());revision=None
        # All other local form fields are unsupported and never offered for
        # editing. Existing journal notes/archive state are retained verbatim.
        for field in TEXT_FIELDS-{"notiz","kundennr"}:
            if field in values:
                value=values[field]
                if type(value) is not str:raise ValueError("Ungültiger Kundeneintrag.")
                data[field]=value
        if self.supplier_references and "kann_als_lieferant" in values:
            if type(values["kann_als_lieferant"]) is not bool:raise ValueError("Invalid supplier flag")
            data["kann_als_lieferant"]=values["kann_als_lieferant"]
        # Old/inactive values are preserved on the server, not resubmitted as
        # active editable fields. Explicit changes carry the exact config rev.
        for field in TARGETS.values():data.pop(field,None)
        changed=set(TARGETS.values())&set(values)
        if changed:
            if self.property_revision is None or values.get("properties_revision")!=self.property_revision:
                raise ValueError("Zusatzfeldkonfiguration wurde geändert. Bitte neu laden.")
            data["properties_revision"]=self.property_revision
            for field in changed:data[field]=value_map(values[field])
        if not str(data.get("name") or "").strip():raise ValueError("Bitte Empfänger-Namen eingeben.")
        return {"resource":"customers","ident":ident,"data":data,"revision":revision,"key":str(uuid4()),"in_flight":False}
