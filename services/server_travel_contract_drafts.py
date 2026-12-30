"""Strict client for a frozen, nonbinding travel contract preparation."""
from uuid import UUID
from core.travel_contract_draft_fields import checked_command,checked_snapshot,readiness as local_readiness,plan_hash
from services.server_client import ServerError
from services.server_travel_drafts import TravelDraftsClient,allowed as travel_allowed
from services.server_contract_drafts import allowed as contract_allowed


def allowed(client,session,write=False):
    return "travel_contract_drafts" in client.features and travel_allowed(client,session) and contract_allowed(client,session,write=write)


class TravelContractDraftsClient:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError("Reisevertragsentwürfe nicht freigegeben.")
        self.client,self.session=client,session

    def _checked(self,row):
        if type(row) is not dict or set(row)!={"tenant_id","company_id","id","revision","data"} or (row["tenant_id"],row["company_id"])!=(self.session.tenant_id,self.session.company_id) or str(UUID(row["id"]))!=row["id"] or UUID(row["id"]).version!=4 or type(row["revision"]) is not int or row["revision"]!=1:raise ValueError("Invalid travel scope or identity")
        checked_snapshot(row["data"]);return row

    def list(self):
        if not allowed(self.client,self.session):raise ServerError("Reisevertragsentwürfe nicht freigegeben.",403)
        try:
            records=[];last=None
            for _ in range(250):
                params={"limit":4};
                if last is not None:params["after"]=last
                result=self.client._request("GET","/travel-contract-drafts",session=self.session,params=params)
                if type(result) is not dict or set(result)!={"tenant_id","company_id","items","next_cursor"} or (result["tenant_id"],result["company_id"])!=(self.session.tenant_id,self.session.company_id) or type(result["items"]) is not list or len(result["items"])>4:raise ValueError
                rows=[self._checked(r) for r in result["items"]]
                for row in rows:
                    if last is not None and UUID(row["id"])<=UUID(last):raise ValueError
                    last=row["id"];records.append(row)
                if result["next_cursor"] is None:return records
                if not rows or result["next_cursor"]!=last:raise ValueError
            raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Reisevertragsentwurfsliste unvollständig oder ungültig.") from None

    def read(self,ident):
        if not allowed(self.client,self.session):raise ServerError("Reisevertragsentwürfe nicht freigegeben.",403)
        ident=str(UUID(ident));result=self.client._request("GET","/travel-contract-drafts/"+ident,session=self.session)
        try:
            row=self._checked(result)
            if row["id"]!=ident:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Serverantwort für Reisevertragsentwurf ungültig.") from None

    def readiness(self,selected):
        if not allowed(self.client,self.session):raise ServerError("Reisevertragsentwurf nicht freigegeben.",403)
        if selected.get("status")!="travel_draft" or selected.get("kind")!="Reiseplanung":raise ValueError("Gespeicherte Reiseplanung auswählen.")
        source=checked_command({"source_travel":{"id":selected["id"],"revision":selected["revision"]}})["source_travel"]
        row=TravelDraftsClient(self.client,self.session).read(source["id"])
        if row["revision"]!=source["revision"]:raise ServerError("Reiseplanung geändert.",412)
        plan=row["data"];state=local_readiness(plan)
        result=self.client._request("GET","/travel-drafts/"+source["id"]+"/contract-readiness",session=self.session,headers={"If-Match":f'"{source["revision"]}"'})
        try:
            if type(result) is not dict or set(result)!={"tenant_id","company_id","source_travel","ready","missing","selection","existing_id"} or (result["tenant_id"],result["company_id"])!=(self.session.tenant_id,self.session.company_id) or result["source_travel"]!=source or type(result["ready"]) is not bool or type(result["missing"]) is not list:raise ValueError
            permitted=set(state["missing"])|{"Aktiver Kunde erforderlich","Kundenstammdaten in der Reiseplanung aktualisieren","Firmenprofil in der Reiseplanung aktualisieren"}
            if any(type(m) is not str or m not in permitted for m in result["missing"]) or len(set(result["missing"]))!=len(result["missing"]) or not set(state["missing"])<=set(result["missing"]) or result["ready"]!= (not result["missing"]):raise ValueError
            if result["ready"] and (not state["ready"] or result["selection"]!=state["selection"]) or not result["ready"] and result["selection"] is not None:raise ValueError
            if result["existing_id"] is not None:
                if type(result["existing_id"]) is not str or str(UUID(result["existing_id"]))!=result["existing_id"] or UUID(result["existing_id"]).version!=4:raise ValueError
                existing=self.read(result["existing_id"])
                if existing["data"]["source_travel"]!=source or existing["data"]["plan_sha256"]!=plan_hash(plan):raise ValueError
            return {**result,"plan_sha256":plan_hash(plan)}
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Reisevertragsprüfung nicht eindeutig verifiziert.") from None

    def create(self,ident,source,operation,expected_plan_sha256=None):
        if not allowed(self.client,self.session,write=True):raise ServerError("Reisevertragsentwurf nicht zum Speichern freigegeben.",403)
        ident,operation=str(UUID(ident)),str(UUID(operation));command=checked_command({"source_travel":source})
        if UUID(ident).version!=4 or UUID(operation).version!=4:raise ValueError("UUIDv4 required")
        result=self.client._request("PUT","/travel-contract-drafts/"+ident,session=self.session,payload={"data":command},headers={"If-Match":'"0"',"Idempotency-Key":operation})
        try:
            row=self._checked(result)
            if row["id"]!=ident or row["data"]["source_travel"]!=command["source_travel"] or (expected_plan_sha256 is not None and row["data"]["plan_sha256"]!=expected_plan_sha256):raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Reisevertragsentwurf nicht eindeutig bestätigt.",uncertain=True) from None
