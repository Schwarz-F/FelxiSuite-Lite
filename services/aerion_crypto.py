"""PGP/S/MIME über Aerion; Schlüssel in verschlüsselter Sortware-Ablage."""
from __future__ import annotations
import base64
from services import aerion_mail as mail
from services import aerion_local as local

MODES=("pgp","smime")
def _account(s,ident):
    a=mail.get_account(s,ident)
    if a is None:raise mail.MailError("scope")
    return a
def keyid(a,mode):return mode+":"+a["key"]
def materials(s,a,mode):
    if mode not in MODES:raise mail.MailError("crypto_mode")
    state=local.get(s,"mail_crypto",keyid(a,mode),a["key"]) or {}
    return state.get("own",{}),state.get("peers",[])
def save_material(s,a,mode,material,own):
    current=_account(s,a["id"])
    if current["key"]!=a["key"]:raise mail.MailError("scope")
    original,peers=materials(s,current,mode)
    if own:
        if material["email"].casefold()!=a["address"].casefold() or not material.get("private"):raise mail.MailError("crypto_identity")
        original=material
    else:
        if material.get("private"):raise mail.MailError("crypto_identity")
        peers=[r for r in peers if r["email"].casefold()!=material["email"].casefold()]+[material]
    local.put(s,"mail_crypto",keyid(a,mode),{"own":original,"peers":peers},a["key"])
def clear_material(s,a,mode,email=None):
    original,peers=materials(s,a,mode)
    if email is None:original={}
    else:peers=[r for r in peers if r["email"].casefold()!=email.casefold()]
    local.put(s,"mail_crypto",keyid(a,mode),{"own":original,"peers":peers},a["key"])
def inspect(a,mode,raw,own,email="",password=""):
    if len(raw)>1024*1024:raise mail.MailError("message_too_large")
    return mail.rpc("crypto_import",account=mail.engine_account(a),crypto_mode=mode,crypto_own=own,crypto_email=email,password=password,raw=base64.b64encode(raw).decode())
def protect(s,ident,prepared,mode,sign,encrypt):
    a,_,_=mail.verify_prepared(s,ident,prepared);own,peers=materials(s,a,mode)
    if not own or (sign and not own.get("private")):raise mail.MailError("crypto_key","Zuerst eigenen passenden Schlüssel bzw. Zertifikat importieren.")
    if encrypt:
        available={r["email"].casefold() for r in peers+[own] if r.get("public")}
        if any(v.casefold() not in available for v in prepared["recipients"]):
            raise mail.MailError("crypto_key","Für mindestens einen Empfänger fehlt ein bestätigter öffentlicher Schlüssel bzw. ein Zertifikat.")
    result=mail.rpc("crypto_protect",account=mail.engine_account(a),crypto_mode=mode,crypto_sign=sign,crypto_encrypt=encrypt,
        crypto_key=own,crypto_peers=peers,raw=prepared["raw"],recipients=prepared["recipients"])
    raw=base64.b64decode(result["raw"],validate=True)
    parsed=mail.parse_message(result["raw"])
    if encrypt and not parsed["encrypted"]:raise mail.MailError("crypto_failed")
    return dict(prepared,raw=result["raw"],digest=mail._intent_digest(raw,prepared["recipients"],prepared["binding"]))
def open_message(s,ident,raw):
    from email.parser import BytesParser
    from email import policy
    original=mail.parse_message(raw)
    if not original.get("security_notice"):return original
    msg=BytesParser(policy=policy.default).parsebytes(base64.b64decode(raw))
    content_type=msg.get_content_type()
    protocol=str(msg.get_param("protocol") or "").lower()
    mode="pgp" if "pgp" in protocol or content_type=="multipart/encrypted" else "smime"
    a=_account(s,ident);own,peers=materials(s,a,mode)
    try:out=mail.rpc("crypto_open",account=mail.engine_account(a),crypto_mode=mode,crypto_key=own,crypto_peers=peers,raw=raw)
    except mail.MailError:return original
    if original["encrypted"] and not out.get("encrypted"):return original
    inner=mail.parse_message(out["raw"])
    # The outer transport identity and threading remain authoritative for reply.
    for field in ("from","to","cc","bcc","reply_to","date","message_id","references"):inner[field]=original[field]
    inner["subject"]=out.get("subject") or inner["subject"] or original["subject"]
    statuses={"signed":"Signatur geprüft; Absenderadresse stimmt überein.","signer_mismatch":"WARNUNG: Signaturschlüssel passt nicht zum Absender.",
         "invalid":"WARNUNG: Signatur ungültig.","unknown_key":"Signatur: unbekannter öffentlicher Schlüssel.","self_signed":"Selbstsigniertes Zertifikat; keine vertrauenswürdige Zertifikatskette.",
         "unknown_signer":"Signatur: Zertifikatskette nicht verifiziert.","expired_key":"Signaturschlüssel abgelaufen.","expired_cert":"Signaturzertifikat abgelaufen.","revoked_key":"Signaturschlüssel widerrufen."}
    status=out.get("signature") or ""
    inner["encrypted"]=original["encrypted"];inner["decrypted"]=bool(out.get("encrypted"));inner["crypto_mode"]=mode
    inner["security_notice"]=("Entschlüsselt. " if inner["decrypted"] else "")+statuses.get(status,"Keine verifizierte Signatur." if inner["decrypted"] else original["security_notice"])
    return inner
