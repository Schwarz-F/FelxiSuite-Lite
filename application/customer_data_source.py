"""Data-source seam for the existing KundenTab, not a second UI.

Remote snapshots are only populated by a completed authenticated request off
of the GUI thread. No implicit local read, write, keyring or fallback exists.
Only the current API-supported customer fields are editable; other fields
and domains remain guarded until their explicit server services exist.
"""
from copy import deepcopy
from uuid import UUID,uuid4

TEXT_FIELDS=frozenset("kundennr name name2 kundentyp strasse plz ort land adresszusatz anrede ansprechpartner email telefon ustid notiz".split())

class ServerCustomerDataSource:
    read_only=True
    def __init__(self):
        self._scope=None
        self._company=""
        self._generation=0
        self._rows=[]
        self._records={}
        self.read_only=True
        self.truncated=False

    def clear(self):
        self._generation+=1
        self._scope=None
        self._company=""
        self._rows=[]
        self._records={}
        self.read_only=True
        self.truncated=False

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
        rows,truncated=result
        if type(rows) is not list or type(truncated) is not bool:
            raise ValueError("Ungueltige Kundenliste.")
        received=[];records={};numbers=set();identities=set()
        for entry in rows:
            if type(entry) is not dict or type(entry.get("data")) is not dict or type(entry.get("revision")) is not int or entry["revision"]<1 or entry.get("deleted") is not False:
                raise ValueError("Ungueltiger Kundendatensatz.")
            ident=str(UUID(entry["id"]))
            raw=entry["data"]
            if set(raw)-TEXT_FIELDS-{"archiviert"}:
                raise ValueError("Nicht freigegebene Kundenfelder.")
            if any(type(v) is not str for k,v in raw.items() if k in TEXT_FIELDS) or ("archiviert" in raw and type(raw["archiviert"]) is not bool):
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

    def properties(self, _target):
        # No client-local configuration or custom field mutation in server mode.
        return {"tabs":["Eigenschaften"],"felder":[]}

    def revision(self,number):
        entry=self._records.get(number)
        return entry["revision"] if entry else None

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
        if not str(data.get("name") or "").strip():raise ValueError("Bitte Empfänger-Namen eingeben.")
        return {"resource":"customers","ident":ident,"data":data,"revision":revision,"key":str(uuid4()),"in_flight":False}
