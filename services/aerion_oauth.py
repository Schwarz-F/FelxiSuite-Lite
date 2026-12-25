"""Registrierte Desktop-OAuth-Anwendungen; keine Upstream-Client-ID und keine Fremdprofile."""
from __future__ import annotations
import json
import threading
from services import aerion_mail as mail
from services import aerion_local as local

MS_SCOPES=["https://outlook.office.com/IMAP.AccessAsUser.All","https://outlook.office.com/SMTP.Send"]
GOOGLE_SCOPES=["openid","https://www.googleapis.com/auth/userinfo.email","https://mail.google.com/"]
LOCK=threading.RLock()

def validate(a):
    p=a.get("oauth_provider")
    if p not in ("google","microsoft") or not a.get("oauth_client_id"):
        raise mail.MailError("invalid_account","Eigene registrierte OAuth-Client-ID erforderlich.")
    allowed={"google":({"imap.gmail.com"},{"smtp.gmail.com"}),"microsoft":({"outlook.office365.com","outlook.office.com"},{"smtp.office365.com","smtp-mail.outlook.com"})}[p]
    if a["imap_host"].lower() not in allowed[0] or a["smtp_host"].lower() not in allowed[1]:
        raise mail.MailError("invalid_account","OAuth-Token dürfen nur an die offiziellen Mailserver des Anbieters übertragen werden.")
    if any(a[k].casefold()!=a["address"].casefold() for k in ("username","smtp_username")):
        raise mail.MailError("invalid_account","OAuth-Anmeldung erfordert die genaue E-Mail-Adresse als Benutzername; keine gemeinsame Mailbox/Alias.")

def _ms(a,cache):
    import msal
    c=msal.SerializableTokenCache()
    if cache:c.deserialize(cache)
    return msal.PublicClientApplication(a["oauth_client_id"],authority="https://login.microsoftonline.com/common",token_cache=c,timeout=20),c

def authorize(a,client_secret):
    validate(a)
    try:
        if a["oauth_provider"]=="microsoft":
            app,cache=_ms(a,None)
            token=app.acquire_token_interactive(scopes=MS_SCOPES,login_hint=a["address"],prompt="select_account",timeout=180)
            claims=token.get("id_token_claims") or {}
            account=claims.get("preferred_username") or claims.get("email") or ""
            if not token.get("access_token") or account.casefold()!=a["address"].casefold():
                raise mail.MailError("oauth_identity","Microsoft-Anmeldung fehlgeschlagen oder anderes Konto gewählt.")
            state={"cache":cache.serialize()}
        else:
            from google_auth_oauthlib.flow import InstalledAppFlow
            from google.auth.transport.requests import AuthorizedSession
            if not client_secret:raise mail.MailError("invalid_account","Google-Desktop-Client-Secret fehlt.")
            flow=InstalledAppFlow.from_client_config({"installed":{"client_id":a["oauth_client_id"],"client_secret":client_secret,
              "auth_uri":"https://accounts.google.com/o/oauth2/v2/auth","token_uri":"https://oauth2.googleapis.com/token","redirect_uris":["http://127.0.0.1"]}},scopes=GOOGLE_SCOPES,autogenerate_code_verifier=True)
            creds=flow.run_local_server(host="127.0.0.1",port=0,timeout_seconds=180,authorization_prompt_message=None,
                success_message="Sortware-Anmeldung abgeschlossen. Dieses Browserfenster kann geschlossen werden.",login_hint=a["address"],prompt="consent")
            with AuthorizedSession(creds) as session:
                response=session.get("https://openidconnect.googleapis.com/v1/userinfo",timeout=20,allow_redirects=False)
                response.raise_for_status();info=response.json()
            if info.get("email","").casefold()!=a["address"].casefold() or info.get("email_verified") is not True or not creds.refresh_token:
                raise mail.MailError("oauth_identity","Google-Anmeldung fehlgeschlagen, anderes Konto gewählt oder kein Refresh-Token erhalten.")
            state={"credentials":json.loads(creds.to_json())}
        return state
    except mail.MailError:raise
    except ImportError as e:raise mail.MailError("oauth_dependency","OAuth-Bibliotheken fehlen. Projektabhängigkeiten installieren.") from e
    except Exception as e:raise mail.MailError("oauth_failed","Browser-Anmeldung nicht abgeschlossen. App-Registrierung und Berechtigungen prüfen.") from e

def token(s,a):
    validate(a)
    with LOCK:
        state=local.get(s,"oauth",a["key"],a["key"])
        if not state:raise mail.MailError("oauth_reauth","Konto muss erneut im Browser angemeldet werden.")
        try:
            if a["oauth_provider"]=="microsoft":
                app,cache=_ms(a,state["cache"])
                accounts=[x for x in app.get_accounts() if x.get("username","").casefold()==a["address"].casefold()]
                if len(accounts)!=1:raise mail.MailError("oauth_reauth","Microsoft-Konto erneut anmelden.")
                result=app.acquire_token_silent(MS_SCOPES,account=accounts[0])
                if not result or not result.get("access_token"):raise mail.MailError("oauth_reauth","Microsoft-Konto erneut anmelden.")
                if cache.has_state_changed:local.put(s,"oauth",a["key"],{"cache":cache.serialize()},a["key"])
                return result["access_token"]
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import Request
            creds=Credentials.from_authorized_user_info(state["credentials"],GOOGLE_SCOPES)
            if not creds.valid:
                creds.refresh(Request())
                local.put(s,"oauth",a["key"],{"credentials":json.loads(creds.to_json())},a["key"])
            return creds.token
        except mail.MailError:raise
        except Exception as e:raise mail.MailError("oauth_reauth","OAuth-Erneuerung fehlgeschlagen; Konto erneut anmelden.") from e

def save(s,values,ident,state):
    a=mail.normalized_account(s,values,ident)
    validate(a)
    old=mail.get_account(s,ident) if ident else None
    if ident and old is None:raise mail.MailError("scope")
    mail.protect_fachkonto(s,old,a)
    local.put(s,"oauth",a["key"],state,a["key"])
    try:
        with mail.db(s,write=True) as c:
            c.execute("INSERT INTO accounts VALUES (?,?,?) ON CONFLICT(scope,id) DO UPDATE SET config=excluded.config",(s.key,a["id"],json.dumps(a,ensure_ascii=False)))
            if old and mail.mailbox_identity(old)!=mail.mailbox_identity(a):
                c.execute("DELETE FROM links WHERE scope=? AND account=?",(s.key,a["id"]))
    except Exception:
        if not old or old["key"]!=a["key"]:local.delete(s,"oauth",a["key"])
        raise
    if old and old["key"]!=a["key"]:
        local.clear(s,old["key"])
        if old.get("oauth_provider"):local.delete(s,"oauth",old["key"])
        else:
            try:mail.rpc("secret.delete",account=mail.engine_account(old))
            except mail.MailError:pass
    return a
