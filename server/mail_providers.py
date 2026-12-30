"""Operator-provisioned SMTP authorization using the isolated Aerion server pipe.

Credentials never enter an HTTP request, DB, local desktop vault, command line
or response. Explicit send operations use a durable server reservation.
"""
from dataclasses import dataclass,field
from email.headerregistry import Address
from email.errors import HeaderParseError
import base64,ipaddress,json,os,platform,re,stat,subprocess,sys,threading,time
from pathlib import Path
from uuid import UUID

ROOT=Path(__file__).resolve().parents[1]
FIELDS={"tenant_id","company_id","sender_id","revision","address","host","port","security","username","password"}
TTL=300
COOLDOWN=10


def _identifier(value):
    return type(value) is str and str(UUID(value))==value and UUID(value).int!=0


def _text(value,limit):
    return type(value) is str and 0<len(value.encode("utf-8",errors="strict"))<=limit and all(ord(c)>=32 and ord(c)!=127 for c in value)


@dataclass(frozen=True)
class Provider:
    tenant_id:str
    company_id:str
    sender_id:str
    revision:int
    address:str
    host:str
    port:int
    security:str
    username:str=field(repr=False)
    password:str=field(repr=False)
    seen_write:bool=False
    move_write:bool=False

    @property
    def key(self):
        return self.tenant_id,self.company_id,self.sender_id,self.revision

    @classmethod
    def checked(cls,raw,*,allow_seen=False,allow_move=False):
        try:
            permitted=FIELDS|({'seen_write'} if allow_seen else set())|({'move_write'} if allow_move else set())
            if type(raw) is not dict or not FIELDS<=set(raw)<=permitted:raise ValueError
            if any(k in raw and type(raw[k]) is not bool for k in ('seen_write','move_write')):raise ValueError
            if raw.get('move_write',False) and raw['security']!='tls':raise ValueError
            if not all(_identifier(raw[k]) for k in ("tenant_id","company_id","sender_id")):raise ValueError
            if type(raw["revision"]) is not int or not 1<=raw["revision"]<2**63:raise ValueError
            if (not _text(raw["address"],320) or Address(addr_spec=raw["address"]).addr_spec!=raw["address"]
                or not Address(addr_spec=raw["address"]).domain or any(c.isspace() for c in raw["address"])):raise ValueError
            if not _text(raw["host"],253) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}",raw["host"]):raise ValueError
            if type(raw["port"]) is not int or not 1<=raw["port"]<=65535 or raw["security"] not in ("tls","starttls"):raise ValueError
            if not _text(raw["username"],512) or not _text(raw["password"],8192):raise ValueError
            return cls(**raw)
        except (ValueError,TypeError,KeyError,AttributeError,HeaderParseError,UnicodeError):
            raise ValueError("Invalid operator mail provider configuration") from None


def operator_configuration(prefix="SORTWARE_MAIL_PROVIDERS"):
    if prefix not in ("SORTWARE_MAIL_PROVIDERS","SORTWARE_IMAP_PROVIDERS"):raise ValueError("Invalid operator configuration source")
    value=os.environ.get(prefix+"_JSON","")
    filename=os.environ.get(prefix+"_FILE","")
    if not filename:return value
    if value or os.name!="posix":raise ValueError("Use one operator secret source; private file source requires POSIX")
    path=Path(filename)
    try:
        if not path.is_absolute() or path.is_symlink() or path.resolve().is_relative_to(ROOT.resolve()):
            raise ValueError
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,"rb") as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0,os.geteuid()) or info.st_mode&0o077:
                raise ValueError
            raw=stream.read(65537)
        if len(raw)>65536:raise ValueError
        return raw.decode("utf-8")
    except (OSError,ValueError,UnicodeError):
        raise ValueError("Invalid private operator mail provider file") from None


def worker_path():
    root=ROOT/"integrations"/"aerion_engine"
    if sys.platform=="win32" and platform.machine().lower() in ("amd64","x86_64"):
        return root/"sortware-server-mail.exe"
    if sys.platform.startswith("linux"):
        arch={"amd64":"amd64","x86_64":"amd64","aarch64":"arm64","arm64":"arm64"}.get(platform.machine().lower())
        if arch:return root/("sortware-server-mail-linux-"+arch)
    return None


def _rpc(payload):
    path=worker_path()
    if path is None or path.is_symlink() or not path.is_file():return None
    data=json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode()
    if len(data)>(10*1024*1024 if payload.get("op") in ("smtp_send","smtp_send_multi","smtp_send_attachments") else 32000):return None
    # The worker requires neither the DB DSN nor unrelated environment secrets.
    # Preserve only OS essentials; certificate verification uses platform trust.
    env={k:os.environ[k] for k in ("SystemRoot","WINDIR","TEMP","TMP","LANG","LC_ALL") if k in os.environ}
    try:
        answer=subprocess.run([str(path)],input=data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            cwd=str(path.parent),env=env,timeout=60 if payload.get("op") in ("smtp_send","smtp_send_multi","smtp_send_attachments") else 35,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if answer.returncode or len(answer.stdout)>({"imap_read":3*1024*1024,"imap_list":256*1024,"imap_folders":256*1024,"imap_folder_list":256*1024,"imap_history_page":256*1024,"imap_folder_read":3*1024*1024}.get(payload.get("op"),4096)):return None
        parsed=json.loads(answer.stdout)
        return parsed if type(parsed) is dict else None
    except (OSError,ValueError,subprocess.TimeoutExpired):
        return None


def _network_allowed(provider):
    # Explicit test isolation also prevents accidental DNS/Internet access.
    if os.environ.get("FELXI_TEST_NO_EXTERNAL")=="1":
        try:return ipaddress.ip_address(provider.host).is_loopback
        except ValueError:return False
    return True


def smtp_probe(provider):
    if not _network_allowed(provider):return False
    hello=_rpc({"protocol":1,"op":"hello"})
    if hello!={"ok":True,"protocol":1,"engine":"Aerion server SMTP"}:return False
    result=_rpc({"protocol":1,"op":"smtp_probe","host":provider.host,"port":provider.port,
        "security":provider.security,"username":provider.username,"password":provider.password})
    return result=={"ok":True,"code":"authenticated"}


def smtp_send(provider,recipient,raw):
    if not _network_allowed(provider):return "not_sent"
    if _rpc({"protocol":1,"op":"send_capability"})!={"ok":True,"code":"smtp_send"}:return "not_sent"
    if type(raw) is not bytes or not 1<=len(raw)<=6*1024*1024:return "not_sent"
    answer=_rpc({"protocol":1,"op":"smtp_send","host":provider.host,"port":provider.port,
        "security":provider.security,"username":provider.username,"password":provider.password,
        "sender":provider.address,"recipient":recipient,"raw":base64.b64encode(raw).decode("ascii")})
    if type(answer) is dict and set(answer)=={"ok","state"} and answer["ok"] is True and answer["state"] in ("accepted","not_sent","unknown"):
        return answer["state"]
    return "unknown"


def smtp_send_multi(provider,to,cc,bcc,raw):
    """New exact multi-envelope capability; never fall back to one recipient."""
    from core.mail_compose_send import exact_address
    from core.mail_compose_draft import MAX_RECIPIENTS
    groups=(to,cc,bcc)
    if any(type(g) is not list for g in groups):return "not_sent"
    if not 1<=sum(len(g) for g in groups)<=MAX_RECIPIENTS:return "not_sent"
    try:
        recipients=[exact_address(addr) for group in groups for addr in group]
        if len({a.casefold() for a in recipients})!=len(recipients):return "not_sent"
    except (ValueError,TypeError):return "not_sent"
    if type(raw) is not bytes or not 1<=len(raw)<=6*1024*1024:return "not_sent"
    if not _network_allowed(provider):return "not_sent"
    if _rpc({"protocol":1,"op":"send_multi_capability"})!={"ok":True,"code":"smtp_send_multi"}:return "not_sent"
    answer=_rpc({"protocol":1,"op":"smtp_send_multi","host":provider.host,"port":provider.port,
        "security":provider.security,"username":provider.username,"password":provider.password,
        "sender":provider.address,"to":to,"cc":cc,"bcc":bcc,"raw":base64.b64encode(raw).decode("ascii")})
    if type(answer) is dict and set(answer)=={"ok","state"} and answer["ok"] is True and answer["state"] in ("accepted","not_sent","unknown"):return answer["state"]
    return "unknown"


def attachment_send_capability():
    return _rpc({"protocol":1,"op":"send_attachments_capability"})=={"ok":True,"code":"smtp_send_attachments_v1"}


def smtp_send_attachments(provider,to,cc,bcc,raw,manifest):
    """Separate exact attachment capability; never fall back to text send."""
    from core.mail_compose_send import exact_address,DIGEST,ATTACHMENT_MAX_BYTES,ATTACHMENT_MAX_FILES,ATTACHMENT_MIME_LIMIT
    from core.mail_compose_draft import valid_uuid,MAX_RECIPIENTS
    from hashlib import sha256
    groups=(to,cc,bcc)
    if any(type(g) is not list for g in groups) or not 1<=sum(len(g) for g in groups)<=MAX_RECIPIENTS:return "not_sent"
    try:
        addresses=[exact_address(addr) for group in groups for addr in group]
        if len(set(a.casefold() for a in addresses))!=len(addresses):return "not_sent"
        if type(manifest) is not list or not 1<=len(manifest)<=ATTACHMENT_MAX_FILES:return "not_sent"
        metadata=[];seen=set()
        for entry in manifest:
            if set(entry)!={"id","filename","size","sha256"} or not valid_uuid(entry["id"]) or entry["id"] in seen or type(entry["filename"]) is not str or type(entry["size"]) is not int or not 1<=entry["size"]<=ATTACHMENT_MAX_BYTES or not DIGEST.fullmatch(entry["sha256"]):return "not_sent"
            seen.add(entry["id"]);metadata.append({key:entry[key] for key in ("filename","size","sha256")})
    except (ValueError,TypeError,KeyError):return "not_sent"
    if type(raw) is not bytes or not 1<=len(raw)<=ATTACHMENT_MIME_LIMIT or not _network_allowed(provider) or not attachment_send_capability():return "not_sent"
    answer=_rpc({"protocol":1,"op":"smtp_send_attachments","host":provider.host,"port":provider.port,"security":provider.security,"username":provider.username,"password":provider.password,"sender":provider.address,"to":to,"cc":cc,"bcc":bcc,"raw":base64.b64encode(raw).decode("ascii"),"raw_sha256":sha256(raw).hexdigest(),"attachments":metadata})
    if type(answer) is dict and set(answer)=={"ok","state"} and answer["ok"] is True and answer["state"] in ("accepted","not_sent","unknown"):return answer["state"]
    return "unknown"


def mailbox_key(provider):
    """Stable conservative private identity across sender aliases/revisions.

    Host and username casefold coalesces potentially equivalent IMAP aliases.
    Distinct operator DNS/login aliases cannot be inferred safely.
    """
    from hashlib import sha256
    return sha256(json.dumps([provider.host.lower().rstrip('.'),provider.port,provider.username.casefold()],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


class ProviderRegistry:
    def __init__(self,configuration="",*,allow_seen=False,allow_move=False):
        self._providers={}
        try:
            if type(configuration) is not str or len(configuration.encode("utf-8"))>65536:raise ValueError
            if configuration:
                rows=json.loads(configuration)
                if type(rows) is not list or len(rows)>50:raise ValueError
                for raw in rows:
                    provider=Provider.checked(raw,allow_seen=allow_seen,allow_move=allow_move)
                    if provider.key in self._providers:raise ValueError
                    self._providers[provider.key]=provider
                if allow_move:
                    groups={}
                    for provider in self._providers.values():groups.setdefault(mailbox_key(provider),[]).append(provider)
                    if any(any(p.move_write for p in group) and len({(p.tenant_id,p.company_id) for p in group})>1 for group in groups.values()):raise ValueError
        except (ValueError,TypeError,UnicodeError):
            raise ValueError("Invalid operator mail provider configuration") from None
        self._lock=threading.Lock()
        self._checked={};self._last={};self._busy=set()

    def find(self,ctx,row):
        if not row or not row["active"]:return None
        provider=self._providers.get((str(ctx.tenant_id),str(ctx.company_id),str(row["id"]),row["revision"]))
        return provider if provider and provider.address==row["address"] else None

    def mailbox_aliases(self,provider):
        identity=mailbox_key(provider)
        return sorted((p for p in self._providers.values() if (p.tenant_id,p.company_id)==(provider.tenant_id,provider.company_id) and mailbox_key(p)==identity),key=lambda p:p.key)

    def status(self,ctx,row):
        provider=self.find(ctx,row)
        if provider is None:return "not_connected"
        with self._lock:
            return "authenticated" if self._checked.get(provider.key,0)>time.monotonic() else "configured"

    def begin(self,provider):
        now=time.monotonic()
        with self._lock:
            if provider.key in self._busy or len(self._busy)>=4 or now<self._last.get(provider.key,-1e10)+COOLDOWN:
                return False
            self._busy.add(provider.key);self._last[provider.key]=now;self._checked.pop(provider.key,None)
            return True

    def finish(self,provider,authenticated):
        with self._lock:
            self._busy.discard(provider.key)
            if authenticated:self._checked[provider.key]=time.monotonic()+TTL
            else:self._checked.pop(provider.key,None)

    def begin_send(self,provider):
        with self._lock:
            if provider.key in self._busy or len(self._busy)>=4 or self._checked.get(provider.key,0)<=time.monotonic():
                return False
            self._busy.add(provider.key)
            return True

    def finish_send(self,provider,state):
        with self._lock:
            self._busy.discard(provider.key)
            if state!="accepted":self._checked.pop(provider.key,None)
