"""Explizite, firmenspezifische Serverquelle der originalen Firmenmaske."""
from copy import deepcopy
from uuid import UUID, uuid4

FIELDS=frozenset(("name","adresse_zeilen","kontakt","email","telefon","ustid","steuernummer","footer","kann_als_lieferant"))

class ServerCompanyDataSource:
    def __init__(self, *, supplier_references=False):
        self.supplier_references=bool(supplier_references)
        self._generation=0
        self.clear()

    def clear(self):
        self._generation+=1
        self._scope=None
        self._label=""
        self._record=None
        self._can_write=False
        self.read_only=True

    def begin(self,session):
        self.clear()
        if not session or not session.allowed("company-profile","read"):
            raise PermissionError("Firmenprofil nicht freigegeben.")
        scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
        matches=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==scope]
        if len(matches)!=1 or not str(matches[0].get("company_name") or "").strip():
            raise ValueError("Unternehmenskontext nicht eindeutig.")
        self._scope=scope
        self._label=matches[0]["company_name"]
        self._can_write=matches[0].get("role") in ("owner","admin") and session.allowed("company-profile","write")
        return self._generation,scope

    @staticmethod
    def _checked(data, *, configured):
        if type(data) is not dict or set(data)-FIELDS:
            raise ValueError("Nicht freigegebene Firmenfelder.")
        if not configured:
            if data:raise ValueError("Ungueltiges unkonfiguriertes Firmenprofil.")
            return {}
        for field,value in data.items():
            if field=="kann_als_lieferant":
                if type(value) is not bool:raise ValueError("Invalid supplier flag")
            elif field=="adresse_zeilen":
                if type(value) is not list or len(value)>20 or any(type(v) is not str or len(v)>500 or "\x00" in v or "\n" in v or "\r" in v for v in value):
                    raise ValueError("Ungueltige Adresszeilen.")
            elif type(value) is not str or len(value)>(8000 if field=="footer" else 500) or "\x00" in value:
                raise ValueError("Ungueltiges Firmenfeld.")
        if not str(data.get("name") or "").strip():raise ValueError("Firmenname fehlt.")
        return deepcopy(data)

    def receive(self,ticket,result):
        if self._scope is None or ticket!=(self._generation,self._scope):return False
        if type(result) is not dict or set(result)!={"tenant_id","company_id","profile_name","revision","data"}:
            raise ValueError("Ungueltiges Server-Firmenprofil.")
        if (result["tenant_id"],result["company_id"])!=self._scope or result["profile_name"]!=self._label:
            raise ValueError("Falscher Firmenkontext.")
        rev=result["revision"]
        if type(rev) is not int or rev<0:raise ValueError("Ungueltige Revision.")
        data=self._checked(result["data"],configured=rev>0)
        self._record={"profile_name":self._label,"revision":rev,"data":data}
        return True

    @property
    def ready(self):return self._record is not None

    def record(self):return deepcopy(self._record)

    def enable_writes(self):
        if not self._scope or not self._can_write:raise PermissionError("Keine Firmenprofil-Schreibberechtigung.")
        self.read_only=False

    def prepare_save(self,values,revision):
        if self.read_only or not self._can_write or not self._record or not self._scope:
            raise PermissionError("Keine Firmenprofil-Schreibberechtigung.")
        if type(revision) is not int or revision!=self._record["revision"]:
            raise ValueError("Firmenprofil geaendert. Bitte neu laden.")
        if type(values) is not dict or set(values)-FIELDS:raise ValueError("Nicht freigegebene Firmenfelder.")
        data=self._checked({**self._record["data"],**values},configured=True)
        return {"resource":"company-profile","ident":self._scope[1],"data":data,"revision":revision,"key":str(uuid4()),"in_flight":False}
