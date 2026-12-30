"""Zentrale, widerrufbare, kurzlebige Pilot-Sitzungen. Keine Client-Secrets."""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
import secrets
from uuid import uuid4, UUID
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ConfigDict
from .db import lock_membership

router = APIRouter(prefix="/api/v1/auth")
bearer = HTTPBearer(auto_error=False)
ITERATIONS = 600000
# Vorgefertigter synthetischer Hash für unbekanntes Konto; keine tatsächlichen Zugangsdaten.
_DUMMY = "pbkdf2-sha256$600000$" + "00"*16 + "$" + "00"*32

def hash_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ValueError("Passwort benötigt 12 bis 1024 Zeichen.")
    salt = secrets.token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2-sha256${ITERATIONS}${salt.hex()}${digest.hex()}"

def verify_password(password, encoded):
    try:
        algorithm, it, salt, expected = encoded.split("$")
        n = int(it)
        if algorithm != "pbkdf2-sha256" or not 100000 <= n <= 2000000 or len(password) > 1024:
            return False
        return compare_digest(pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), n), bytes.fromhex(expected))
    except (ValueError, TypeError, AttributeError, UnicodeError):
        return False

def digest(token):
    return sha256(token.encode()).digest()

def normalize_username(username):
    return username.strip().casefold()

def denied():
    return HTTPException(401, "Anmeldung oder Sitzung ungültig.", headers={"WWW-Authenticate":"Bearer"})

def now():
    return datetime.now(timezone.utc)

def capabilities(role):
    return {
        "owner": frozenset({"*", "resource.read", "resource.write", "order_draft.read", "order_draft.write", "inventory.read", "inventory.write"}),
        "admin": frozenset({"*", "resource.read", "resource.write", "order_draft.read", "order_draft.write", "inventory.read", "inventory.write"}),
        "editor": frozenset({"resource.read", "resource.write", "order_draft.read", "order_draft.write","company_profile.read","dashboard.read","confirmed_order.read","payment_terms.read","cash_float_profiles.read","cash_shortcut_profiles.read","cash_cart_prepare.read","cash_cart_draft.read","cash_cart_draft.write","contract_drafts.read","contract_drafts.write","travel_drafts.read","travel_drafts.write","travel_provider_lists.read","creditor_invoice_drafts.read","creditor_invoice_drafts.write"}),
        "viewer": frozenset({"resource.read", "order_draft.read","company_profile.read","dashboard.read","confirmed_order.read","payment_terms.read","cash_float_profiles.read","cash_shortcut_profiles.read","contract_drafts.read","travel_drafts.read"}),
    }.get(role, frozenset())

@dataclass(frozen=True)
class AuthContext:
    user_id: str
    tenant_id: str
    company_id: str
    role: str
    permissions: frozenset[str]
    session_id: str

    def permits(self, permission):
        return "*" in self.permissions or permission in self.permissions

class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1,max_length=160)
    password: str = Field(min_length=1,max_length=1024,repr=False)

class Refresh(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str = Field(min_length=32,max_length=200,repr=False)

class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: UUID
    company_id: UUID

class UserView(BaseModel):
    id: UUID
    username: str
    display_name: str

class MembershipView(BaseModel):
    tenant_id: UUID
    tenant_name: str
    company_id: UUID
    company_name: str
    role: str

class SessionView(BaseModel):
    user: UserView
    memberships: list[MembershipView]
    tenant_id: UUID | None
    company_id: UUID | None
    role: str | None
    permissions: list[str]

class TokenResponse(SessionView):
    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    token_type: str
    expires_in: int

def _memberships(conn, user):
    rows = conn.execute("""SELECT m.tenant_id,t.name AS tenant_name,m.company_id,c.name AS company_name,m.role
        FROM memberships m JOIN tenants t ON t.id=m.tenant_id
        JOIN companies c ON c.tenant_id=m.tenant_id AND c.id=m.company_id
        WHERE m.user_id=%s ORDER BY t.name,c.name,m.company_id""", (user,)).fetchall()
    return [dict(row,tenant_id=str(row["tenant_id"]),company_id=str(row["company_id"])) for row in rows]

def _session(conn, token, *, lock=False):
    if not token or len(token)>200:
        raise denied()
    row=conn.execute("""SELECT s.*,u.username,u.display_name,u.enabled
        FROM auth_sessions s JOIN server_users u ON u.id=s.user_id
        WHERE s.access_digest=%s""" + (" FOR UPDATE OF s" if lock else ""), (digest(token),)).fetchone()
    if not row or not row["enabled"] or row["revoked_at"] or row["expires_at"]<=now() or row["access_expires_at"]<=now():
        raise denied()
    return row

def _scope(conn, row):
    tenant,company = row["tenant_id"],row["company_id"]
    if tenant is None:
        return None
    r=conn.execute("""SELECT role FROM memberships WHERE user_id=%s AND tenant_id=%s AND company_id=%s""",
                   (row["user_id"],tenant,company)).fetchone()
    return r["role"] if r else None

def _view(conn,row):
    role=_scope(conn,row)
    scope_valid=role is not None
    return {"user":{"id":str(row["user_id"]),"username":row["username"],"display_name":row["display_name"]},
            "memberships":_memberships(conn,row["user_id"]),
            "tenant_id":str(row["tenant_id"]) if scope_valid else None,
            "company_id":str(row["company_id"]) if scope_valid else None,
            "role":role,"permissions":sorted(capabilities(role))}

def _credential(credentials):
    if credentials is None or credentials.scheme.casefold()!="bearer":
        raise denied()
    return credentials.credentials

def require_context(request:Request, credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    with request.app.state.db.connection() as conn:
        row=_session(conn,_credential(credentials))
        role=_scope(conn,row)
        if role is None:
            raise HTTPException(403,"Kein berechtigter Firmenkontext.")
        return AuthContext(str(row["user_id"]),str(row["tenant_id"]),str(row["company_id"]),role,capabilities(role),str(row["id"]))

def _tokens(config, row=None):
    access=secrets.token_urlsafe(48); refresh=secrets.token_urlsafe(48)
    created=now()
    absolute=row["expires_at"] if row else created+timedelta(seconds=config.session_seconds)
    ax=min(absolute,created+timedelta(seconds=config.access_seconds))
    rx=min(absolute,created+timedelta(seconds=config.refresh_seconds))
    return access,refresh,absolute,ax,rx

def _result(conn,row,access,refresh):
    return dict(_view(conn,row),access_token=access,refresh_token=refresh,token_type="bearer",
                expires_in=max(0,int((row["access_expires_at"]-now()).total_seconds())))

def _rotate(conn, row, config, *, tenant=None, company=None, set_scope=False):
    a,r,_,ax,rx=_tokens(config,row)
    conn.execute("INSERT INTO used_refresh_tokens(digest,session_id) VALUES(%s,%s)",(row["refresh_digest"],row["id"]))
    tenant=tenant if set_scope else row["tenant_id"]
    company=company if set_scope else row["company_id"]
    conn.execute("""UPDATE auth_sessions SET access_digest=%s,refresh_digest=%s,access_expires_at=%s,
                 refresh_expires_at=%s,tenant_id=%s,company_id=%s WHERE id=%s""",
                 (digest(a),digest(r),ax,rx,tenant,company,row["id"]))
    updated=dict(row,access_expires_at=ax,tenant_id=tenant,company_id=company)
    return _result(conn,updated,a,r)

def _throttle(conn, key, config):
    # Atomar pro Schlüssel; Request-IP stammt vom Socket, nicht vom frei wählbaren Header.
    r=conn.execute("""INSERT INTO auth_attempts(key,window_start,attempts) VALUES(%s,now(),1)
        ON CONFLICT(key) DO UPDATE SET
          attempts=CASE WHEN auth_attempts.window_start <= now() - (%s * interval '1 second')
                        THEN 1 ELSE LEAST(auth_attempts.attempts+1,1000000) END,
          window_start=CASE WHEN auth_attempts.window_start <= now() - (%s * interval '1 second')
                        THEN now() ELSE auth_attempts.window_start END
        RETURNING attempts""",(digest(key),config.login_window_seconds,config.login_window_seconds)).fetchone()
    return r["attempts"]<=config.login_attempts

def _cleanup_attempts(conn, config):
    """Bounded cleanup that never deletes a concurrently renewed window."""
    cutoff=config.login_window_seconds*2
    conn.execute("""WITH expired AS (
        SELECT key FROM auth_attempts
        WHERE window_start < now() - (%s * interval '1 second')
        ORDER BY window_start,key LIMIT 128 FOR UPDATE SKIP LOCKED
    )
    DELETE FROM auth_attempts AS attempts USING expired
    WHERE attempts.key=expired.key
      AND attempts.window_start < now() - (%s * interval '1 second')
    """,(cutoff,cutoff))


@router.post("/login", response_model=TokenResponse)
def login(data:Login, request:Request):
    db=request.app.state.db
    config=db.config
    name=normalize_username(data.username)
    peer=request.client.host if request.client else "unknown"
    # Blockierte Peers dürfen keine beliebig vielen Username-Zeilen erzeugen.
    try:
        name.encode("utf-8")
    except UnicodeError:
        raise denied()
    with db.connection() as conn:
        allow_peer=_throttle(conn,"peer:"+peer,config)
        allow_user=_throttle(conn,"user:"+name,config) if allow_peer else False
        # Begrenzte Bereinigung abgelaufener Fenster. Lebensdauer mindestens zwei Fenster.
        _cleanup_attempts(conn,config)
    if not (allow_user and allow_peer):
        raise HTTPException(429,"Zu viele Anmeldeversuche.",headers={"Retry-After":str(config.login_window_seconds)})
    with db.connection() as conn:
        u=conn.execute("SELECT id,username,display_name,password_hash,enabled FROM server_users WHERE username=%s",(name,)).fetchone()
        if u:
            lock_membership(conn,u["id"])
            u=conn.execute("SELECT id,username,display_name,password_hash,enabled FROM server_users WHERE username=%s",(name,)).fetchone()
        valid=verify_password(data.password,u["password_hash"] if u else _DUMMY)
        if not (u and valid and u["enabled"]):
            raise denied()
        members=_memberships(conn,u["id"])
        if not members:
            raise HTTPException(403,"Kein freigegebenes Unternehmen.")
        tenant=members[0]["tenant_id"] if len(members)==1 else None
        company=members[0]["company_id"] if len(members)==1 else None
        a,r,absolute,ax,rx=_tokens(config)
        session_id=uuid4()
        row=conn.execute("""INSERT INTO auth_sessions(id,user_id,tenant_id,company_id,access_digest,refresh_digest,
                    expires_at,access_expires_at,refresh_expires_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    RETURNING *""",(session_id,u["id"],tenant,company,digest(a),digest(r),absolute,ax,rx)).fetchone()
        return _result(conn,dict(row,username=u["username"],display_name=u["display_name"]),a,r)

@router.post("/select", response_model=TokenResponse)
def select(data:Selection,request:Request,credentials: HTTPAuthorizationCredentials=Depends(bearer)):
    db=request.app.state.db
    with db.connection() as conn:
        row=_session(conn,_credential(credentials),lock=True)
        allowed=conn.execute("SELECT 1 FROM memberships WHERE user_id=%s AND tenant_id=%s AND company_id=%s",
                            (row["user_id"],data.tenant_id,data.company_id)).fetchone()
        if not allowed:
            raise HTTPException(403,"Firma nicht freigegeben.")
        return _rotate(conn,row,db.config,tenant=data.tenant_id,company=data.company_id,set_scope=True)

@router.post("/refresh", response_model=TokenResponse)
def refresh(data:Refresh,request:Request):
    db=request.app.state.db
    d=digest(data.refresh_token)
    result=None
    with db.connection() as conn:
        # Der Refresh-Token ist ein Einmalwert: Statusprüfung und Rotation atomar.
        row=conn.execute("""SELECT s.*,u.username,u.display_name,u.enabled FROM auth_sessions s
              JOIN server_users u ON u.id=s.user_id WHERE refresh_digest=%s FOR UPDATE OF s""",(d,)).fetchone()
        if row and row["enabled"] and not row["revoked_at"] and row["refresh_expires_at"]>now() and row["expires_at"]>now():
            result=_rotate(conn,row,db.config)
        else:
            replay=conn.execute("SELECT session_id FROM used_refresh_tokens WHERE digest=%s",(d,)).fetchone()
            if replay:
                conn.execute("UPDATE auth_sessions SET revoked_at=now() WHERE id=%s AND revoked_at IS NULL",(replay["session_id"],))
    # Replay-Widerruf vor dem HTTP-Fehler committen.
    if result is None:
        raise denied()
    return result

@router.get("/me", response_model=SessionView)
def me(request:Request,credentials:HTTPAuthorizationCredentials=Depends(bearer)):
    with request.app.state.db.connection() as conn:
        return _view(conn,_session(conn,_credential(credentials)))

@router.post("/logout",status_code=204)
def logout(request:Request,credentials:HTTPAuthorizationCredentials=Depends(bearer)):
    with request.app.state.db.connection() as conn:
        row=_session(conn,_credential(credentials),lock=True)
        conn.execute("UPDATE auth_sessions SET revoked_at=now() WHERE id=%s",(row["id"],))
    return Response(status_code=204)
