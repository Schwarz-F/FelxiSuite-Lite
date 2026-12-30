"""Firmengebundener Snapshot und revisionsgebundener Schreibport für Serverentwürfe.

Keine vollstaendigen Auftraege, keine Buchungen, kein lokaler Datenzugriff.
Der Pilot liefert keine ausgestellte Nummer, kein Belegdatum und keinen
verbindlichen Workflowstatus; diese Felder bleiben in der Anzeige leer.
"""
from copy import deepcopy
from decimal import Decimal
from datetime import datetime
import re
from uuid import UUID, uuid4


class ServerOrderDraftDataSource:
    read_only = True

    def __init__(self):
        self._generation = 0
        self.clear()

    def clear(self):
        self._generation += 1
        self._scope = None
        self.read_only = True
        self.allow_confirmed = False
        self.allow_followups = False
        self.allow_invoice = False
        self.allow_standalone_invoice = False
        self.allow_contracts = False
        self.allow_travel = False
        self.allow_clarifications = False
        self._clarification_summaries = None
        self.allow_travel_contracts = False
        self.allow_travel_contract_invoices = False
        self.allow_creditor = False
        self.allow_archives = False
        self.allow_rehearsal = False
        self.rehearsal_scope = False
        self.loaded = False
        self._company = ""
        self._rows = []
        self.truncated = False

    def begin(self, session):
        self.clear()
        if not session or not session.allowed("order-drafts", "read"):
            raise PermissionError("Auftragsentwuerfe nicht freigegeben.")
        scope = (str(UUID(session.tenant_id)), str(UUID(session.company_id)))
        members = [m for m in session.memberships
                   if (m.get("tenant_id"), m.get("company_id")) == scope]
        if len(members) != 1 or not str(members[0].get("company_name") or "").strip():
            raise ValueError("Unternehmenskontext nicht eindeutig.")
        self._scope = scope
        self._company = str(members[0]["company_name"])
        return self._generation, scope

    def enable_writes(self, session):
        if self._scope != _scope(session) or not session.allowed("order-drafts", "write"):
            raise PermissionError("Auftragsentwürfe nicht zum Schreiben freigegeben.")
        self.read_only = False

    def enable_confirmed_read(self,session):
        if self._scope!=_scope(session) or not session.allowed("confirmed-orders","read"):
            raise PermissionError("Interne Auftragsansicht nicht freigegeben.")
        self.allow_confirmed=True

    def enable_followup_read(self,session):
        if self._scope!=_scope(session) or not self.allow_confirmed:raise PermissionError("Folgebelege nicht freigegeben.")
        self.allow_followups=True

    def enable_invoice_read(self,session):
        if self._scope!=_scope(session) or not self.allow_followups or not session.allowed("confirmed-orders","read"):
            raise PermissionError("Rechnungsentwürfe nicht freigegeben.")
        self.allow_invoice=True

    def enable_standalone_invoice_read(self,session):
        if self._scope!=_scope(session) or not self.allow_invoice or not session.allowed("confirmed-orders","read"):
            raise PermissionError("Eigenständige Rechnungsentwürfe nicht freigegeben.")
        self.allow_standalone_invoice=True

    def enable_creditor_read(self,session):
        if self._scope!=_scope(session) or not session.allowed("order-drafts","read"):raise PermissionError("Eingangsrechnungen nicht freigegeben.")
        self.allow_creditor=True

    def creditor_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="creditor_invoice_draft"),None)

    def enable_travel_read(self,session):
        if self._scope!=_scope(session) or not session.allowed("order-drafts","read"):raise PermissionError("Reiseplanung nicht freigegeben.")
        self.allow_travel=True

    def enable_clarification_read(self,session):
        if self._scope!=_scope(session) or not self.allow_travel or not ('*' in session.permissions or 'travel_clarification_shared.read' in session.permissions):
            raise PermissionError("Firmenklärungen nicht freigegeben.")
        self.allow_clarifications=True

    def clear_clarification_summaries(self):
        changed=self._clarification_summaries is not None
        self._clarification_summaries=None
        return changed

    def clarification_summary(self,ident,revision):
        row=(self._clarification_summaries or {}).get(ident)
        return deepcopy(row) if row is not None and row['revision']==revision else None

    def enable_travel_contract_read(self,session):
        if self._scope!=_scope(session) or not self.allow_travel or not self.allow_contracts:raise PermissionError("Reisevertragsentwürfe nicht freigegeben.")
        self.allow_travel_contracts=True

    def enable_travel_contract_invoice_read(self,session):
        if self._scope!=_scope(session) or not self.allow_travel_contracts or not session.allowed("confirmed-orders","read"):raise PermissionError("Verknüpfte Rechnungsentwürfe nicht freigegeben.")
        self.allow_travel_contract_invoices=True

    def travel_contract_invoice_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="travel_contract_invoice_draft"),None)

    def travel_contract_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="travel_contract_draft"),None)

    def travel_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="travel_draft"),None)

    def enable_contract_read(self,session):
        if self._scope!=_scope(session) or not session.allowed("order-drafts","read"):raise PermissionError("Vertragsentwürfe nicht freigegeben.")
        self.allow_contracts=True

    def contract_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="contract_draft"),None)

    def invoice_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="invoice_draft"),None)

    def prepare_invoice_save(self,context,values,session):
        if self.read_only or not self.loaded or self._scope!=_scope(session) or not self.allow_standalone_invoice:
            raise PermissionError("Rechnungsentwurf nicht zum Schreiben freigegeben.")
        if context.session is not session or context.scope!=self._scope:raise PermissionError("Unternehmen oder Sitzung gewechselt.")
        if context.revision is not None:
            row=self.invoice_row(context.ident)
            if row is None or row["revision"]!=context.revision:raise ValueError("Rechnungsentwurfsstand geändert.")
        return context.prepare_save(values)

    def enable_archive_read(self,session):
        if self._scope!=_scope(session) or not self.allow_followups or not session.allowed("confirmed-orders","read"):
            raise PermissionError("Bestätigungsarchiv nicht freigegeben.")
        self.allow_archives=True

    def enable_rehearsal_read(self,session):
        if self._scope!=_scope(session) or not self.allow_standalone_invoice:raise PermissionError("Ausstellungstest nicht freigegeben.")
        self.allow_rehearsal=True

    def followup_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="followup_draft"),None)

    def row(self, ident):
        return next((deepcopy(row) for row in self._rows if row["id"] == ident and row["status"]=="draft"), None)

    def confirmed_row(self,ident):
        return next((deepcopy(row) for row in self._rows if row["id"]==ident and row["status"]=="confirmed_internal"),None)

    def prepare_confirmation(self,ident,revision,company_revision,session):
        if (self.read_only or not self.allow_confirmed or not self.loaded or self._scope!=_scope(session)
                or not session.allowed("confirmed-orders","write") or not session.allowed("order-drafts","write")):
            raise PermissionError("Interne Auftragsbestätigung nicht freigegeben.")
        _revision(revision)
        row=self.row(ident)
        if row is None or row["revision"]!=revision:
            raise ValueError("Entwurfsstand geändert. Bitte aktualisieren.")
        _revision(company_revision)
        return {"resource":"order-confirmation","ident":ident,"revision":revision,"company_revision":company_revision,
                "key":str(uuid4()),"in_flight":False}


    def prepare_save(self, context, values, session):
        if self.read_only or not self.loaded or self._scope != _scope(session):
            raise PermissionError("Entwurfsstand nicht zum Schreiben freigegeben.")
        if context.session is not session or context.scope != self._scope:
            raise PermissionError("Unternehmen oder Sitzung gewechselt.")
        if context.revision is not None:
            row = self.row(context.ident)
            if row is None or row["revision"] != context.revision:
                raise ValueError("Entwurfsstand geändert. Bitte aktualisieren.")
        return context.prepare_save(values)

    def selection_context(self):
        """Opaque scope generation; selection survives refresh only in the same loaded context."""
        return (self._generation,self._scope) if self.loaded and self._scope is not None else None

    def company(self):
        return self._company

    def rows(self):
        return deepcopy(self._rows)

    def receive(self, ticket, result, *,clarification_summaries=None):
        if self._scope is None or ticket != (self._generation, self._scope):
            return False
        if len(result)==3 and self.allow_rehearsal:rows,truncated,rehearsals=result
        else:rows,truncated=result;rehearsals=None
        if rehearsals is not None and (type(rehearsals) is not list or len(rehearsals)>2500):raise ValueError("Ungültiger Ausstellungstestindex.")
        if type(rows) is not list or type(truncated) is not bool or len(rows) > 2000:
            raise ValueError("Ungueltige Entwurfsliste.")
        projected = []
        seen = set()
        for row in rows:
            if type(row) is not dict or set(row) != {"id", "revision", "data"}:
                raise ValueError("Ungueltiger Entwurfsdatensatz.")
            ident = str(UUID(row["id"]))
            rev = row["revision"]
            if ident in seen or type(rev) is not int or rev < 1:
                raise ValueError("Ungueltige Entwurfsidentitaet.")
            seen.add(ident)
            data = row["data"]
            if type(data) is not dict or data.get("status") not in ("draft","confirmed_internal","followup_draft","invoice_draft","contract_draft","travel_draft","creditor_invoice_draft","travel_contract_draft","travel_contract_invoice_draft"):
                raise ValueError("Kein freigegebener Server-Auftragsstand.")
            status=data["status"]
            if status=="creditor_invoice_draft":
                if not self.allow_creditor:raise ValueError("Eingangsrechnungen nicht freigegeben.")
                from core.creditor_invoice_fields import checked_snapshot
                checked_snapshot(data)
                supplier=data["supplier_snapshot"];details=data["details"]
                projected.append({"id":ident,"revision":rev,"name":supplier["name"],"kundennr":supplier.get("lieferantennr",""),"gross":data["totals"]["gross"] if data["totals"] else "","company":self._company,"status":status,"kind":"Rechnung","typ":"Kreditoren","beleg_richtung":"eingang","original_number":details["originalbelegnummer"],"document_date":details["originalbelegdatum"],"source_kind":data["supplier_source"]["source_kind"],"source_id":data["supplier_source"]["source_id"]})
                continue
            if status=="travel_contract_invoice_draft":
                if not self.allow_travel_contract_invoices:raise ValueError("Verknüpfte Rechnungsentwürfe nicht freigegeben.")
                from core.travel_contract_invoice_fields import checked_snapshot
                checked_snapshot(data);customer=data["customer_snapshot"];parent=data["source_contract"]
                projected.append({"id":ident,"revision":rev,"name":customer["name"],"kundennr":customer["kundennr"],"gross":data["totals"]["gross"],"company":self._company,"status":status,"kind":"Rechnung","typ":"Rechnung","parent_id":parent["id"],"parent_revision":parent["revision"],"parent_number":"","company_profile_revision":data["company_profile_revision"],"document_date":data["details"].get("document_date")})
                continue
            if status=="travel_contract_draft":
                if not self.allow_travel_contracts:raise ValueError("Reisevertragsentwürfe nicht freigegeben.")
                from core.travel_contract_draft_fields import checked_snapshot
                checked_snapshot(data)
                customer=data["plan_snapshot"]["customer_snapshot"];parent=data["source_travel"]
                projected.append({"id":ident,"revision":rev,"name":customer["name"],"kundennr":customer["kundennr"],"gross":"","company":self._company,"status":status,"kind":"Vertrag","typ":"Reisevertrag","parent_id":parent["id"],"parent_revision":parent["revision"],"parent_number":"","estimated_total":data["selected_scenario"]["estimated_total"],"destination":data["plan_snapshot"]["werte"]["reise.ziel"]})
                continue
            if status=="travel_draft":
                if not self.allow_travel:raise ValueError("Reiseplanung nicht freigegeben.")
                from core.travel_draft_fields import checked_snapshot
                checked_snapshot(data)
                customer=data["customer_snapshot"]
                projected.append({"id":ident,"revision":rev,"name":customer["name"],"kundennr":customer["kundennr"],"gross":"","company":self._company,"status":status,"kind":"Reiseplanung","typ":data["werte"].get("reise.ziel","")})
                continue
            if status=="contract_draft":
                if not self.allow_contracts:raise ValueError("Vertragsentwurf nicht freigegeben.")
                from core.contract_draft_fields import checked_snapshot
                checked_snapshot(data)
                customer=data["customer_snapshot"];parent=data.get("source_order")
                projected.append({"id":ident,"revision":rev,"name":customer["name"],"kundennr":customer["kundennr"],"gross":"","company":self._company,"status":status,"kind":"Vertrag","typ":data["typ"],"parent_id":parent["id"] if parent else None,"parent_number":parent["number"] if parent else ""})
                continue
            confirmed={}
            if status=="confirmed_internal":
                if not self.allow_confirmed or type(data.get("number")) is not str or not re.fullmatch(r"BEST-[0-9]{4}-[0-9]{6}",data["number"]) or data["number"].endswith("-000000"):
                    raise ValueError("Nicht freigegebene interne Auftragsnummer.")
                if (data.get("external_issuance") is not False or data.get("stock_effect") is not False
                        or type(data.get("company_profile_revision")) is not int or data["company_profile_revision"]<1):
                    raise ValueError("Unzulässiger interner Bestätigungsstand.")
                date=datetime.fromisoformat(data["confirmed_at"])
                if date.tzinfo is None:raise ValueError("Unbestätigter Zeitkontext.")
                confirmed={"number":data["number"],"confirmed_at":date.isoformat(),"company_profile_revision":data["company_profile_revision"]}
            if status=="invoice_draft":
                if not self.allow_standalone_invoice or data.get("kind")!="Rechnung" or data.get("external_issuance") is not False or data.get("stock_effect") is not False or any(k in data for k in ("number","parent_id","parent_number","parent_revision","archive_number")):
                    raise ValueError("Eigenständiger Rechnungsentwurf nicht freigegeben.")
                cr=data.get("company_profile_revision")
                if type(cr) is not int or cr<1:raise ValueError("Firmenprofilrevision fehlt.")
                dd=data.get("document_date")
                from server.followup_details import normalize_details
                if dd is not None and normalize_details("Rechnung",{"document_date":dd}).get("document_date")!=dd:raise ValueError("Ungültiges Dokumentdatum.")
                confirmed={"kind":"Rechnung","company_profile_revision":cr,"document_date":dd}
            if status=="followup_draft":
                if not self.allow_followups:raise ValueError("Folgebeleg nicht freigegeben.")
                _followup_identity(data)
                if data["kind"]=="Rechnung" and not self.allow_invoice:raise ValueError("Rechnungsentwurf nicht freigegeben.")
                confirmed={k:data[k] for k in ("kind","parent_id","parent_revision","parent_number","company_profile_revision")}
                from server.followup_details import normalize_details
                document_date=data.get("document_date")
                if document_date is not None:
                    if normalize_details(data["kind"],{"document_date":document_date}).get("document_date")!=document_date:
                        raise ValueError("Ungültiges Dokumentdatum.")
                confirmed["document_date"]=document_date
                if "archive_number" in data:
                    number=data["archive_number"]
                    if not self.allow_archives or data["kind"]!="Bestellbestätigung" or not isinstance(number,str) or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,19}-[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?-[0-9]{2,12}",number):
                        raise ValueError("Unzulässige Archivnummer.")
                    confirmed["archive_number"]=number
                    confirmed["number"]=number
            customer = data.get("customer_snapshot")
            totals = data.get("totals")
            nonfinancial=status=="followup_draft" and data["kind"] not in ("Bestellbestätigung","Rechnung")
            if nonfinancial:
                if totals is not None:raise ValueError("Nichtfinanzieller Folgebeleg enthält Summen.")
                totals={"currency":"EUR","gross":"0.00"}
            if type(customer) is not dict or type(totals) is not dict or totals.get("currency") != "EUR":
                raise ValueError("Ungueltiger Entwurfssnapshot.")
            name = customer.get("name")
            number = customer.get("kundennr")
            gross = totals.get("gross")
            if (type(name) is not str or not name.strip() or len(name) > 500
                    or type(number) is not str or not number.strip() or len(number) > 160
                    or type(gross) is not str or not re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}", gross)
                    or Decimal(gross) > Decimal("1000000000")):
                raise ValueError("Ungueltige Entwurfsanzeige.")
            projected.append({"id": ident, "revision": rev, "name": name,
                              "kundennr": number, "gross": "" if nonfinancial else gross, "company": self._company,"status":status,**confirmed})
        if rehearsals is not None:
            from services.server_invoice_issuance_rehearsal import validate_index
            index={}
            for item in rehearsals:
                validate_index(item)
                if item["id"] in index:raise ValueError("Doppelter Ausstellungstestarchivstand.")
                index[item["id"]]=item
            for row in projected:
                if row["id"] in index:
                    item=index[row["id"]]
                    source="standalone" if row["status"]=="invoice_draft" else "followup" if row["status"]=="followup_draft" and row.get("kind")=="Rechnung" else None
                    if (source,row["revision"])!=(item["source_kind"],item["draft_revision"]):raise ValueError("Ausstellungstestarchiv und Entwurf abweichend.")
                    row["rehearsal_number"]=item["number"]
                    row["rehearsal_cursor"]=item["cursor"]
        self.rehearsal_scope=rehearsals is not None
        summaries=None
        if self.allow_clarifications and clarification_summaries is not None:
            expected={r['id']:r['revision'] for r in projected if r['status']=='travel_draft'}
            if type(clarification_summaries) is dict and set(clarification_summaries)==set(expected) and all(
                    type(r) is dict and set(r)=={'id','revision','matching_open','stale_open'} and
                    r['id']==i and type(r['revision']) is int and r['revision']==expected[i] and
                    all(type(r[k]) is int and 0<=r[k]<2**63 for k in ('matching_open','stale_open'))
                    for i,r in clarification_summaries.items()):
                summaries=deepcopy(clarification_summaries)
        self._clarification_summaries=summaries
        self._rows = projected
        self.truncated = truncated
        self.loaded = True
        return True


def _scope(session):
    if not session or session.expired or not session.company_id or not session.tenant_id:
        raise PermissionError("Keine aktive Serversitzung.")
    return str(UUID(session.tenant_id)), str(UUID(session.company_id))


def _revision(value):
    if type(value) is not int or not 1 <= value <= 9223372036854775807:
        raise ValueError("Ungültige Stammdatenrevision.")
    return value


def _pick_records(records, *, product=False):
    if type(records) is not list or len(records)>2000:
        raise ValueError("Ungültige Stammdatenauswahl.")
    result = {}
    identities = set()
    field = "artikelnr" if product else "kundennr"
    for record in records:
        if type(record) is not dict or set(record) != {"id", "revision", "data", "deleted"} or record["deleted"] is not False:
            raise ValueError("Ungültiger Stammdatensatz.")
        ident = str(UUID(record["id"]))
        rev = _revision(record["revision"])
        if ident in identities or type(record["data"]) is not dict:
            raise ValueError("Uneindeutige Stammdaten.")
        identities.add(ident)
        data = record["data"]
        if not product and data.get("archiviert"):
            continue
        label = data.get(field), data.get("name")
        if not all(type(v) is str and v.strip() and len(v)<=500 for v in label):
            continue
        if product:
            if data.get("aktiv") is False or data.get("steuer_umschaltbar") is True:
                continue
            price, tax = data.get("vk_preis"), data.get("mwst")
            if type(price) not in (int,float) or type(tax) not in (int,float):
                continue
            price, tax = Decimal(str(price)), Decimal(str(tax))
            if not price.is_finite() or not tax.is_finite() or not (0<=price<=1000000 and 0<=tax<=100):
                continue
            if price!=price.quantize(Decimal("0.0001")) or tax!=tax.quantize(Decimal("0.0001")):
                continue
            label += (str(price),str(tax))
        result[(ident,rev)] = label
    return result


class ServerDraftEditorContext:
    """Nur serverautoritativer Entwurfsauftrag mit frischem Katalog; kein Beleg."""
    def __init__(self, session, ident, revision, data, customers, products, *,allow_line_kind=False,allow_contract_switch=False,allow_travel_switch=False):
        self.allow_contract_switch=bool(allow_contract_switch)
        self.allow_travel_switch=bool(allow_travel_switch)
        self.allow_line_kind=bool(allow_line_kind)
        self.session = session
        self.scope = _scope(session)
        if not all(session.allowed(kind, action) for kind,action in (
                ("order-drafts","read"),("order-drafts","write"),("customers","read"),("products","read"))):
            raise PermissionError("Entwurf oder Stammdaten nicht freigegeben.")
        members=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==self.scope]
        if len(members)!=1:
            raise PermissionError("Unternehmenskontext nicht eindeutig.")
        self.ident = str(UUID(ident))
        self.revision = None if revision is None else _revision(revision)
        if type(data) is not dict or (revision is None and data) or (revision is not None and data.get("status")!="draft"):
            raise ValueError("Kein gültiger Entwurfsstand.")
        if revision is not None:
            if (type(data.get("lines")) is not list or not 1<=len(data["lines"])<=100
                    or type(data.get("customer_snapshot")) is not dict
                    or type(data.get("totals")) is not dict or type(data["totals"].get("gross")) is not str):
                raise ValueError("Ungültiger gespeicherter Entwurfsstand.")
            UUID(data.get("customer_id"));_revision(data.get("customer_revision"))
            for line in data["lines"]:
                if type(line) is not dict or type(line.get("product_snapshot")) is not dict:
                    raise ValueError("Ungültige gespeicherte Entwurfsposition.")
                UUID(line.get("product_id"));_revision(line.get("product_revision"))
                qty=line.get("quantity")
                if type(qty) is not str or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,3})?",qty) or not 0<Decimal(qty)<=1000000:
                    raise ValueError("Ungültige gespeicherte Menge.")
        self.data = deepcopy(data)
        self.customers = _pick_records(customers)
        self.products = _pick_records(products, product=True)
        if (not self.customers and not session.allowed("customers","write")) or not self.products and not (self.allow_contract_switch or self.allow_travel_switch):
            raise ValueError("Keine eindeutigen aktiven Kunden und Artikel mit verbindlicher Preis-/Steuerangabe vorhanden.")

    def accept_created_customer(self,record,ident):
        """Only an already confirmed, scoped create result enters the picker."""
        if self.scope!=_scope(self.session) or not self.session.allowed("customers","write"):
            raise PermissionError("Kundenneuanlage nicht mehr freigegeben.")
        if record.get("id")!=ident or record.get("revision")!=1:
            raise ValueError("Neue Kundenidentität nicht eindeutig.")
        lookup=_pick_records([record])
        key=(ident,1)
        if key not in lookup or any(existing[0]==ident for existing in self.customers):
            raise ValueError("Neue Kundenidentität nicht eindeutig.")
        self.customers.update(lookup)
        return key,lookup[key]

    def accept_edited_customer(self,record,old_key):
        if self.scope!=_scope(self.session) or not self.session.allowed("customers","write"):
            raise PermissionError("Kundenpflege nicht mehr freigegeben.")
        if old_key not in self.customers or record.get("id")!=old_key[0] or record.get("revision")!=old_key[1]+1:
            raise ValueError("Kundenidentitaet nicht eindeutig.")
        lookup=_pick_records([record]);key=(old_key[0],old_key[1]+1)
        if key not in lookup or lookup[key][0]!=self.customers[old_key][0]:
            raise ValueError("Kundennummer nicht eindeutig.")
        del self.customers[old_key];self.customers.update(lookup)
        return key,lookup[key]

    def valid_host(self, app):
        return (getattr(app,"session",None) is self.session and getattr(app,"_resource",None)=="order-drafts"
                and not self.session.expired and hasattr(app,"_shared_ui"))

    def prepare_save(self, raw, *, make_operation=True):
        if self.scope != _scope(self.session) or not self.session.allowed("order-drafts","write"):
            raise PermissionError("Entwurf nicht mehr freigegeben.")
        if type(raw) is not dict or set(raw)!={"customer_id","customer_revision","lines","note"}:
            raise ValueError("Nur Kunden-/Artikelrevisionen, Menge und Notiz zulässig.")
        if (raw["customer_id"],_revision(raw["customer_revision"])) not in self.customers:
            raise ValueError("Bitte aktuell freigegebenen Kunden auswählen.")
        if type(raw["lines"]) is not list or not 1<=len(raw["lines"])<=100:
            raise ValueError("Eine bis 100 Positionen erforderlich.")
        for i,line in enumerate(raw["lines"],1):
            required={"product_id","product_revision","quantity"}
            if type(line) is not dict or not required<=set(line) or set(line)-required-({"art"} if self.allow_line_kind else set()):
                raise ValueError("Unzulässige Positionsdaten.")
            if "art" in line and line["art"] not in ("Ware","Dienstleistung"):raise ValueError("Ungültige Positionsart.")
            if (line["product_id"],_revision(line["product_revision"])) not in self.products:
                raise ValueError(f"Position {i}: aktuellen Artikel auswählen.")
            qty=line["quantity"]
            if type(qty) is not str or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,3})?",qty) or not 0<Decimal(qty)<=1000000:
                raise ValueError(f"Position {i}: positive Menge mit maximal drei Nachkommastellen erforderlich.")
        note=raw["note"]
        if type(note) is not str or len(note)>8000 or "\x00" in note:
            raise ValueError("Notiz ist zu lang oder ungültig.")
        return {"resource":"order-drafts","ident":self.ident,"revision":self.revision,
                "data":deepcopy(raw),"key":str(uuid4()) if make_operation else None,"in_flight":False}


class ServerConfirmedOrderContext:
    """Immutable, selected, internal record for the same native order dialog."""
    def __init__(self,session,selected,record):
        self.session=session;self.scope=_scope(session)
        if not session.allowed("confirmed-orders","read") or not session.allowed("order-drafts","read"):
            raise PermissionError("Interner Auftrag nicht freigegeben.")
        if (type(record) is not dict or record.get("id")!=selected["id"] or type(record.get("draft_revision")) is not int
                or record["draft_revision"]!=selected["revision"]-1 or record.get("number")!=selected["number"]
                or record.get("confirmed_at")!=selected["confirmed_at"]):
            raise ValueError("Interner Auftragsstand abweichend.")
        data=record.get("data")
        if (type(data) is not dict or data.get("status")!="confirmed_internal" or data.get("central_confirmation") is not True
                or data.get("external_issuance") is not False or data.get("stock_effect") is not False
                or data.get("company_profile_revision")!=selected["company_profile_revision"] or data.get("number")!=selected["number"]):
            raise ValueError("Ungültiger interner Auftragsstand.")
        company=data.get("company_profile_snapshot");customer=data.get("customer_snapshot");totals=data.get("totals");lines=data.get("lines")
        if (type(company) is not dict or not company.get("name") or not company.get("adresse_zeilen")
                or type(customer) is not dict or customer.get("name")!=selected["name"] or customer.get("kundennr")!=selected["kundennr"]
                or type(totals) is not dict or totals.get("gross")!=selected["gross"] or totals.get("currency")!="EUR"
                or type(lines) is not list or not 1<=len(lines)<=100):raise ValueError("Interner Snapshot unvollständig.")
        for line in lines:
            if type(line) is not dict or type(line.get("product_snapshot")) is not dict or type(line.get("quantity")) is not str:
                raise ValueError("Interne Position nicht bestätigt.")
            product=line["product_snapshot"]
            if (not all(type(product.get(k)) is str and product[k] for k in ("artikelnr","name","tax_rate"))
                    or type(line.get("gross")) is not str or not re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}",line["gross"])
                    or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,3})?",line["quantity"]) or not 0<Decimal(line["quantity"])<=1000000):
                raise ValueError("Ungültiger interner Positionssnapshot.")
        self.data=deepcopy(data)
        self.number=record["number"]

    def valid_host(self,app):
        return (getattr(app,"session",None) is self.session and getattr(app,"_resource",None)=="order-drafts"
                and not self.session.expired and hasattr(app,"_shared_ui"))


FOLLOWUP_KINDS=("Bestellbestätigung","Lieferschein","Leistungsnachweis","Rechnung")

def _followup_identity(data):
    if (type(data) is not dict or data.get("status")!="followup_draft" or data.get("kind") not in FOLLOWUP_KINDS
        or data.get("external_issuance") is not False or data.get("stock_effect") is not False
        or str(UUID(data["parent_id"]))!=data["parent_id"] or type(data.get("parent_revision")) is not int
        or data["parent_revision"]<2 or type(data.get("company_profile_revision")) is not int or data["company_profile_revision"]<1 or type(data.get("parent_number")) is not str
        or not re.fullmatch(r"BEST-[0-9]{4}-[0-9]{6,}",data["parent_number"])):
        raise ValueError("Ungültiger Folgebelegstand.")

def validate_followup_record(record,*,parent=None,kind=None,selected=None):
    if (type(record) is not dict or type(record.get("revision")) is not int or record["revision"]<1
        or str(UUID(record["id"]))!=record["id"]):raise ValueError("Ungültige Folgebeleg-ID.")
    data=record["data"];_followup_identity(data)
    if kind is not None and data["kind"]!=kind:raise ValueError("Abweichender Dokumenttyp.")
    if parent is not None and (data["parent_id"],data["parent_revision"],data["parent_number"])!=(parent["id"],parent["revision"],parent["number"]):
        raise ValueError("Abweichender Elternauftrag.")
    if selected is not None and (record["id"]!=selected["id"] or record["revision"]!=selected["revision"]
            or any(data[k]!=selected[k] for k in ("kind","parent_id","parent_revision","parent_number","company_profile_revision"))):
        raise ValueError("Abweichender Folgebeleg.")
    lines=data["lines"];indices=data["line_indices"]
    if (type(lines) is not list or type(indices) is not list or not 1<=len(lines)==len(indices)<=100
        or not all(type(i) is int and 1<=i<=100 for i in indices) or sorted(set(indices))!=indices):
        raise ValueError("Ungültige Positionen.")
    for line in lines:
        if (type(line) is not dict or type(line.get("product_snapshot")) is not dict
            or not all(type(line["product_snapshot"].get(k)) is str for k in ("artikelnr","name"))
            or type(line.get("quantity")) is not str or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,3})?",line["quantity"])):
            raise ValueError("Ungültige Folgebelegposition.")
        expected={"Lieferschein":"Ware","Leistungsnachweis":"Dienstleistung"}.get(data["kind"])
        if expected and line.get("art")!=expected:raise ValueError("Abweichende Positionsart.")
    company=data["company_profile_snapshot"];customer=data["customer_snapshot"]
    if type(company) is not dict or not company.get("name") or not company.get("adresse_zeilen") or type(customer) is not dict or not customer.get("name") or not customer.get("kundennr"):
        raise ValueError("Unvollständiger Folgebelegstand.")
    if data["kind"] in ("Bestellbestätigung","Rechnung"):
        totals=data["totals"]
        if type(totals) is not dict or totals.get("currency")!="EUR" or not re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}",totals["gross"]):raise ValueError("Ungültige Summe.")
    elif data.get("totals") is not None:raise ValueError("Nichtfinanzieller Folgebeleg enthält Summen.")
    from server.followup_details import normalize_details
    details=data.get("details",{})
    from core.invoice_draft_deposits import validate_snapshot,FIELD
    validate_snapshot(data)
    if FIELD in data and data["kind"]!="Rechnung":raise ValueError("Anzahlungen nur im Rechnungsentwurf.")
    if normalize_details(data["kind"],details)!=details:raise ValueError("Ungültige Belegdaten.")
    if data["kind"]=="Rechnung":
        from server.followup_details import invoice_amounts
        checked=invoice_amounts(data,details)
        if any(checked[k]!=data.get(k) for k in ("lines","totals","original_gross","discount_gross","discount_percent")):
            raise ValueError("Abweichende Rechnungsberechnung.")
    if selected is not None and "document_date" in selected and details.get("document_date")!=selected["document_date"]:
        raise ValueError("Abweichendes Dokumentdatum.")
    return deepcopy({**data,"details":details})


class ServerFollowupContext:
    def __init__(self,session,selected,record,options=None,*,allow_details=False,edit=False,allow_deposits=False):
        self.session=session;self.scope=_scope(session)
        self.create=options is not None;self.edit=bool(edit);self.allow_details=bool(allow_details);self.allow_deposits=bool(allow_details and allow_deposits)
        self.editable=self.create or self.edit
        if self.edit and (self.create or not self.allow_details):raise PermissionError("Bearbeitung nicht freigegeben.")
        if not session.allowed("confirmed-orders","read") or (self.editable and not session.allowed("confirmed-orders","write")):
            raise PermissionError("Folgebelege nicht freigegeben.")
        if self.create:
            parent=ServerConfirmedOrderContext(session,selected,record)
            self.data=parent.data
            self.number=parent.number
            self.options={}
            lines=self.data["lines"]
            groups={FOLLOWUP_KINDS[0]:list(range(1,len(lines)+1))}
            unknown=sum(line.get("art") not in ("Ware","Dienstleistung") for line in lines)
            if not unknown:
                groups[FOLLOWUP_KINDS[3]]=list(range(1,len(lines)+1))
                for kind,art in ((FOLLOWUP_KINDS[1],"Ware"),(FOLLOWUP_KINDS[2],"Dienstleistung")):
                    positions=[i for i,line in enumerate(lines,1) if line["art"]==art]
                    if positions:groups[kind]=positions
            if (options["parent_id"]!=selected["id"] or options["parent_revision"]!=selected["revision"]
                or options["parent_number"]!=parent.number or options.get("unknown_line_kinds")!=unknown):
                raise ValueError("Abweichender Elternauftrag.")
            for opt in options["options"]:
                kind=opt["kind"]
                if kind in self.options or groups.get(kind)!=opt["line_indices"]:raise ValueError("Abweichender Folgebelegtyp.")
                self.options[kind]=opt["line_indices"]
            if not self.options:raise ValueError("Keine weiteren unterstützten Folgebelegentwürfe verfügbar.")
            self.unknown=unknown;self.details={}
        else:
            self.data=validate_followup_record(record,selected=selected)
            self.number=self.data["parent_number"];self.options={self.data["kind"]:self.data["line_indices"]}
            self.unknown=0;self.details=self.data["details"]
            self.allow_deposits=self.allow_deposits or (not self.edit and bool(self.data.get("deposit_proposals")))

    def valid_host(self,app):
        return (getattr(app,"session",None) is self.session and getattr(app,"_resource",None)=="order-drafts"
                and not self.session.expired and hasattr(app,"_shared_ui"))


def validate_invoice_record(record,*,selected=None,ident=None):
    if type(record) is not dict or set(record)!={"id","revision","data"} or str(UUID(record["id"]))!=record["id"] or type(record["revision"]) is not int or record["revision"]<1:
        raise ValueError("Ungültiger Rechnungsentwurf.")
    if ident is not None and record["id"]!=ident:raise ValueError("Abweichende Rechnungsidentität.")
    data=record["data"]
    if (type(data) is not dict or data.get("kind")!="Rechnung" or data.get("status")!="invoice_draft"
        or data.get("external_issuance") is not False or data.get("stock_effect") is not False or any(k in data for k in ("number","parent_id","parent_number","parent_revision","archive_number"))
        or type(data.get("company_profile_revision")) is not int or data["company_profile_revision"]<1):raise ValueError("Unzulässiger Rechnungsentwurf.")
    if selected is not None and (record["id"]!=selected["id"] or record["revision"]!=selected["revision"] or data["company_profile_revision"]!=selected["company_profile_revision"] or data["details"].get("document_date")!=selected.get("document_date") or data["totals"]["gross"]!=selected["gross"]):raise ValueError("Abweichender Rechnungsstand.")
    UUID(data["customer_id"]);_revision(data["customer_revision"])
    customer=data["customer_snapshot"];company=data["company_profile_snapshot"]
    if not customer.get("name") or not customer.get("kundennr") or not company.get("name"):raise ValueError("Unvollständiger Rechnungsentwurf.")
    lines=data["lines"]
    if type(lines) is not list or not 1<=len(lines)<=100:raise ValueError("Ungültige Rechnungspositionen.")
    version=data.get("calculation_version")
    if version not in (None,2):raise ValueError("Unbekannte Berechnungsrevision.")
    for line in lines:
        if version is None or line.get("position_type")=="catalog":
            UUID(line["product_id"]);_revision(line["product_revision"])
        elif line.get("position_type")!="free" or any(k in line for k in ("product_id","product_revision","catalog_snapshot")):
            raise ValueError("Ungültige freie Position.")
        if line.get("art") not in ("Ware","Dienstleistung") or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,3})?",line["quantity"]) or not 0<Decimal(line["quantity"])<=1000000:raise ValueError("Ungültige Rechnungsposition.")
    from server.followup_details import invoice_amounts,normalize_details,extended_invoice_amounts
    computed=extended_invoice_amounts(data,data["details"]) if version==2 else invoice_amounts(data,data["details"])
    if normalize_details("Rechnung",data["details"])!=data["details"] or computed!=data:raise ValueError("Abweichende Rechnungsberechnung.")
    from core.invoice_draft_deposits import validate_snapshot
    validate_snapshot(data)
    return deepcopy(data)


class ServerInvoiceEditorContext(ServerDraftEditorContext):
    def __init__(self,session,ident,revision,data,customers,products,*,company_revision,allow_free_positions=True,allow_deposits=False):
        if not all(session.allowed(k,a) for k,a in (("confirmed-orders","write"),("company-profile","read"),("order-drafts","write"),("order-drafts","read"),("customers","read"),("products","read"))):raise PermissionError("Rechnungsentwurf nicht freigegeben.")
        self.session=session;self.scope=_scope(session);self.ident=str(UUID(ident));self.revision=None if revision is None else _revision(revision)
        self.company_revision=_revision(company_revision);self.allow_line_kind=True;self.allow_free_positions=bool(allow_free_positions);self.allow_deposits=bool(allow_deposits)
        if revision is not None:validate_invoice_record({"id":ident,"revision":revision,"data":data})
        elif data:raise ValueError("Ungültiger neuer Rechnungsentwurf.")
        self.data=deepcopy(data)
        self.customers=_pick_records(customers);self.products=_pick_records(products,product=True)
        if (not self.customers and not session.allowed("customers","write")) or (not self.products and not self.allow_free_positions):raise ValueError("Kein freigegebener Kunden- oder Artikelstand vorhanden.")
        self._catalog={}
        for record in products:
            key=(record["id"],record["revision"])
            if key not in self.products:continue
            source=record["data"];snap={k:source[k] for k in ("artikelnr","name","einheit","beschreibung") if k in source}
            snap.update(unit_gross=format(Decimal(str(source["vk_preis"])).normalize(),"f"),tax_rate=format(Decimal(str(source["mwst"])).normalize(),"f"))
            self._catalog[key]=snap

    def preview_amounts(self,raw):
        from server.followup_details import calculate_order_amounts,invoice_amounts,extended_invoice_amounts,invoice_position_snapshot
        pending=self.prepare_save(raw,make_operation=False);data=pending["data"]
        if any("position_type" in line for line in data["lines"]):
            lines=[invoice_position_snapshot(line,self._catalog[(line["product_id"],line["product_revision"])] if line["position_type"]=="catalog" else None) for line in data["lines"]]
            return extended_invoice_amounts({"lines":lines},data["details"])
        lines=[]
        for line in data["lines"]:
            label=self.products[(line["product_id"],line["product_revision"])]
            price=Decimal(label[-2]);tax=Decimal(label[-1])
            dto={**line,"product_snapshot":{"unit_gross":format(price,"f"),"tax_rate":format(tax,"f")}}
            lines.append({"dto":dto,"tax":tax,"raw":Decimal(line["quantity"])*price})
        totals=calculate_order_amounts(lines)
        return invoice_amounts({"lines":[line["dto"] for line in lines],"totals":totals},data["details"])

    def prepare_save(self,raw,*,make_operation=True):
        if self.scope!=_scope(self.session) or not self.session.allowed("confirmed-orders","write") or not self.session.allowed("company-profile","read") or not self.session.allowed("order-drafts","write"):raise PermissionError("Rechnungsentwurf nicht mehr freigegeben.")
        from server.followup_details import normalize_details,normalize_invoice_lines,extended_invoice_amounts,invoice_position_snapshot
        from core import invoice_draft_deposits as deposits
        base_fields={"customer_id","customer_revision","lines","note","details"}
        if type(raw) is not dict or set(raw) not in (base_fields,base_fields|{deposits.FIELD}):raise ValueError("Belegdaten fehlen.")
        if deposits.FIELD in raw and not self.allow_deposits:raise PermissionError("Anzahlungs-Vormerkungen nicht freigegeben.")
        proposed=deposits.for_write(raw,self.data,raw["customer_id"])
        include=deposits.FIELD in raw
        raw={k:v for k,v in raw.items() if k!=deposits.FIELD}
        details=normalize_details("Rechnung",raw["details"])
        if (raw["customer_id"],_revision(raw["customer_revision"])) not in self.customers:raise ValueError("Bitte aktuell freigegebenen Kunden auswählen.")
        legacy_fields={"product_id","product_revision","quantity","art"}
        expanded=type(raw["lines"]) is list and any(type(line) is dict and set(line)-legacy_fields for line in raw["lines"])
        if expanded:
            if not self.allow_free_positions:raise PermissionError("Erweiterte Rechnungspositionen nicht freigegeben.")
            lines=normalize_invoice_lines(raw["lines"])
            for line in lines:
                if line["position_type"]=="catalog" and (line["product_id"],line["product_revision"]) not in self.products:raise ValueError("Bitte aktuellen Artikel auswählen.")
            # Validate absolute discounts against the real rounded base before accepting a write.
            built=[invoice_position_snapshot(line,self._catalog[(line["product_id"],line["product_revision"])] if line["position_type"]=="catalog" else None) for line in lines]
            extended_invoice_amounts({"lines":built},details)
            note=raw["note"]
            if type(note) is not str or len(note)>8000 or "\x00" in note:raise ValueError("Ungültige Notiz.")
            pending={"resource":"invoice-draft","ident":self.ident,"revision":self.revision,"data":{**raw,"lines":lines},"key":str(uuid4()) if make_operation else None,"in_flight":False}
        else:
            pending=super().prepare_save({k:v for k,v in raw.items() if k!="details"},make_operation=make_operation)
            if any(line.get("art") not in ("Ware","Dienstleistung") for line in pending["data"]["lines"]):raise ValueError("Bitte Positionsart wählen.")
            pending["resource"]="invoice-draft"
        pending["data"].update(details=details,company_revision=self.company_revision)
        if include:pending["data"][deposits.FIELD]=proposed
        return pending


class ServerInvoiceReadContext:
    def __init__(self,session,selected,record):
        if not session.allowed("confirmed-orders","read") or not session.allowed("company-profile","read"):raise PermissionError("Rechnungsentwurf nicht freigegeben.")
        self.session=session;self.scope=_scope(session);self.data=validate_invoice_record(record,selected=selected);self.ident=record["id"];self.revision=record["revision"];self.allow_deposits=bool(self.data.get("deposit_proposals"))
    def valid_host(self,app):
        return (getattr(app,"session",None) is self.session and getattr(app,"_resource",None)=="order-drafts" and not self.session.expired and hasattr(app,"_shared_ui"))
