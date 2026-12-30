
"""Kleiner Server-Pilot-HTTP-Client ohne SQLite- oder lokale Auth-Abhängigkeit."""
from __future__ import annotations

from dataclasses import dataclass, field
import base64
from hashlib import sha256
from pathlib import Path
import re, stat, tempfile, unicodedata
import ipaddress
import os
import time
from urllib.parse import urlsplit, urlunsplit, quote
from uuid import UUID, uuid4

import httpx

RESOURCES = ("customers", "products", "suppliers", "order-drafts")
MAX_ATTACHMENT = 4 * 1024 * 1024
_RESERVED_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])\Z", re.I)


class ServerError(RuntimeError):
    def __init__(self, message, status=None, *, uncertain=False):
        super().__init__(message)
        self.status = status
        self.uncertain = uncertain


def attachment_basename(value):
    """Match the server's one safe NFC filename; never take a server path."""
    if not isinstance(value,str):
        raise ServerError("Ungültiger Dateiname.")
    name=unicodedata.normalize("NFC",value)
    if (not name or name!=name.strip() or name.startswith(".") or name.endswith(".") or len(name)>180
        or any(ch in '<>:"/\\|?*' or unicodedata.category(ch).startswith("C") for ch in name)
        or _RESERVED_NAME.fullmatch(name.split(".",1)[0].rstrip()) or len(name.encode("utf-8"))>240):
        raise ServerError("Ungültiger Dateiname. Bitte einen sicheren Dateinamen wählen.")
    return name


@dataclass(frozen=True)
class PreparedAttachment:
    id: str
    key: str
    filename: str
    size: int
    digest: str
    content: bytes = field(repr=False)


def prepare_attachment(path):
    """Read only the explicitly picked file, once; retry uses these exact bytes."""
    path=Path(path)
    name=attachment_basename(path.name)
    try:
        # lstat rejects directory, device and symlink without opening it.
        old=path.lstat()
        if not stat.S_ISREG(old.st_mode) or not 1<=old.st_size<=MAX_ATTACHMENT:
            raise ServerError("Nur reguläre Dateien von 1 Byte bis 4 MiB sind möglich.")
        with path.open("rb") as f:
            before=os.fstat(f.fileno())
            if not stat.S_ISREG(before.st_mode) or (before.st_dev,before.st_ino)!=(old.st_dev,old.st_ino):
                raise ServerError("Datei wurde zwischenzeitlich geändert.")
            content=f.read(MAX_ATTACHMENT+1)
            after=os.fstat(f.fileno())
        if (not 1<=len(content)<=MAX_ATTACHMENT or len(content)!=before.st_size
            or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns)):
            raise ServerError("Datei wurde zwischenzeitlich geändert oder überschreitet 4 MiB.")
    except OSError:
        raise ServerError("Die gewählte Datei konnte nicht gelesen werden.") from None
    return PreparedAttachment(str(uuid4()),str(uuid4()),name,len(content),sha256(content).hexdigest(),content)


def download_target(path):
    """Capture the exact existing target (if any), before user confirmation."""
    path=Path(path)
    try:
        st=path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise ServerError("Der Zielpfad konnte nicht geprüft werden.") from None
    if not stat.S_ISREG(st.st_mode):
        raise ServerError("Nur reguläre Zieldateien können ersetzt werden.")
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)


def save_verified_attachment(path,content,expected_target):
    """Publish verified bytes atomically; never replace an unconfirmed file.

    A new target uses atomic no-clobber linking. Existing targets are only
    replaced after the prior user confirmation and unchanged lstat identity.
    """
    path=Path(path)
    temporary=None
    try:
        if download_target(path)!=expected_target:
            raise ServerError("Zieldatei wurde zwischenzeitlich angelegt oder geändert.")
        fd,tmp=tempfile.mkstemp(prefix=".felxi-download-",suffix=".tmp",dir=path.parent)
        temporary=Path(tmp)
        with os.fdopen(fd,"wb") as file:
            file.write(content);file.flush();os.fsync(file.fileno())
        if expected_target is None:
            # Unlike replace(), link() fails if another process created target.
            os.link(temporary,path)
        else:
            if download_target(path)!=expected_target:
                raise ServerError("Zieldatei wurde zwischenzeitlich geändert.")
            os.replace(temporary,path)
    except OSError:
        raise ServerError("Datei konnte nicht sicher gespeichert werden; vorhandenes Ziel bleibt unverändert.") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def server_url(value):
    """TLS obligatorisch; unverschlüsseltes HTTP nur für echte Loopback-Ziele."""
    raw = str(value or "").strip()
    if not raw or any(ord(c) < 33 or ord(c) == 127 for c in raw) or "\\" in raw:
        raise ValueError("Bitte eine gültige Server-URL angeben.")
    try:
        p = urlsplit(raw)
        host = p.hostname
        port = p.port
        if not host or p.username is not None or p.password is not None or p.query or p.fragment:
            raise ValueError
        if p.path.rstrip("/") not in ("", "/api/v1"):
            raise ValueError
        loopback = host.lower() == "localhost"
        try:
            loopback = loopback or ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
        if p.scheme != "https" and not (p.scheme == "http" and loopback):
            raise ValueError
        if port is not None and not 1 <= port <= 65535:
            raise ValueError
        return urlunsplit((p.scheme, p.netloc, "", "", ""))
    except ValueError:
        raise ValueError("HTTPS-Serveradresse ohne Zugangsdaten, Pfad oder Parameter erforderlich. HTTP ist nur auf Loopback für lokale Entwicklung zulässig.") from None


@dataclass(frozen=True)
class ServerSession:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expiry: float
    user: dict
    memberships: tuple
    tenant_id: str | None
    company_id: str | None
    permissions: frozenset

    @property
    def expired(self):
        return time.monotonic() >= self.expiry

    def allowed(self, resource, action):
        permission = {"customers":"resource","products":"resource","suppliers":"resource","order-drafts":"order_draft","confirmed-orders":"confirmed_order","company-profile":"company_profile","company-users":"company_users","dashboard-summary":"dashboard","inventory":"inventory"}.get(resource)
        return bool(permission and action in ("read","write") and self.company_id and ("*" in self.permissions or f"{permission}.{action}" in self.permissions or f"{resource}.{action}" in self.permissions))


@dataclass(frozen=True)
class DraftPreview:
    draft_id: str
    draft_revision: int
    company_revision: int
    tenant_id: str
    company_id: str
    content: bytes = field(repr=False)


@dataclass(frozen=True)
class ConfirmedOrderPreview(DraftPreview):
    number: str
    confirmed_at: str


@dataclass(frozen=True)
class FollowupDraftPreview(DraftPreview):
    kind: str
    parent_number: str
    binding_revision: int = 0
    template_sha256: str | None = None
    output_sha256: str | None = None


@dataclass(frozen=True)
class StandaloneInvoicePreview(DraftPreview):
    kind: str = "Rechnung"
    binding_revision: int = 0
    template_sha256: str | None = None
    output_sha256: str | None = None


class ServerClient:
    def __init__(self, base_url, *, transport=None):
        self.base_url = server_url(base_url)
        self._transport = transport
        self.features = frozenset()

    def _request(self, method, path, *, session=None, payload=None, params=None, headers=None, binary=False, timeout_seconds=None):
        if os.environ.get("FELXI_TEST_NO_EXTERNAL") == "1" and self._transport is None:
            try: loopback = ipaddress.ip_address(urlsplit(self.base_url).hostname).is_loopback
            except ValueError: loopback = False
            if not loopback:
                raise ServerError("Externe Verbindung in diesem Testprofil gesperrt.")
        h = {"Accept":"application/pdf" if binary=="preview" else "application/octet-stream" if binary else "application/json"}
        h.update(headers or {})
        if "supplier_references" in self.features and (path=="/company-profile" or path=="/customers" or (path.startswith("/customers/") and path.count("/")==2)):
            h["X-Sortware-Master-Fields"]="supplier-references-v1"
        if session is not None:
            if session.expired and path != "/auth/logout":
                raise ServerError("Sitzung abgelaufen. Bitte erneut anmelden.", 401)
            h["Authorization"] = "Bearer " + session.access_token
        try:
            import ssl
            verify=True
            if self.base_url.startswith("https://"):
                try:
                    import truststore
                    verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                except ImportError:
                    verify=ssl.create_default_context()
            with httpx.Client(verify=verify, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(timeout_seconds,connect=5.0) if timeout_seconds is not None else (httpx.Timeout(24.0,connect=5.0) if binary=="preview" else 8.0),
                              transport=self._transport) as client:
                # The path is constructed exclusively from static routes and UUIDs.
                with client.stream(method, self.base_url + "/api/v1" + path,
                                   headers=h, json=payload, params=params) as response:
                    status = response.status_code
                    if status == 204:
                        return None
                    if not 200 <= status < 300:
                        messages={401:"Anmeldung fehlgeschlagen oder Sitzung abgelaufen.",
                                  403:"Für diese Aktion fehlt die Serverberechtigung.",
                                  404:"Datensatz oder Serverfunktion nicht verfügbar.",
                                  409:"Konflikt. Bitte Datensatz neu laden.",
                                  412:"Datensatz wurde inzwischen geändert. Bitte neu laden.",
                                  422:"Server hat die Eingaben abgelehnt.",
                                  429:"Zu viele Anfragen. Bitte später versuchen."}
                        raise ServerError(messages.get(status,"Serveranfrage fehlgeschlagen."), status, uncertain=method in ("POST","PUT") and (status >= 500 or 300 <= status < 400))
                    import json
                    chunks=[]; total=0
                    for part in response.iter_bytes():
                        total += len(part)
                        if total > (MAX_ATTACHMENT if binary else 4_000_000):
                            raise ServerError("Serverantwort zu groß.",uncertain=method in ("POST","PUT"))
                        chunks.append(part)
                    raw=b"".join(chunks)
                    if binary=="preview":
                        return raw,{key:response.headers.get(key,"") for key in (
                            "Content-Type","ETag","X-Draft-Id","X-Company-Profile-Revision","X-Content-SHA256","Cache-Control",
                            "X-Internal-Order-Number","X-Confirmed-At","X-Tenant-Id","X-Company-Id",
                            "X-Parent-Id","X-Parent-Revision","X-Parent-Number","X-Followup-Kind")} | {
                            key:response.headers[key] for key in ("X-Preview-Render","X-Design-Binding-Revision","X-Template-SHA256","X-Output-SHA256","X-Archive-Number") if key in response.headers}
                    if binary=="attachment-proof":
                        return raw,{key:response.headers.get(key,"") for key in ("Content-Type","Cache-Control","ETag","X-Attachment-SHA256","X-Tenant-Id","X-Company-Id","X-Draft-Id","X-Proof-Id","X-Proof-Revision")}
                    if binary:return raw,response.headers.get("X-Attachment-SHA256"),response.headers.get("Content-Type","")
                    return json.loads(raw)
        except ServerError:
            raise
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise ServerError("Server nicht erreichbar oder Antwort ungültig. TLS-Zertifikat und Verbindung prüfen.", uncertain=method in ("POST","PUT")) from None

    def health(self):
        health = self._request("GET", "/health")
        capabilities = self._request("GET", "/capabilities")
        if not isinstance(health, dict) or health.get("status") != "ok" or not isinstance(capabilities, dict) or capabilities.get("api_version") != 1 or capabilities.get("server_mode") != "pilot":
            raise ServerError("Kein kompatibler Sortware-Pilotserver.")
        self.features = frozenset(capabilities.get("features") or [])
        return capabilities

    @staticmethod
    def _session(data):
        try:
            access=data["access_token"]; refresh=data["refresh_token"]
            lifetime=float(data["expires_in"])
            if not isinstance(access,str) or not access or not isinstance(refresh,str) or not refresh or not 0 < lifetime <= 86400:
                raise ValueError
            if str(data.get("token_type","")).lower() != "bearer":
                raise ValueError
            user=data["user"]
            members=tuple(data["memberships"])
            if not isinstance(user,dict) or not all(isinstance(m,dict) and m.get("tenant_id") and m.get("company_id") for m in members):
                raise ValueError
            tenant,company=data.get("tenant_id"),data.get("company_id")
            if bool(tenant) != bool(company) or (company and not any(m["tenant_id"]==tenant and m["company_id"]==company for m in members)):
                raise ValueError
            permissions=frozenset(data.get("permissions") or [])
            return ServerSession(access,refresh,time.monotonic()+lifetime,user,members,tenant,company,permissions)
        except (KeyError,TypeError,ValueError,OverflowError):
            raise ServerError("Ungültige Sitzungsantwort des Servers.") from None

    def login(self, username, password):
        self.health()
        return self._session(self._request("POST","/auth/login",payload={"username":username,"password":password}))

    def select(self, session, tenant, company):
        if not any((m["tenant_id"],m["company_id"])==(tenant,company) for m in session.memberships):
            raise ServerError("Unternehmen nicht für diese Sitzung freigegeben.",403)
        scoped=self._session(self._request("POST","/auth/select",session=session,payload={"tenant_id":tenant,"company_id":company}))
        if (scoped.tenant_id,scoped.company_id)!=(tenant,company) or scoped.user.get("id") != session.user.get("id"):
            self.logout(scoped)
            raise ServerError("Server lieferte einen abweichenden Unternehmenskontext.")
        return scoped

    def logout(self, session):
        self._request("POST","/auth/logout",session=session)

    @staticmethod
    def _route(session, resource, action, ident=None):
        if resource not in RESOURCES or not session.allowed(resource, action):
            raise ServerError("Keine Berechtigung für diesen Bereich.",403)
        path="/"+resource
        if ident is not None:
            try: path+="/"+str(UUID(str(ident)))
            except (TypeError,ValueError,AttributeError): raise ServerError("Ungültige Datensatz-ID.") from None
        return path

    def list(self,session,resource):
        return self._list_path(session,self._route(session,resource,"read"))

    def _list_path(self,session,path):
        result=[]; cursor=None; visited=set()
        # Bounded initial pilot listing, no silent unbounded memory load.
        for _ in range(20):
            params={"limit":100}
            if cursor is not None: params["cursor"]=cursor
            data=self._request("GET",path,session=session,params=params)
            if not isinstance(data,dict) or not isinstance(data.get("items"),list):
                raise ServerError("Ungültige Datensatzliste.")
            result.extend(data["items"])
            cursor=data.get("next_cursor")
            if cursor is None or cursor=="": return result,False
            if not isinstance(cursor,(str,int)) or cursor in visited:
                raise ServerError("Ungültige Seitenfortsetzung.")
            visited.add(cursor)
        return result,True

    def event_feeds(self,session):
        """Independent metadata cursors, only where the server grants read access."""
        feeds=[]
        if "resource_revision" in self.features and any(session.allowed(x,"read") for x in RESOURCES[:3]):
            feeds.append("masters")
        if "order_drafts" in self.features and session.allowed("order-drafts","read"):
            feeds.append("drafts")
        return tuple(feeds)

    def poll_events(self,session,cursors):
        """Bound each feed to two pages of 100 metadata events per tick.

        Do not mutate caller-owned cursors. Only the matching active session
        may accept the returned cursor. Cursors from the two feeds are never
        compared or interchanged.
        """
        result={};events=[];backlog=False
        for feed in self.event_feeds(session):
            after=cursors.get(feed,0)
            if type(after) is not int or not 0<=after<=9223372036854775807:
                raise ServerError("Ungültiger Abgleichsstand.")
            path="/events" if feed=="masters" else "/order-draft-events"
            allowed=set(RESOURCES[:3]) if feed=="masters" else {"order-drafts"}
            more=False
            for _ in range(2):
                page=self._request("GET",path,session=session,params={"after":after,"limit":100})
                if not isinstance(page,dict) or not isinstance(page.get("items"),list) or len(page["items"])>100 or type(page.get("has_more")) is not bool:
                    raise ServerError("Ungültige Abgleichsantwort.")
                last=after
                for item in page["items"]:
                    if (not isinstance(item,dict) or type(item.get("cursor")) is not int
                        or not last<item["cursor"]<=9223372036854775807 or item.get("resource") not in allowed
                        or type(item.get("revision")) is not int or item["revision"]<1
                        or item.get("action") not in (("create","update","followup") if path=="/order-draft-events" and "followup_drafts" in self.features else ("create","update"))):
                        raise ServerError("Ungültiges Änderungsereignis.")
                    try: ident=str(UUID(str(item.get("id"))))
                    except (ValueError,TypeError,AttributeError):raise ServerError("Ungültiges Änderungsereignis.") from None
                    last=item["cursor"]
                    if session.allowed(item["resource"],"read"):
                        events.append((item["resource"],ident,item["revision"]))
                if type(page.get("next_cursor")) is not int or page["next_cursor"]!=last or (page["has_more"] and last==after):
                    raise ServerError("Ungültiger Abgleichsfortschritt.")
                after=last;more=page["has_more"]
                if not more:break
            result[feed]=after
            backlog=backlog or more
        return result,events,backlog


    def attachments_allowed(self,session,action):
        return bool(session and "draft_attachments" in self.features
                    and session.allowed("order-drafts",action))

    def _attachment_route(self,session,order_id,action,attachment_id=None):
        if not self.attachments_allowed(session,action):
            raise ServerError("Anlagen sind für diese Sitzung nicht freigegeben.",403)
        path=self._route(session,"order-drafts",action,order_id)+"/attachments"
        if attachment_id is not None:
            try:path+="/"+str(UUID(str(attachment_id)))
            except (ValueError,TypeError,AttributeError):raise ServerError("Ungültige Anlagen-ID.") from None
        return path

    @staticmethod
    def _attachment_meta(item):
        try:
            if (not isinstance(item,dict) or str(UUID(item["id"]))!=item["id"]
                or attachment_basename(item["filename"])!=item["filename"]
                or type(item["size"]) is not int or not 1<=item["size"]<=MAX_ATTACHMENT
                or not re.fullmatch(r"[a-f0-9]{64}",item["sha256"])
                or not isinstance(item["attached_at"],str)):
                raise ValueError
            return {k:item[k] for k in ("id","filename","size","sha256","attached_at")}
        except (ValueError,TypeError,KeyError,AttributeError,ServerError):
            raise ServerError("Ungültige Anlagenmetadaten.") from None

    def confirmed_attachments_allowed(self,session):
        return bool(self.internal_order_read_allowed(session) and "confirmed_order_attachments" in self.features
                    and session.allowed("company-profile","read"))

    def _confirmed_attachment_path(self,session,order_id,revision,attachment_id=None):
        if not self.confirmed_attachments_allowed(session):
            raise ServerError("Bestätigte Anlagen sind nicht freigegeben.",403)
        if type(revision) is not int or revision<2:raise ServerError("Ungültige Auftragsrevision.")
        try:
            path="/confirmed-orders/"+str(UUID(str(order_id)))+"/attachments"
            if attachment_id is not None:path+="/"+str(UUID(str(attachment_id)))
        except (ValueError,TypeError,AttributeError):raise ServerError("Ungültige Anlagen-ID.") from None
        return path,{"If-Match":f'"{revision}"'}

    def list_attachments(self,session,order_id,*,confirmed_revision=None):
        if confirmed_revision is None:
            result=self._request("GET",self._attachment_route(session,order_id,"read"),session=session)
        else:
            path,headers=self._confirmed_attachment_path(session,order_id,confirmed_revision)
            result=self._request("GET",path,session=session,headers=headers)
            if (type(result) is not dict or result.get("revision")!=confirmed_revision
                    or (str(result.get("tenant_id")),str(result.get("company_id")))!=(session.tenant_id,session.company_id)):
                raise ServerError("Bestätigte Anlagenliste nicht eindeutig verifiziert.")
        if (not isinstance(result,dict) or result.get("order_id")!=str(order_id)
            or type(result.get("revision")) is not int or result["revision"]<1
            or not isinstance(result.get("items"),list) or len(result["items"])>20):
            raise ServerError("Ungültige Anlagenliste.")
        items=[self._attachment_meta(x) for x in result["items"]]
        if len({x["id"] for x in items})!=len(items):raise ServerError("Doppelte Anlagen-ID.")
        return result["revision"],items

    def upload_attachment(self,session,order_id,revision,prepared):
        path=self._attachment_route(session,order_id,"write")
        if type(revision) is not int or revision<1 or not isinstance(prepared,PreparedAttachment):
            raise ServerError("Ungültige Anlagenrevision.")
        if (prepared.size!=len(prepared.content) or not 1<=prepared.size<=MAX_ATTACHMENT
            or prepared.digest!=sha256(prepared.content).hexdigest()):
            raise ServerError("Gewählte Datei stimmt nicht mehr mit ihrem Prüfwert überein.")
        payload={"id":str(UUID(prepared.id)),"filename":attachment_basename(prepared.filename),
                 "size":prepared.size,"sha256":prepared.digest,
                 "content_base64":base64.b64encode(prepared.content).decode("ascii")}
        headers={"If-Match":f'"{revision}"',"Idempotency-Key":str(UUID(prepared.key))}
        result=self._request("POST",path,session=session,payload=payload,headers=headers)
        try:
            meta=self._attachment_meta(result["attachment"])
            if (result["order_id"]!=str(order_id) or result["id"]!=prepared.id or type(result["revision"]) is not int
                or result["revision"]!=revision+1 or meta["id"]!=prepared.id or meta["size"]!=prepared.size
                or meta["filename"]!=prepared.filename or meta["sha256"]!=prepared.digest):
                raise ValueError
        except (KeyError,ValueError,TypeError,ServerError):
            raise ServerError("Server hat die Anlage nicht eindeutig bestätigt.",uncertain=True) from None
        return result["revision"],meta

    def download_attachment(self,session,order_id,metadata,*,confirmed_revision=None):
        meta=self._attachment_meta(metadata)
        if confirmed_revision is None:
            result=self._request("GET",self._attachment_route(session,order_id,"read",meta["id"]),session=session,binary=True)
        else:
            path,headers=self._confirmed_attachment_path(session,order_id,confirmed_revision,meta["id"])
            result=self._request("GET",path,session=session,headers=headers,binary=True)
        if not isinstance(result,tuple) or len(result)!=3:
            raise ServerError("Dateiantwort ungültig.")
        data,digest,mime=result
        if (mime.split(";",1)[0].strip().lower()!="application/octet-stream" or len(data)!=meta["size"]
            or digest!=meta["sha256"] or sha256(data).hexdigest()!=meta["sha256"]):
            raise ServerError("Datei-Prüfsumme oder Größe stimmt nicht. Nichts gespeichert.")
        return data


    def standalone_invoice_allowed(self,session,*,write=False):
        return bool(self.followup_allowed(session,write=write) and "standalone_invoice_drafts" in self.features
                    and (not write or all(session.allowed(k,a) for k,a in (("order-drafts","write"),("customers","read"),("products","read")))))

    def create_invoice(self,session,ident,values,operation):
        return self._write_invoice(session,ident,None,values,operation)

    def edit_invoice(self,session,ident,revision,values,operation):
        return self._write_invoice(session,ident,revision,values,operation)

    def _write_invoice(self,session,ident,revision,values,operation):
        if not self.standalone_invoice_allowed(session,write=True):raise ServerError("Rechnungsentwurf nicht freigegeben.",403)
        ident=str(UUID(ident));operation=str(UUID(operation));create=revision is None
        legacy_fields={"product_id","product_revision","quantity","art"}
        expanded=type(values.get("lines")) is list and any(type(line) is dict and set(line)-legacy_fields for line in values["lines"])
        if expanded and "invoice_free_positions" not in self.features:raise ServerError("Erweiterte Rechnungspositionen nicht freigegeben.",403)
        from core import invoice_draft_deposits as deposits
        if deposits.FIELD in values and deposits.CAPABILITY not in self.features:raise ServerError("Anzahlungs-Vormerkungen nicht freigegeben.",403)
        if not create and (type(revision) is not int or revision<1):raise ServerError("Ungültige Rechnungsrevision.")
        headers={"Idempotency-Key":operation}
        if not create:headers["If-Match"]=f'"{revision}"'
        result=self._request("POST" if create else "PUT","/invoice-drafts" if create else "/invoice-drafts/"+ident,session=session,
                             payload={"id":ident,"data":values} if create else {"data":values},headers=headers)
        try:
            from application.order_draft_data_source import validate_invoice_record
            from server.followup_details import normalize_details
            data=validate_invoice_record(result,ident=ident)
            if result["revision"]!=(1 if create else revision+1) or data["company_profile_revision"]!=values["company_revision"] or data["details"]!=normalize_details("Rechnung",values["details"]):raise ValueError
            if (data["customer_id"],data["customer_revision"])!=(values["customer_id"],values["customer_revision"]):raise ValueError
            if deposits.FIELD in values and data.get(deposits.FIELD,[])!=deposits.normalize(values[deposits.FIELD]):raise ValueError
            from decimal import Decimal
            if len(data["lines"])!=len(values["lines"]):raise ValueError
            if expanded:
                from server.followup_details import normalize_invoice_lines
                if data.get("calculation_version")!=2:raise ValueError
                expected=normalize_invoice_lines(values["lines"])
                fields={"position_type","quantity","art","unit_gross","tax_rate","discount_percent","discount_amount","product_id","product_revision","name","description","unit"}
                actual=[{k:v for k,v in line.items() if k in fields} for line in data["lines"]]
                if actual!=expected:raise ValueError
            else:
                for saved,requested in zip(data["lines"],values["lines"]):
                    if any(saved[k]!=requested[k] for k in ("product_id","product_revision","art")) or Decimal(saved["quantity"])!=Decimal(requested["quantity"]):raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise ServerError("Rechnungsentwurfsänderung nicht eindeutig bestätigt.",uncertain=True) from None
        return result

    def invoice_record(self,session,ident):
        if not self.standalone_invoice_allowed(session):raise ServerError("Rechnungsentwurf nicht freigegeben.",403)
        ident=str(UUID(ident));result=self._request("GET","/invoice-drafts/"+ident,session=session)
        try:
            from application.order_draft_data_source import validate_invoice_record
            validate_invoice_record(result,ident=ident)
        except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise ServerError("Rechnungsentwurf nicht eindeutig bestätigt.") from None
        return result

    def invoice_preview(self,session,selected):
        if not self.standalone_invoice_allowed(session):raise ServerError("Rechnungsentwurf nicht freigegeben.",403)
        ident=str(UUID(selected["id"]));revision=selected["revision"];cr=selected["company_profile_revision"]
        if selected.get("status")!="invoice_draft" or selected.get("kind")!="Rechnung" or type(revision) is not int or revision<1 or type(cr) is not int or cr<1:raise ServerError("Ungültiger Rechnungsentwurfsstand.")
        result=self._request("GET","/invoice-drafts/"+ident+"/preview",session=session,headers={"If-Match":f'"{revision}"'},binary="preview")
        if type(result) is not tuple or len(result)!=2 or type(result[1]) is not dict:raise ServerError("Ungültige Rechnungsvorschau.")
        content,headers=result
        if (type(content) is not bytes or not 10<=len(content)<=MAX_ATTACHMENT or not content.startswith(b"%PDF-")
            or headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf" or headers.get("ETag")!=f'"{revision}"'
            or headers.get("X-Draft-Id")!=ident or headers.get("X-Company-Profile-Revision")!=str(cr)
            or headers.get("X-Content-SHA256")!=sha256(content).hexdigest() or headers.get("X-Tenant-Id")!=session.tenant_id
            or headers.get("X-Company-Id")!=session.company_id or headers.get("X-Followup-Kind")!="invoice" or any(headers.get(k) for k in ("X-Parent-Id","X-Parent-Revision","X-Parent-Number","X-Archive-Number"))
            or "no-store" not in headers.get("Cache-Control","").lower()):raise ServerError("Rechnungsvorschau nicht eindeutig bestätigt.")
        mode=headers.get("X-Preview-Render");binding=headers.get("X-Design-Binding-Revision","");th=headers.get("X-Template-SHA256");oh=headers.get("X-Output-SHA256")
        if mode=="central" and re.fullmatch(r"[1-9][0-9]{0,3}",binding) and int(binding)<=1000 and all(type(h) is str and re.fullmatch(r"[0-9a-f]{64}",h) for h in (th,oh)):
            return StandaloneInvoicePreview(ident,revision,cr,session.tenant_id,session.company_id,content,"Rechnung",int(binding),th,oh)
        if mode!="standard" or binding!="0" or th is not None or oh is not None:raise ServerError("Rechnungsvorschau nicht eindeutig bestätigt.")
        return StandaloneInvoicePreview(ident,revision,cr,session.tenant_id,session.company_id,content)

    def invoice_preflight_allowed(self,session):
        return self.standalone_invoice_allowed(session)

    def invoice_preflight(self,session,selected):
        if not self.invoice_preflight_allowed(session) or selected.get("status")!="invoice_draft":raise ServerError("Rechnungsprüfung nicht freigegeben.",403)
        return self._document_preflight(session,selected,"/invoice-drafts/")

    def followup_allowed(self,session,*,write=False):
        return bool(self.internal_order_read_allowed(session) and "followup_drafts" in self.features
                    and session.allowed("company-profile","read")
                    and (not write or session.allowed("confirmed-orders","write")))

    def followup_options(self,session,selected):
        if not self.followup_allowed(session,write=True):raise ServerError("Folgebelege nicht freigegeben.",403)
        ident=str(UUID(selected["id"]));revision=selected["revision"]
        result=self._request("GET","/confirmed-orders/"+ident+"/followup-options",session=session,headers={"If-Match":f'"{revision}"'})
        if (type(result) is not dict or result.get("parent_id")!=ident or result.get("parent_revision")!=revision
                or result.get("parent_number")!=selected["number"] or type(result.get("options")) is not list):
            raise ServerError("Folgebelegoptionen nicht eindeutig verifiziert.")
        return result

    def create_followup(self,session,selected,kind,operation,*,details=None,deposit_proposals=None):
        if not self.followup_allowed(session,write=True):raise ServerError("Folgebelege nicht freigegeben.",403)
        ident=str(UUID(selected["id"]));revision=selected["revision"]
        if kind not in ("Bestellbestätigung","Lieferschein","Leistungsnachweis","Rechnung"):raise ServerError("Ungültiger Belegtyp.")
        if kind=="Rechnung" and "invoice_drafts" not in self.features:raise ServerError("Rechnungsentwürfe nicht freigegeben.",403)
        from server.followup_details import normalize_details
        details=normalize_details(kind,details or {})
        if details and not self.followup_edit_allowed(session):raise ServerError("Belegdaten nicht freigegeben.",403)
        payload={"kind":kind}
        if self.followup_edit_allowed(session):payload["details"]=details
        if deposit_proposals is not None:
            from core.invoice_draft_deposits import normalize
            if kind!="Rechnung" or "followup_invoice_draft_deposits" not in self.features or not self.followup_edit_allowed(session):raise ServerError("Anzahlungs-Vormerkungen nicht freigegeben.",403)
            deposit_proposals=normalize(deposit_proposals);payload["deposit_proposals"]=deposit_proposals
        result=self._request("POST","/confirmed-orders/"+ident+"/followups",session=session,payload=payload,
                             headers={"If-Match":f'"{revision}"',"Idempotency-Key":str(UUID(operation))})
        try:
            from application.order_draft_data_source import validate_followup_record
            data=validate_followup_record(result,parent=selected,kind=kind)
            if result["revision"]!=1 or data["details"]!=details or (deposit_proposals is not None and data.get("deposit_proposals",[])!=deposit_proposals):raise ValueError("Abweichende Belegdaten.")
        except (ValueError,TypeError,KeyError,AttributeError):
            raise ServerError("Folgebeleganlage nicht eindeutig bestätigt.",uncertain=True) from None
        return result

    def followup_edit_allowed(self,session):
        return bool(self.followup_allowed(session,write=True) and "followup_draft_edit" in self.features)

    def edit_followup(self,session,selected,details,operation,*,deposit_proposals=None):
        if not self.followup_edit_allowed(session):raise ServerError("Belegdaten nicht freigegeben.",403)
        from server.followup_details import normalize_details
        ident=str(UUID(selected["id"]));revision=selected["revision"]
        if type(revision) is not int or revision<1:raise ServerError("Ungültige Folgebelegrevision.")
        if selected["kind"]=="Rechnung" and "invoice_drafts" not in self.features:raise ServerError("Rechnungsentwürfe nicht freigegeben.",403)
        details=normalize_details(selected["kind"],details)
        payload={"details":details}
        if deposit_proposals is not None:
            from core.invoice_draft_deposits import normalize
            if selected["kind"]!="Rechnung" or "followup_invoice_draft_deposits" not in self.features:raise ServerError("Anzahlungs-Vormerkungen nicht freigegeben.",403)
            deposit_proposals=normalize(deposit_proposals);payload["deposit_proposals"]=deposit_proposals
        result=self._request("PUT","/followup-drafts/"+ident,session=session,payload=payload,
                             headers={"If-Match":f'"{revision}"',"Idempotency-Key":str(UUID(operation))})
        try:
            from application.order_draft_data_source import validate_followup_record
            if type(result.get("revision")) is not int or result["revision"] not in (revision,revision+1):raise ValueError
            expected={**selected,"revision":result["revision"],"document_date":details.get("document_date")}
            data=validate_followup_record(result,selected=expected)
            if data["details"]!=details or (deposit_proposals is not None and data.get("deposit_proposals",[])!=deposit_proposals):raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Belegdatenänderung nicht eindeutig bestätigt.",uncertain=True) from None
        return result

    def followup_preview_allowed(self,session):
        return bool(self.followup_allowed(session) and "followup_draft_preview" in self.features)

    def followup_preview(self,session,selected):
        if not self.followup_preview_allowed(session):raise ServerError("Folgebelegvorschau nicht freigegeben.",403)
        codes={"Bestellbestätigung":"confirmation","Lieferschein":"delivery","Leistungsnachweis":"service","Rechnung":"invoice"}
        try:
            ident=str(UUID(selected["id"]));cr=selected["company_profile_revision"];kind=selected["kind"]
            code=codes[kind]
            if kind=="Rechnung" and "invoice_drafts" not in self.features:raise ValueError
            revision=selected["revision"]
            if type(revision) is not int or revision<1 or type(cr) is not int or cr<1:raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Ungültiger Folgebelegstand.") from None
        result=self._request("GET","/followup-drafts/"+ident+"/preview",session=session,headers={"If-Match":f'"{revision}"'},binary="preview")
        if type(result) is not tuple or len(result)!=2 or type(result[1]) is not dict:raise ServerError("Ungültige Folgebelegvorschau.")
        content,headers=result
        if (type(content) is not bytes or not 10<=len(content)<=MAX_ATTACHMENT or not content.startswith(b"%PDF-")
            or headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf"
            or headers.get("ETag")!=f'"{revision}"' or headers.get("X-Draft-Id")!=ident
            or headers.get("X-Company-Profile-Revision")!=str(cr) or headers.get("X-Content-SHA256")!=sha256(content).hexdigest()
            or headers.get("X-Tenant-Id")!=session.tenant_id or headers.get("X-Company-Id")!=session.company_id
            or headers.get("X-Parent-Id")!=selected["parent_id"] or headers.get("X-Parent-Revision")!=str(selected["parent_revision"])
            or headers.get("X-Parent-Number")!=selected["parent_number"] or headers.get("X-Followup-Kind")!=code
            or "no-store" not in headers.get("Cache-Control","").lower()):
            raise ServerError("Folgebelegvorschau nicht eindeutig verifiziert.")
        if "followup_server_render" in self.features:
            mode=headers.get("X-Preview-Render");binding=headers.get("X-Design-Binding-Revision","")
            template_hash=headers.get("X-Template-SHA256");output_hash=headers.get("X-Output-SHA256")
            if mode=="central" and re.fullmatch(r"[1-9][0-9]{0,3}",binding) and int(binding)<=1000 and all(type(h) is str and re.fullmatch(r"[0-9a-f]{64}",h) for h in (template_hash,output_hash)):
                return FollowupDraftPreview(ident,revision,cr,session.tenant_id,session.company_id,content,kind,selected["parent_number"],int(binding),template_hash,output_hash)
            if mode!="standard" or binding!="0" or template_hash is not None or output_hash is not None:
                raise ServerError("Zentrale Renderfassung nicht eindeutig bestätigt.")
            return FollowupDraftPreview(ident,revision,cr,session.tenant_id,session.company_id,content,kind,selected["parent_number"])
        if "document_design_registry" in self.features:
            # Older servers have no headless renderer; retain their verified
            # portable-draft compatibility until they are explicitly upgraded.
            from services.server_document_design import DesignRegistry,allowed
            if allowed(self,session):
                resolved=DesignRegistry(self,session).resolved(code)
                if resolved is not None:
                    try:
                        from application.order_draft_data_source import validate_followup_record
                        from services.server_design_render import render_followup
                        data=validate_followup_record(self.followup_record(session,ident),selected=selected)
                        content=render_followup(data,resolved)
                    except (ValueError,TypeError,KeyError,RuntimeError,ImportError):
                        raise ServerError("Zentrale Vorlage konnte nicht vollständig gerendert werden. Kein lokaler Ausweichpfad.") from None
        return FollowupDraftPreview(ident,revision,cr,session.tenant_id,session.company_id,content,kind,selected["parent_number"])

    def followup_preflight_allowed(self,session):
        return bool(self.followup_allowed(session) and "document_design_registry" in self.features
                    and "followup_issuance_preflight" in self.features)

    def followup_preflight(self,session,selected):
        if not self.followup_preflight_allowed(session):raise ServerError("Zentrale Ausgabeprüfung nicht verfügbar.",403)
        return self._document_preflight(session,selected,"/followup-drafts/")

    def _document_preflight(self,session,selected,path):
        from server.followup_details import COMMON,TYPED,PREFLIGHT_ISSUE_LABELS
        ident=str(UUID(selected["id"]));revision=selected["revision"];kind=selected["kind"]
        if kind=="Rechnung" and "invoice_drafts" not in self.features:raise ServerError("Rechnungsentwürfe nicht freigegeben.",403)
        if type(revision) is not int or revision<1 or kind not in TYPED:raise ServerError("Ungültiger Folgebelegstand.")
        result=self._request("GET",path+ident+"/preflight",session=session,headers={"If-Match":f'"{revision}"'})
        try:
            if type(result) is not dict or set(result)!={"tenant_id","company_id","id","revision","kind","missing_fields","issues","binding_revision","template_sha256","output_sha256","numbering","technical_ready","issuance_enabled"}:raise ValueError
            if (result["tenant_id"],result["company_id"],result["id"],result["revision"],result["kind"])!=(session.tenant_id,session.company_id,ident,revision,kind) or type(result["revision"]) is not int:raise ValueError
            missing,issues=result["missing_fields"],result["issues"]
            if (type(missing) is not list or type(issues) is not list or len(set(missing))!=len(missing) or len(set(issues))!=len(issues)
                    or set(missing)-set((*COMMON,*TYPED[kind])) or set(issues)-set(PREFLIGHT_ISSUE_LABELS)):raise ValueError
            if result["technical_ready"] is not (not (missing or issues)) or result["issuance_enabled"] is not False:raise ValueError
            rev=result["binding_revision"]
            if type(rev) is not int or not 0<=rev<=1000:raise ValueError
            if rev==0:
                if "design_binding" not in issues or any(result[k] is not None for k in ("template_sha256","output_sha256","numbering")):raise ValueError
            else:
                if "design_binding" in issues or not all(type(result[k]) is str and re.fullmatch(r"[0-9a-f]{64}",result[k]) for k in ("template_sha256","output_sha256")):raise ValueError
            number=result["numbering"]
            if number is not None:
                code={"Bestellbestätigung":"CONFIRMATION","Lieferschein":"DELIVERY","Leistungsnachweis":"SERVICE","Rechnung":"INVOICE"}[kind]
                if (type(number) is not dict or set(number)!={"series","period","prefix","width"} or number["series"]!="FOLLOWUP_"+code
                        or type(number["period"]) is not str or not re.fullmatch(r"[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?",number["period"])
                        or type(number["prefix"]) is not str or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,15}",number["prefix"]) or number["prefix"]=="BEST"
                        or type(number["width"]) is not int or not 3<=number["width"]<=8):raise ValueError
            elif result["technical_ready"]:raise ValueError
            return result
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Ausgabeprüfung nicht eindeutig bestätigt.") from None

    def followup_record(self,session,ident):
        if not self.followup_allowed(session):raise ServerError("Folgebelege nicht freigegeben.",403)
        return self._request("GET","/followup-drafts/"+str(UUID(ident)),session=session)

    def internal_order_read_allowed(self,session):
        return bool(session and not session.expired and "internal_order_confirmation" in self.features
                    and session.allowed("order-drafts","read") and session.allowed("confirmed-orders","read"))

    def internal_order_confirm_allowed(self,session):
        return bool(self.internal_order_read_allowed(session) and "company_profile_revision" in self.features
                    and session.allowed("order-drafts","write") and session.allowed("confirmed-orders","write")
                    and session.allowed("company-profile","read") and session.allowed("customers","read") and session.allowed("products","read"))

    def order_overview(self,session):
        if not self.internal_order_read_allowed(session):raise ServerError("Interne Auftragsansicht nicht freigegeben.",403)
        return self._list_path(session,"/order-overview")

    def confirmation_profile(self,session):
        if not self.internal_order_confirm_allowed(session):raise ServerError("Interne Auftragsbestätigung nicht freigegeben.",403)
        profile=self.company_profile(session)
        if (type(profile) is not dict or (profile.get("tenant_id"),profile.get("company_id"))!=(session.tenant_id,session.company_id)
                or type(profile.get("revision")) is not int or not 1<=profile["revision"]<=9223372036854775807
                or type(profile.get("data")) is not dict or type(profile["data"].get("name")) is not str or not profile["data"]["name"].strip()
                or type(profile["data"].get("adresse_zeilen")) is not list or not profile["data"]["adresse_zeilen"]
                or not all(type(v) is str and v.strip() for v in profile["data"]["adresse_zeilen"])):
            raise ServerError("Für die interne Bestätigung ist ein bestätigtes Firmenprofil mit Name und Adresse erforderlich.")
        return profile

    def confirm_internal_order(self,session,ident,revision,company_revision,operation_key):
        if not self.internal_order_confirm_allowed(session):raise ServerError("Interne Auftragsbestätigung nicht freigegeben.",403)
        if (type(revision) is not int or not 1<=revision<9223372036854775807
                or type(company_revision) is not int or not 1<=company_revision<=9223372036854775807):
            raise ServerError("Ungültiger Entwurfs-/Firmenprofilstand.")
        try:op=str(UUID(str(operation_key)));ident=str(UUID(str(ident)))
        except (ValueError,TypeError):raise ServerError("Ungültige Vorgangs-ID.") from None
        if UUID(op).int==0 or UUID(ident).int==0:raise ServerError("Ungültige Vorgangs-ID.")
        path=self._route(session,"order-drafts","write",ident)+"/confirm"
        result=self._request("POST",path,session=session,payload={"company_revision":company_revision},
                             headers={"If-Match":f'"{revision}"',"Idempotency-Key":op})
        try:
            data=result["data"]
            if (type(result) is not dict or result["id"]!=ident or result["operation_id"]!=op
                    or type(result["draft_revision"]) is not int or result["draft_revision"]!=revision
                    or type(result["number"]) is not str or not re.fullmatch(r"BEST-[0-9]{4}-[0-9]{6}",result["number"]) or result["number"].endswith("-000000")
                    or type(data) is not dict or data.get("status")!="confirmed_internal" or data.get("kind")!="Bestellung"
                    or data.get("central_confirmation") is not True or data.get("number")!=result["number"]
                    or data.get("external_issuance") is not False or data.get("stock_effect") is not False
                    or type(data.get("company_profile_revision")) is not int or data["company_profile_revision"]!=company_revision
                    or type(data.get("company_profile_snapshot")) is not dict or not data["company_profile_snapshot"].get("name")
                    or not data["company_profile_snapshot"].get("adresse_zeilen")):
                raise ValueError
            from datetime import datetime
            if type(result.get("confirmed_at")) is not str or datetime.fromisoformat(result["confirmed_at"]).tzinfo is None:
                raise ValueError
        except (KeyError,ValueError,TypeError):
            raise ServerError("Interne Auftragsbestätigung nicht eindeutig bestätigt.",uncertain=True) from None
        return result

    def confirmed_internal_order(self,session,ident):
        if not self.internal_order_read_allowed(session):raise ServerError("Interne Auftragsansicht nicht freigegeben.",403)
        try:ident=str(UUID(str(ident)))
        except (ValueError,TypeError):raise ServerError("Ungültige Auftrags-ID.") from None
        return self._request("GET","/confirmed-orders/"+ident,session=session)

    def confirmed_preview_allowed(self,session):
        return bool(self.internal_order_read_allowed(session) and "confirmed_order_preview" in self.features
                    and session.allowed("company-profile","read"))

    def confirmed_preview(self,session,selected):
        if not self.confirmed_preview_allowed(session):
            raise ServerError("Interne Auftragsvorschau nicht freigegeben.",403)
        try:
            ident=str(UUID(selected["id"]))
            revision=selected["revision"];cr=selected["company_profile_revision"]
            number=selected["number"];confirmed=selected["confirmed_at"]
            from datetime import datetime
            if (type(revision) is not int or revision<2 or type(cr) is not int or cr<1
                    or type(number) is not str or not re.fullmatch(r"BEST-[0-9]{4}-[0-9]{6,}",number)
                    or type(confirmed) is not str or datetime.fromisoformat(confirmed).tzinfo is None):
                raise ValueError
        except (KeyError,ValueError,TypeError,AttributeError):
            raise ServerError("Ungültiger interner Auftragsstand.") from None
        result=self._request("GET","/confirmed-orders/"+ident+"/preview",session=session,
                             headers={"If-Match":f'"{revision}"'},binary="preview")
        if type(result) is not tuple or len(result)!=2 or type(result[1]) is not dict:
            raise ServerError("Ungültige PDF-Vorschauantwort.")
        content,headers=result
        if (type(content) is not bytes or not 10<=len(content)<=MAX_ATTACHMENT or not content.startswith(b"%PDF-")
                or headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf"
                or headers.get("ETag")!=f'"{revision}"' or headers.get("X-Draft-Id")!=ident
                or headers.get("X-Company-Profile-Revision")!=str(cr)
                or headers.get("X-Content-SHA256")!=sha256(content).hexdigest()
                or headers.get("X-Internal-Order-Number")!=number or headers.get("X-Confirmed-At")!=confirmed
                or headers.get("X-Tenant-Id")!=session.tenant_id or headers.get("X-Company-Id")!=session.company_id
                or "no-store" not in headers.get("Cache-Control","").lower()):
            raise ServerError("Interner Auftragsstand konnte nicht eindeutig verifiziert werden.")
        return ConfirmedOrderPreview(ident,revision,cr,session.tenant_id,session.company_id,content,number,confirmed)

    def draft_preview_allowed(self,session):
        return bool(session and not session.expired and {"order_draft_preview","order_drafts","company_profile_revision"}<=self.features
                    and session.allowed("order-drafts","read") and session.allowed("company-profile","read")
                    and session.allowed("customers","read") and session.allowed("products","read"))

    def draft_preview(self,session,ident,revision):
        if not self.draft_preview_allowed(session):
            raise ServerError("Auftragsentwurf-Vorschau nicht freigegeben.",403)
        if type(revision) is not int or not 1<=revision<=9223372036854775807:
            raise ServerError("Ungültige Entwurfsrevision.")
        path=self._route(session,"order-drafts","read",ident)+"/preview"
        profile=self.company_profile(session)
        if (type(profile) is not dict or profile.get("tenant_id")!=session.tenant_id
                or profile.get("company_id")!=session.company_id or type(profile.get("revision")) is not int):
            raise ServerError("Firmenprofil nicht eindeutig bestätigt.")
        cr=profile["revision"]
        if cr==0:
            raise ServerError("Firmenprofil noch nicht eingerichtet. Für die Vorschau sind Firmenname und Adresse erforderlich.")
        if not 1<=cr<=9223372036854775807 or type(profile.get("data")) is not dict:
            raise ServerError("Ungültiger Firmenprofilstand.")
        if not profile["data"].get("name") or not profile["data"].get("adresse_zeilen"):
            raise ServerError("Für die Vorschau sind Firmenname und Adresse erforderlich.")
        result=self._request("GET",path,session=session,params={"company_revision":cr},
                             headers={"If-Match":f'"{revision}"'},binary="preview")
        if type(result) is not tuple or len(result)!=2 or type(result[1]) is not dict:
            raise ServerError("Ungültige PDF-Vorschauantwort.")
        content,headers=result
        if (type(content) is not bytes or not 10<=len(content)<=MAX_ATTACHMENT or not content.startswith(b"%PDF-")
                or headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf"
                or headers.get("ETag")!=f'"{revision}"' or headers.get("X-Draft-Id")!=str(ident)
                or headers.get("X-Company-Profile-Revision")!=str(cr)
                or headers.get("X-Content-SHA256")!=sha256(content).hexdigest()
                or "no-store" not in headers.get("Cache-Control","").lower()):
            raise ServerError("Vorschau konnte nicht als erwarteter Firmen-/Entwurfsstand verifiziert werden.")
        return DraftPreview(str(ident),revision,cr,session.tenant_id,session.company_id,content)


    def get(self,session,resource,ident):
        return self._request("GET",self._route(session,resource,"read",ident),session=session)

    def put(self,session,resource,ident,data,revision=None,*,operation_key=None):
        path=self._route(session,resource,"write",ident if revision is not None else None)
        h={"Idempotency-Key":str(UUID(str(operation_key))) if operation_key else str(uuid4())}
        payload={"data":data}
        if revision is None:
            payload["id"]=str(UUID(str(ident)))
            method="POST"
        else:
            if type(revision) is not int or revision < 1:
                raise ServerError("Ungültige Datensatzrevision.")
            h["If-Match"]=f'"{revision}"'
            method="PUT"
        result=self._request(method,path,session=session,payload=payload,headers=h)
        if not isinstance(result,dict) or result.get("id") != str(ident) or type(result.get("revision")) is not int:
            raise ServerError("Server hat die Änderung nicht eindeutig bestätigt.",uncertain=True)
        return result


    def dashboard_summary(self,session,*,recent=False,stock_warnings=False):
        if "dashboard_summary" not in self.features or not session.allowed("dashboard-summary","read"):
            raise ServerError("Dashboard nicht freigegeben.",403)
        params={"recent":True} if recent else {}
        if stock_warnings:
            if "dashboard_stock_warnings" not in self.features or not self.inventory_allowed(session,"read") or not session.allowed("products","read"):
                raise ServerError("Bestandswarnungen nicht freigegeben.",403)
            params["stock_warnings"]=True
        return self._request("GET","/dashboard-summary",session=session,params=params or None)

    def company_profile(self,session):
        if "company_profile_revision" not in self.features or not session.allowed("company-profile","read"):
            raise ServerError("Firmenprofil nicht freigegeben.",403)
        return self._request("GET","/company-profile",session=session)

    def put_company_profile(self,session,data,revision,operation_key):
        if "company_profile_revision" not in self.features or not session.allowed("company-profile","write"):
            raise ServerError("Firmenprofil nicht freigegeben.",403)
        if type(revision) is not int or revision<0:raise ServerError("Ungültige Firmenrevision.")
        result=self._request("PUT","/company-profile",session=session,payload={"data":data},headers={"If-Match":f'"{revision}"',"Idempotency-Key":operation_key})
        if (not isinstance(result,dict) or result.get("tenant_id")!=session.tenant_id or result.get("company_id")!=session.company_id
                or type(result.get("revision")) is not int or result["revision"]!=revision+1 or not isinstance(result.get("data"),dict)):
            raise ServerError("Firmenänderung nicht eindeutig bestätigt.",uncertain=True)
        return result

    def company_users(self,session):
        if "company_users_read" not in self.features or not session.allowed("company-users","read"):
            raise ServerError("Benutzerliste nicht freigegeben.",403)
        return self._request("GET","/company-users",session=session,params={"role_matrix":True})

    def inventory_allowed(self,session,action):
        return bool(session and session.company_id and "inventory_pilot" in self.features
                    and f"inventory.{action}" in session.permissions)

    def _inventory_path(self,session,path,action):
        if not self.inventory_allowed(session,action):
            raise ServerError("Lagerpilot nicht freigegeben.",403)
        if path not in ("sites","balances","commands"):
            raise ServerError("Unbekannter Lagerpfad.")
        return "/inventory/"+path

    @staticmethod
    def _inventory_uuid(value):
        try:return str(UUID(str(value)))
        except (ValueError,TypeError,AttributeError):raise ServerError("Ungültige Lagerreferenz.") from None

    def inventory_list(self,session,path):
        from decimal import Decimal, InvalidOperation
        url=self._inventory_path(session,path,"read")
        if path=="commands":raise ServerError("Keine allgemeine Buchungsliste.")
        items=[]; cursor=None; visited=set(); identities=set()
        for _ in range(20):
            params={"limit":100}
            if cursor is not None:
                if path=="sites":params["after"]=cursor
                else:params.update(after_site_id=cursor[0],after_product_id=cursor[1])
            data=self._request("GET",url,session=session,params=params)
            if not isinstance(data,dict) or not isinstance(data.get("items"),list) or len(data["items"])>100:
                raise ServerError("Ungültige Lagerliste.")
            try:
                for row in data["items"]:
                    if path=="sites":
                        identity=self._inventory_uuid(row["id"])
                        if type(row["active"]) is not bool or not isinstance(row["name"],str):raise ValueError
                    else:
                        identity=(self._inventory_uuid(row["site_id"]),self._inventory_uuid(row["product_id"]))
                        qty=[Decimal(row[f]) for f in ("on_hand","reserved","available")]
                        if any(not q.is_finite() or q<0 or q>10**12 for q in qty) or qty[0]-qty[1]!=qty[2]:
                            raise ValueError
                    if identity in identities:raise ValueError
                    identities.add(identity);items.append(row)
                next_cursor=data["next_cursor"]
                if next_cursor is None:return items
                if not data["items"]:raise ValueError
                if path=="sites":
                    cursor=self._inventory_uuid(next_cursor)
                    if cursor!=self._inventory_uuid(items[-1]["id"]):raise ValueError
                else:
                    cursor=(self._inventory_uuid(next_cursor["site_id"]),self._inventory_uuid(next_cursor["product_id"]))
                    if cursor!=(self._inventory_uuid(items[-1]["site_id"]),self._inventory_uuid(items[-1]["product_id"])):raise ValueError
                if cursor in visited:raise ValueError
                visited.add(cursor)
            except (KeyError,ValueError,TypeError,InvalidOperation):
                raise ServerError("Ungültige oder doppelte Lagerdaten.") from None
        raise ServerError("Zu viele Lagerdaten für die Pilotansicht. Bitte Verwaltung später paginieren.")

    def inventory_create_site(self,session,payload):
        ident=self._inventory_uuid(payload.get("id"));path=self._inventory_path(session,"sites","write")
        data={"id":ident,"name":str(payload.get("name") or "").strip(),"confirmed":True}
        if not data["name"] or len(data["name"])>160:raise ServerError("Lagername erforderlich.")
        result=self._request("POST",path,session=session,payload=data,headers={"Idempotency-Key":ident})
        if not isinstance(result,dict) or result.get("id")!=ident or result.get("name")!=data["name"] or type(result.get("active")) is not bool:
            raise ServerError("Lageranlage nicht eindeutig bestätigt.",uncertain=True)
        return result

    def inventory_command(self,session,payload):
        from decimal import Decimal, InvalidOperation
        import re
        path=self._inventory_path(session,"commands","write")
        action=payload.get("action")
        if action not in ("receipt","transfer","reserve","release"):
            raise ServerError("Unbekannte Lageraktion.")
        data={"operation_id":self._inventory_uuid(payload.get("operation_id")),
              "site_id":self._inventory_uuid(payload.get("site_id")),
              "product_id":self._inventory_uuid(payload.get("product_id")),
              "action":action,"confirmed":True,"quantity":payload.get("quantity")}
        try:
            if type(data["quantity"]) is not str or not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,3})?",data["quantity"]) or not 0<Decimal(data["quantity"])<=10**9:
                raise ValueError
        except (ValueError,InvalidOperation):
            raise ServerError("Positive Menge mit maximal drei Nachkommastellen erforderlich.") from None
        if action=="transfer":
            data["to_site_id"]=self._inventory_uuid(payload.get("to_site_id"))
            if data["to_site_id"]==data["site_id"]:raise ServerError("Quell- und Ziellager müssen verschieden sein.")
        if action in ("reserve","release"):data["reservation_id"]=self._inventory_uuid(payload.get("reservation_id"))
        result=self._request("POST",path,session=session,payload=data,headers={"Idempotency-Key":data["operation_id"]})
        try:
            if (not isinstance(result,dict) or result["operation_id"]!=data["operation_id"]
                    or result["product_id"]!=data["product_id"] or result["action"]!=action
                    or result["reservation_id"]!=data.get("reservation_id")):
                raise ValueError
            quantity=Decimal(data["quantity"])
            if action in ("reserve","release"):
                remaining=result["reservation_remaining"]
                if type(remaining) is not str or not Decimal(0)<=Decimal(remaining)<=Decimal(10**12):raise ValueError
            elif result["reservation_remaining"] is not None:raise ValueError
            expected=[(data["site_id"],"transfer_out" if action=="transfer" else action)]
            if action=="transfer":expected.append((data["to_site_id"],"transfer_in"))
            entries=result["entries"]
            if not isinstance(entries,list) or len(entries)!=len(expected):raise ValueError
            fields=("quantity","on_hand_before","on_hand_after","reserved_before","reserved_after","available_after")
            for entry,(site,operation) in zip(entries,expected):
                if entry["site_id"]!=site or entry["action"]!=operation:raise ValueError
                if any(type(entry[k]) is not str for k in fields):raise ValueError
                q,prev,new,res_prev,res_new,available=(Decimal(entry[k]) for k in fields)
                if any(not x.is_finite() or not 0<=x<=10**12 or x!=x.quantize(Decimal("0.001")) for x in (q,prev,new,res_prev,res_new,available)):
                    raise ValueError
                if q!=quantity or res_prev>prev or res_new>new or new-res_new!=available:raise ValueError
                stock_delta={"receipt":q,"transfer_out":-q,"transfer_in":q,"reserve":Decimal(0),"release":Decimal(0)}[operation]
                reserved_delta={"reserve":q,"release":-q}.get(operation,Decimal(0))
                if new-prev!=stock_delta or res_new-res_prev!=reserved_delta:raise ValueError
        except (KeyError,ValueError,TypeError,InvalidOperation):
            raise ServerError("Lageraktion nicht eindeutig bestätigt.",uncertain=True) from None
        return result
