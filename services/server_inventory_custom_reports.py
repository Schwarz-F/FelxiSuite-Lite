"""Strict company reports client; no local storage and no automatic write retries."""
from decimal import Decimal,localcontext
from core.inventory_custom_reports import definitions,definition,number,site_id,clean_text,uuid4_id,NUMERIC,SUM_FIELDS,MAX_ROWS,JOURNAL_FEATURE,JOURNAL_PROTOCOL,ACTION_LABELS,NEGATIVE_ACTIONS,sort_value,timestamp
from services.server_client import ServerError

def allowed(client,session,write=False):
    return bool(client and session and not session.expired and "inventory_custom_stock_reports" in client.features and client.inventory_allowed(session,"write" if write else "read") and ("resource.write" if write else "resource.read") in session.permissions)

class CustomReportsClient:
    def __init__(self,client,session):self.client,self.session=client,session
    @property
    def journal(self):return JOURNAL_FEATURE in self.client.features
    def _headers(self):return {"X-Sortware-Report-Sources":JOURNAL_PROTOCOL} if self.journal else {}
    def _scope(self,result):
        if type(result) is not dict or (result.get("tenant_id"),result.get("company_id"))!=(self.session.tenant_id,self.session.company_id):raise ValueError("Foreign report scope")
    def _registry(self,result):
        self._scope(result)
        if set(result)!={"tenant_id","company_id","revision","data"} or type(result["revision"]) is not int or not 0<=result["revision"]<2**63:raise ValueError("Invalid report registry")
        definitions(result["data"])
        if not self.journal and any(r["quelle"]!="bestand" for r in result["data"]):raise ValueError("Unexpected report source")
        return result
    def read(self):
        if not allowed(self.client,self.session):raise ServerError("Report not authorized",403)
        return self._registry(self.client._request("GET","/inventory/custom-reports",session=self.session,headers=self._headers()))
    def choices(self):
        if not allowed(self.client,self.session):raise ServerError("Report not authorized",403)
        result=self.client._request("GET","/inventory/custom-reports/choices",session=self.session)
        self._scope(result)
        if set(result)!={"tenant_id","company_id","sites","categories"} or any(type(result[k]) is not list or len(result[k])>500 for k in ("sites","categories")):raise ValueError("Invalid report choices")
        ids=[]
        for r in result["sites"]:
            if type(r) is not dict or set(r)!={"id","name"} or site_id(r["id"])=="all":raise ValueError("Invalid warehouse")
            ids.append(r["id"]);clean_text(r["name"],160,True)
        categories=[clean_text(x,500,True) for x in result["categories"]]
        if len(set(ids))!=len(ids) or len(set(categories))!=len(categories):raise ValueError("Duplicate report choices")
        return result
    def save(self,revision,rows,key):
        if not allowed(self.client,self.session,True):raise ServerError("Report not authorized",403)
        rows=definitions(rows);uuid4_id(key)
        if not self.journal and any(r["quelle"]!="bestand" for r in rows):raise ValueError("Journal reports not authorized")
        result=self.client._request("PUT","/inventory/custom-reports",session=self.session,payload={"data":rows},headers={**self._headers(),"If-Match":f'"{revision}"',"Idempotency-Key":key})
        try:
            self._registry(result)
            if result["revision"]!=revision+1 or result["data"]!=rows:raise ValueError
        except (ValueError,TypeError,KeyError):raise ServerError("Report save not confirmed; resend the same operation") from None
        return result
    def execute(self,revision,d):
        if not allowed(self.client,self.session):raise ServerError("Report not authorized",403)
        d=definition(d)
        if d["quelle"]=="bewegungen" and not self.journal:raise ValueError("Journal report not authorized")
        result=self.client._request("GET",f"/inventory/custom-reports/{d['id']}/execute",session=self.session,params={"revision":revision},headers=self._headers())
        self._scope(result)
        if set(result)!={"tenant_id","company_id","revision","definition","rows","sums"} or result["revision"]!=revision or definition(result["definition"])!=d or type(result["rows"]) is not list or len(result["rows"])>MAX_ROWS:raise ValueError("Invalid report result")
        prior=None
        for row in result["rows"]:
            if type(row) is not dict or set(row)!=set(d["spalten"]):raise ValueError("Invalid report columns")
            for k,v in row.items():
                if k in NUMERIC:
                    if v is not None:number(v,signed=k=="menge")
                elif type(v) is not str or len(v)>8000 or "\x00" in v:raise ValueError("Invalid report text")
            if d["quelle"]=="bewegungen":
                if "zeit" in row:timestamp(row["zeit"])
                if "typ" in row and row["typ"] not in ACTION_LABELS.values():raise ValueError("Invalid movement type")
                if "menge" in row:
                    qty=number(row["menge"],signed=True)
                    if qty==0 or ("typ" in row and (qty<0)!=(row["typ"] in {ACTION_LABELS[k] for k in NEGATIVE_ACTIONS})):raise ValueError("Invalid movement quantity")
            sort=d["sortierung"];v=row[sort]
            order=(v is None,sort_value(sort,v) if v is not None else "")
            if prior is not None and order<prior:raise ValueError("Invalid report ordering")
            prior=order
        keys={k for k in d["spalten"] if d["summen"] and k in SUM_FIELDS}
        if type(result["sums"]) is not dict or set(result["sums"])!=keys:raise ValueError("Invalid report totals")
        with localcontext() as ctx:
            ctx.prec=100
            for key,amount in result["sums"].items():
                vals=[r[key] for r in result["rows"]]
                if not vals or any(x is None for x in vals):
                    if amount is not None:raise ValueError("Incomplete report total")
                elif amount is None or number(amount)!=sum((number(x) for x in vals),Decimal(0)):raise ValueError("Wrong report total")
        return result
