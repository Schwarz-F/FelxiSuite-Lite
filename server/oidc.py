"""Nicht freigeschaltetes OIDC-Prüffundament. Kein HTTP-Login/Token-Austausch."""
from dataclasses import dataclass, field
from base64 import urlsafe_b64decode, urlsafe_b64encode
import json
import re
import secrets
import threading
import time
from urllib.parse import urlsplit
from uuid import UUID
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.exceptions import InvalidSignature

class OIDCError(ValueError):
    """Generischer Fehler; Claims/Token/Providerantwort niemals echoen."""
    def __init__(self):
        super().__init__("Föderierte Identität konnte nicht bestätigt werden.")

def _issuer(value):
    if not isinstance(value,str) or not (1<=len(value)<=2048) or any(c.isspace() for c in value):
        raise OIDCError()
    try:
        p=urlsplit(value)
        if p.scheme!="https" or not p.hostname or p.username or p.password or p.query or p.fragment:
            raise OIDCError()
        # Invalid ports, malformed IPv6 etc. are rejected by urllib.
        _=p.port
        if "\\" in value or any(ord(c)<32 for c in value):
            raise OIDCError()
    except ValueError:
        raise OIDCError() from None
    return value

def _b64(value,limit):
    if not isinstance(value,str) or not (1<=len(value)<=limit) or not re.fullmatch(r"[A-Za-z0-9_-]+",value):
        raise OIDCError()
    try:
        raw=urlsafe_b64decode(value+"="*((-len(value))%4))
        if urlsafe_b64encode(raw).decode().rstrip("=")!=value:
            raise OIDCError()
        return raw
    except (ValueError,TypeError):
        raise OIDCError() from None

def _object(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise OIDCError()
        out[k]=v
    return out

def _json(raw):
    try:
        obj=json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                       parse_constant=lambda _: (_ for _ in ()).throw(OIDCError()))
        if type(obj) is not dict:
            raise OIDCError()
        return obj
    except (ValueError,UnicodeError,RecursionError):
        raise OIDCError() from None

@dataclass(frozen=True)
class OIDCConfig:
    enabled: bool=False
    issuer: str=""
    audience: str=""
    allowed_acr: frozenset[str]=field(default_factory=frozenset)
    required_amr: frozenset[str]=field(default_factory=lambda:frozenset({"mfa"}))
    clock_skew_seconds: int=30
    max_token_age_seconds: int=300
    max_auth_age_seconds: int=300

    def __post_init__(self):
        if not self.enabled:
            return
        object.__setattr__(self,'allowed_acr',frozenset(self.allowed_acr))
        object.__setattr__(self,'required_amr',frozenset(self.required_amr))
        _issuer(self.issuer)
        if not isinstance(self.audience,str) or not 1<=len(self.audience)<=512:
            raise OIDCError()
        if not self.allowed_acr or not self.required_amr or not all(isinstance(x,str) and x for x in (*self.allowed_acr,*self.required_amr)):
            raise OIDCError()
        if not (0<=self.clock_skew_seconds<=60 and 60<=self.max_token_age_seconds<=900 and 60<=self.max_auth_age_seconds<=3600):
            raise OIDCError()
        # Passwort allein oder leere AMR darf nicht als MFA-Konfiguration gelten.
        if self.required_amr <= {"pwd","password","none"}:
            raise OIDCError()

@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str

class ChallengeRegistry:
    """Nur synthetischer Einzelprozess-Prüfpfad; produktiv braucht man DB-gehaltene
    einmalige Attempt-/State-/Nonce-/PKCE-Bindung und Replay-Schutz über Worker."""
    def __init__(self, *, lifetime=300, capacity=1024, clock=time.monotonic):
        if not 30<=lifetime<=600 or not 1<=capacity<=10000:
            raise ValueError("Ungültiges Test-Challenge-Limit.")
        self._ttl=lifetime
        self._capacity=capacity
        self._clock=clock
        self._values={}
        self._lock=threading.Lock()

    def issue(self):
        with self._lock:
            t=self._clock()
            self._values={k:v for k,v in self._values.items() if v[1]>t}
            if len(self._values)>=self._capacity:
                raise OIDCError()
            ident,nonce=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
            self._values[ident]=(nonce,t+self._ttl)
            return ident,nonce

    def consume(self,ident,nonce):
        if not isinstance(ident,str) or not isinstance(nonce,str):
            raise OIDCError()
        with self._lock:
            row=self._values.get(ident)
            if not row or row[1]<=self._clock() or not secrets.compare_digest(row[0].encode(),nonce.encode()):
                raise OIDCError()
            self._values.pop(ident)

def _keys(jwks):
    # Nur explizit lokal konfigurierter Schlüsselbestand; niemals jku/x5u des JWT lesen.
    if not isinstance(jwks,dict) or not isinstance(jwks.get("keys"),list) or not 1<=len(jwks["keys"])<=32:
        raise OIDCError()
    result={}
    for k in jwks["keys"]:
        if not isinstance(k,dict):
            raise OIDCError()
        if k.get("kty")!="RSA" or k.get("alg","RS256")!="RS256" or k.get("use","sig")!="sig":
            raise OIDCError()
        if "key_ops" in k and k["key_ops"]!=["verify"]:
            raise OIDCError()
        kid=k.get("kid")
        if not isinstance(kid,str) or not 1<=len(kid)<=128 or kid in result:
            raise OIDCError()
        if any(x in k for x in ("d","p","q","dp","dq","qi","oth","jku","x5u")):
            raise OIDCError()
        modulus=int.from_bytes(_b64(k.get("n"),1024),"big")
        exponent=int.from_bytes(_b64(k.get("e"),16),"big")
        if not 2048<=modulus.bit_length()<=4096 or exponent<65537 or exponent>4294967295 or exponent%2!=1:
            raise OIDCError()
        try:
            result[kid]=rsa.RSAPublicNumbers(exponent,modulus).public_key()
        except ValueError:
            raise OIDCError() from None
    return result

class OIDCValidator:
    def __init__(self, config: OIDCConfig, jwks, *, challenges=None, clock=time.time):
        self.config=config
        self._keys=_keys(jwks) if config.enabled else {}
        self.challenges=challenges if challenges is not None else ChallengeRegistry()
        self._clock=clock

    def issue_challenge(self):
        if not self.config.enabled:
            raise OIDCError()
        return self.challenges.issue()

    def validate(self, token, *, challenge_id):
        """Validiert nur ID-Token eines späteren *autorisierten* Code-Exchanges.
        Dies ist keine Berechtigung, eine Sortware-Sitzung auszustellen."""
        c=self.config
        try:
            if not c.enabled or not isinstance(token,str) or len(token)>16384:
                raise OIDCError()
            parts=token.split(".")
            if len(parts)!=3:
                raise OIDCError()
            h,p,s=parts
            header=_json(_b64(h,2048)); claims=_json(_b64(p,12000))
            if header.get("alg")!="RS256" or type(header.get("kid")) is not str:
                raise OIDCError()
            if any(k in header for k in ("jku","jwk","x5u","x5c","crit","b64","cty")):
                raise OIDCError()
            if header.get("typ","JWT")!="JWT":
                raise OIDCError()
            key=self._keys.get(header["kid"])
            if key is None:
                raise OIDCError()
            key.verify(_b64(s,1024),(h+"."+p).encode("ascii"),padding.PKCS1v15(),hashes.SHA256())
            if claims.get("iss")!=c.issuer:
                raise OIDCError()
            subj=claims.get("sub")
            if type(subj) is not str or not 1<=len(subj)<=255 or any(ord(ch)<32 for ch in subj):
                raise OIDCError()
            aud=claims.get("aud")
            audiences=[aud] if type(aud) is str else aud
            if (type(audiences) is not list or not audiences or
                not all(type(a) is str for a in audiences) or len(set(audiences))!=len(audiences) or
                c.audience not in audiences):
                raise OIDCError()
            if (len(audiences)>1 or "azp" in claims) and claims.get("azp")!=c.audience:
                raise OIDCError()
            issued,expires=claims.get("iat"),claims.get("exp")
            nbf=claims.get("nbf",issued)
            if not all(type(v) is int for v in (issued,expires,nbf)):
                raise OIDCError()
            t=int(self._clock()); skew=c.clock_skew_seconds
            if (issued>t+skew or issued<t-c.max_token_age_seconds-skew or expires<=t-skew or
                expires<=issued or expires-issued>c.max_token_age_seconds+skew or nbf>t+skew or nbf>=expires):
                raise OIDCError()
            auth_time=claims.get("auth_time")
            if type(auth_time) is not int or auth_time>issued+skew or auth_time>t+skew or auth_time<t-c.max_auth_age_seconds-skew:
                raise OIDCError()
            # ACR muss exakt im vertrauenswürdigen Anbieterprofil freigegeben sein.
            acr=claims.get("acr"); amr=claims.get("amr")
            if type(acr) is not str or acr not in c.allowed_acr or type(amr) is not list or not all(type(x) is str for x in amr) or not c.required_amr.issubset(amr):
                raise OIDCError()
            nonce=claims.get("nonce")
            if not isinstance(nonce,str) or len(nonce)>128:
                raise OIDCError()
            self.challenges.consume(challenge_id,nonce)
            return Identity(c.issuer,subj)
        except (ValueError,TypeError,UnicodeError,InvalidSignature,OverflowError,RecursionError):
            raise OIDCError() from None

def provision_identity(conn, issuer, subject, user_id):
    """Nur Admin-DB-Transaktion; keine Auto-Provisionierung oder E-Mail-Suche."""
    issuer=_issuer(issuer)
    if type(subject) is not str or not 1<=len(subject)<=255 or any(ord(ch)<32 for ch in subject):
        raise OIDCError()
    user_id=UUID(str(user_id))
    if not conn.execute("SELECT id FROM server_users WHERE id=%s AND enabled",(user_id,)).fetchone():
        raise OIDCError()
    # Nie stillen Wechsel auf ein anderes Benutzerkonto zulassen.
    conn.execute("INSERT INTO federated_identities(issuer,subject,user_id) VALUES(%s,%s,%s)",(issuer,subject,user_id))

def resolve_identity(conn, identity):
    """Nur cryptographisch bestätigte Identity an den späteren Login-Service geben."""
    if not isinstance(identity,Identity):
        raise OIDCError()
    row=conn.execute("""SELECT f.user_id FROM federated_identities f JOIN server_users u ON u.id=f.user_id
                        WHERE f.issuer=%s AND f.subject=%s AND u.enabled""",
                     (identity.issuer,identity.subject)).fetchone()
    if not row:
        raise OIDCError()
    return str(row["user_id"])
