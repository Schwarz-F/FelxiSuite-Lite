"""Hard fence for the explicitly operator-installed synthetic role rehearsal."""
import ipaddress,os,re
from uuid import UUID


def validated_role_scope(flag,scopes,dsn):
    if type(flag) is not bool or type(scopes) is not tuple:raise ValueError("Invalid role rehearsal configuration")
    if not flag:
        if scopes:raise ValueError("Disabled role rehearsal cannot have a scope allowlist")
        return None
    if not 1<=len(scopes)<=20:raise ValueError("Explicit synthetic role scopes required")
    for scope in scopes:
        if type(scope) is not tuple or len(scope)!=2 or any(type(v) is not str or str(UUID(v))!=v or UUID(v).version!=4 for v in scope):raise ValueError("Canonical synthetic scope UUIDv4 required")
    if len(set(scopes))!=len(scopes):raise ValueError("Duplicate synthetic scope")
    from psycopg.conninfo import conninfo_to_dict
    cfg=conninfo_to_dict(dsn)
    try:
        host=cfg["host"]
        options=re.fullmatch(r"-csearch_path=(pilot_smoke_[0-9a-f]{32}) -c role=(test_role_mutation_[0-9a-f]{32})",cfg.get("options",""))
        if not ipaddress.ip_address(host).is_loopback or cfg.get("hostaddr") not in (None,host) or cfg.get("dbname")!="felxisuite_test" or cfg.get("service") or os.environ.get("PGSERVICE") or os.environ.get("PGHOSTADDR") not in (None,"",host) or not options:raise ValueError
        return options.groups()
    except (ValueError,TypeError,KeyError):raise ValueError("Role rehearsal requires generated synthetic schema and restricted test runtime role") from None
