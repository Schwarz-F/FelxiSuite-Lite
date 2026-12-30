"""Hard isolation fence for the explicitly test-only issuance rehearsal."""
from uuid import UUID
import ipaddress,re,os


def validated_scopes(flag,scopes,dsn,*,prerequisites):
    if type(flag) is not bool or type(scopes) is not tuple:raise ValueError("Invalid invoice rehearsal configuration")
    if not flag:
        if scopes:raise ValueError("Disabled invoice rehearsal cannot have scope allowlist")
        return
    if not prerequisites or not 1<=len(scopes)<=20:raise ValueError("Explicit synthetic invoice rehearsal scopes and prerequisites required")
    for scope in scopes:
        if type(scope) is not tuple or len(scope)!=2 or any(type(v) is not str or str(UUID(v))!=v or UUID(v).version!=4 for v in scope):raise ValueError("Canonical synthetic scope UUIDv4 required")
    if len(set(scopes))!=len(scopes):raise ValueError("Duplicate invoice rehearsal scope")
    from psycopg.conninfo import conninfo_to_dict
    cfg=conninfo_to_dict(dsn)
    try:
        host=cfg["host"]
        if not ipaddress.ip_address(host).is_loopback or cfg.get("hostaddr") not in (None,host) or cfg.get("dbname")!="felxisuite_test" or cfg.get("service") or os.environ.get("PGSERVICE") or os.environ.get("PGHOSTADDR") not in (None,"",host) or not re.fullmatch(r"-csearch_path=pilot_smoke_[0-9a-f]{32}",cfg.get("options","")):raise ValueError
    except (ValueError,TypeError,KeyError):raise ValueError("Invoice rehearsal requires isolated loopback test database and generated schema") from None
