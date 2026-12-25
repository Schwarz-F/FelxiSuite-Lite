"""Nur explizite Admin-Initialisierung, Bootstrap und Loopback-Pilot."""
import argparse
import getpass
import os
import ipaddress
import ssl
from uuid import uuid4, UUID
from .config import Config
from .db import Database,lock_membership
from .auth import hash_password,normalize_username

def bootstrap(db,tenant,company,username,display_name,password):
    username=normalize_username(username)
    if not all(1<=len(s.strip())<=160 for s in (tenant,company,username,display_name)):
        raise ValueError("Namen müssen zwischen 1 und 160 Zeichen haben.")
    digest=hash_password(password)
    t,c,u=uuid4(),uuid4(),uuid4()
    with db.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(19052245)")
        if conn.execute("SELECT 1 FROM server_users LIMIT 1").fetchone() or conn.execute("SELECT 1 FROM tenants LIMIT 1").fetchone():
            raise ValueError("Bootstrap ist nur für eine vollständig leere Serverdatenbank vorgesehen.")
        conn.execute("INSERT INTO tenants(id,name) VALUES(%s,%s)",(t,tenant))
        conn.execute("INSERT INTO companies(id,tenant_id,name) VALUES(%s,%s,%s)",(c,t,company))
        conn.execute("INSERT INTO server_users(id,username,display_name,password_hash) VALUES(%s,%s,%s,%s)",
                     (u,username,display_name,digest))
        conn.execute("INSERT INTO memberships(user_id,tenant_id,company_id,role) VALUES(%s,%s,%s,'owner')",(u,t,c))
    return str(t),str(c),str(u)

def add_user(db, tenant, company, username, display_name, password, role):
    username=normalize_username(username)
    if not all(1<=len(s.strip())<=160 for s in (username,display_name)):
        raise ValueError("Ungültiger Benutzername oder Anzeigename.")
    user_id=uuid4()
    pw_hash=hash_password(password)
    with db.connection() as conn:
        if not conn.execute("SELECT 1 FROM companies WHERE tenant_id=%s AND id=%s",(tenant,company)).fetchone():
            raise ValueError("Unternehmen nicht vorhanden.")
        conn.execute("INSERT INTO server_users(id,username,display_name,password_hash) VALUES(%s,%s,%s,%s)",
                     (user_id,username,display_name,pw_hash))
        conn.execute("INSERT INTO memberships(user_id,tenant_id,company_id,role) VALUES(%s,%s,%s,%s)",
                     (user_id,tenant,company,role))
    return str(user_id)

def membership(db, tenant, company, username, role=None):
    with db.connection() as conn:
        user=conn.execute("SELECT id FROM server_users WHERE username=%s",
                          (normalize_username(username),)).fetchone()
        if user is None:
            raise ValueError("Benutzer nicht vorhanden.")
        # Alle unterstützten Membership-Mutationen teilen diese Reihenfolge:
        # erst exklusive Membership-Sperre, erst dann Session-Locks.
        lock_membership(conn,user["id"],exclusive=True)
        if not conn.execute("SELECT 1 FROM companies WHERE tenant_id=%s AND id=%s",(tenant,company)).fetchone():
            raise ValueError("Unternehmen nicht vorhanden.")
        if role is None:
            conn.execute("DELETE FROM memberships WHERE user_id=%s AND tenant_id=%s AND company_id=%s",
                         (user["id"],tenant,company))
        else:
            conn.execute("""INSERT INTO memberships(user_id,tenant_id,company_id,role) VALUES(%s,%s,%s,%s)
                         ON CONFLICT(user_id,company_id) DO UPDATE SET role=EXCLUDED.role""",
                         (user["id"],tenant,company,role))
        # Jede Änderung des Berechtigungsumfangs beendet vorhandene Sessions.
        conn.execute("UPDATE auth_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL",(user["id"],))

def add_company(db, tenant_name, company_name, tenant_id=None):
    names=(company_name,) if tenant_id else (tenant_name,company_name)
    if not all(1<=len(n.strip())<=160 for n in names):
        raise ValueError("Ungültige Namen.")
    tenant=tenant_id or uuid4()
    company=uuid4()
    with db.connection() as conn:
        if tenant_id is None:
            conn.execute("INSERT INTO tenants(id,name) VALUES(%s,%s)",(tenant,tenant_name))
        elif not conn.execute("SELECT 1 FROM tenants WHERE id=%s",(tenant,)).fetchone():
            raise ValueError("Mandant nicht vorhanden.")
        conn.execute("INSERT INTO companies(id,tenant_id,name) VALUES(%s,%s,%s)",(company,tenant,company_name))
    return str(tenant),str(company)

def _ask_password():
    password=os.environ.pop("SORTWARE_BOOTSTRAP_PASSWORD",None)
    if password is None:
        password=getpass.getpass("Initialpasswort: ")
    return password

def validate_bind(host, cert=None, key=None):
    """Loopback HTTP oder explizit gewähltes privates TLS-Interface."""
    try:
        addr=ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("Host muss eine konkrete IP-Adresse sein.") from None
    private_networks=tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","fc00::/7"))
    if addr.is_unspecified or addr.is_multicast or not (addr.is_loopback or any(addr in n for n in private_networks)):
        raise ValueError("Nur Loopback bzw. RFC1918/ULA-Adressbereich im Pilotbetrieb zulässig.")
    if bool(cert)!=bool(key) or (not addr.is_loopback and not (cert and key)):
        raise ValueError("Nicht-Loopback benötigt ein TLS-Zertifikat und einen TLS-Schlüssel.")
    if cert:
        try:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version=ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(cert,key,password=lambda: "")
        except (OSError,ValueError,ssl.SSLError):
            raise ValueError("TLS-Zertifikat oder Schlüssel konnte nicht geladen werden.") from None
    return str(addr)

def main(argv=None):
    p=argparse.ArgumentParser(description="Sortware Server Pilot (nur lokal erreichbar)")
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("init")
    b=sub.add_parser("bootstrap")
    for x in ("tenant","company","username","display-name"):
        b.add_argument("--"+x,required=True)
    for action in ("add-user","grant","revoke"):
        m=sub.add_parser(action)
        m.add_argument("--tenant-id",type=UUID,required=True)
        m.add_argument("--company-id",type=UUID,required=True)
        m.add_argument("--username",required=True)
        if action!="revoke":
            m.add_argument("--role",choices=("owner","admin","editor","viewer"),required=True)
        if action=="add-user":
            m.add_argument("--display-name",required=True)
    ac=sub.add_parser("add-company")
    ac.add_argument("--tenant-id",type=UUID,required=True)
    ac.add_argument("--company",required=True)
    at=sub.add_parser("add-tenant")
    at.add_argument("--tenant",required=True)
    at.add_argument("--company",required=True)
    sub.add_parser("scopes")
    gr=sub.add_parser("grant-runtime")
    gr.add_argument("--role",required=True)
    s=sub.add_parser("serve")
    s.add_argument("--port",type=int,default=58080)
    s.add_argument("--host",default="127.0.0.1")
    s.add_argument("--tls-cert")
    s.add_argument("--tls-key")
    s.add_argument("--require-runtime-role",action="store_true")
    a=p.parse_args(argv)
    if a.cmd=="serve":
        try:
            a.host=validate_bind(a.host,a.tls_cert,a.tls_key)
            if not 1024<=a.port<=65535:
                raise ValueError("Ungültiger Pilot-Port.")
        except ValueError as exc:
            p.error(str(exc))
    db=Database(Config.from_env())
    if a.cmd=="init":
        db.initialize()
        print("Pilot-Schema initialisiert.")
    elif a.cmd=="bootstrap":
        bootstrap(db,a.tenant,a.company,a.username,a.display_name,_ask_password())
        print("Erstkonto eingerichtet.")
    elif a.cmd=="add-user":
        add_user(db,a.tenant_id,a.company_id,a.username,a.display_name,_ask_password(),a.role)
        print("Benutzer eingerichtet.")
    elif a.cmd in ("grant","revoke"):
        membership(db,a.tenant_id,a.company_id,a.username,getattr(a,"role",None))
        print("Berechtigung aktualisiert; bestehende Sitzungen widerrufen.")
    elif a.cmd in ("add-company","add-tenant"):
        t,c=add_company(db,getattr(a,"tenant",None),a.company,getattr(a,"tenant_id",None))
        print(f"Mandant-ID: {t} Firmen-ID: {c}")
    elif a.cmd=="grant-runtime":
        db.grant_runtime(a.role)
        print("Eingeschränkte Laufzeitrolle berechtigt.")
    elif a.cmd=="scopes":
        with db.connection() as conn:
            for r in conn.execute("SELECT t.id AS tenant_id,t.name AS tenant,c.id AS company_id,c.name AS company FROM tenants t JOIN companies c ON t.id=c.tenant_id ORDER BY t.name,c.name"):
                print(f"{r['tenant_id']} {r['company_id']} {r['tenant']} / {r['company']}")
    else:
        import uvicorn
        from .app import create_app
        if a.require_runtime_role or not ipaddress.ip_address(a.host).is_loopback:
            db.assert_runtime_role()
        uvicorn.run(create_app(db.config),host=a.host,port=a.port,access_log=False,proxy_headers=False,
                    ssl_certfile=a.tls_cert,ssl_keyfile=a.tls_key,ssl_version=ssl.PROTOCOL_TLS_SERVER)

if __name__=="__main__":
    main()

