"""Client of the read-only company role-change preflight."""
from hashlib import sha256
import json
from uuid import uuid4

def allowed(client, session):
    if not session or not session.company_id or "membership_role_preflight" not in client.features:return False
    return any(m.get("tenant_id")==session.tenant_id and m.get("company_id")==session.company_id and m.get("role")=="owner" for m in session.memberships)

def preflight(client,session,row,desired):
    if not allowed(client,session) or row["id"]==session.user["id"] or not row["enabled"] or row["role"] not in ("admin","editor","viewer") or desired not in ("admin","editor","viewer") or desired==row["role"]:
        raise ValueError("Rollenpruefung nicht freigegeben.")
    payload={"target_id":row["id"],"expected_role":row["role"],"expected_enabled":row["enabled"],"desired_role":desired,"operation_id":str(uuid4())}
    expected={"tenant_id":session.tenant_id,"company_id":session.company_id,"actor_id":session.user["id"],**payload,"preview_only":True,"mutation_available":False,"sessions_revoked":False}
    expected["preview_sha256"]=sha256(json.dumps(expected,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
    result=client._request("POST","/company-users/role-preflight",session=session,payload=payload)
    if type(result) is not dict or set(result)!=set(expected) or any(type(result[k]) is not type(v) or result[k]!=v for k,v in expected.items()):raise ValueError("Rollenpruefung stimmt nicht mit Anfrage ueberein.")
    return result
