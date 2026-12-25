"""Vorgangsbezogene und ausdrücklich unverbindliche Reise-Rückmeldungen."""

import hashlib
import imaplib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from core import reisevertrag, storage
from core.firmen_snapshot import beleg_profilname, firmenprofil_index
from services.reiseplanung_postfach import _REF, _kopf, imap_reiseplanung


def _firma(profil):
    return reisevertrag.firmen_id(profil)


def _pfad(profil):
    ident = hashlib.sha256(str(profil.get("vorgangsablage_id") or _firma(profil)).encode("utf-8")).hexdigest()
    return Path(storage.data_dir()) / "kommunikation" / f"reise-{ident}.json"


def _konto(konfig):
    return (str(konfig.get("host") or "").lower().rstrip("."),
            int(konfig.get("port") or 993), str(konfig.get("benutzer") or "").casefold())


def _hash(*daten):
    return hashlib.sha256(json.dumps(daten, ensure_ascii=False).encode("utf-8")).hexdigest()


def message_key(message_id):
    ident=str(message_id or "").strip().strip("<>").strip()
    return _hash(ident) if ident else ""


def _reiseplanungen(profil, profile, *, geteilte_profile=()):
    index = firmenprofil_index(profile)
    eigen, gemeinsam = {}, set()
    for rec in storage.load_belege():
        if rec.get("typ") != "Reiseplanung" or not rec.get("id"):
            continue
        nr = str(rec.get("rechnungsnummer") or "").strip()
        if not re.fullmatch(_REF, nr):
            continue
        zuordnung = beleg_profilname(rec, index)
        if zuordnung == profil["profil_name"]:
            eigen.setdefault(nr.casefold(), []).append(
                {"id": str(rec["id"]), "nummer": nr,
                 "name": str((rec.get("empfaenger") or {}).get("name") or ""),
                 "adresse": str((rec.get("empfaenger") or {}).get("email") or "").strip().casefold()})
        elif zuordnung in geteilte_profile:
            gemeinsam.add(nr.casefold())
    return eigen, gemeinsam


def reiseplanungen(profil):
    planungen, _ = _reiseplanungen(profil, storage.load_profiles())
    return [p for nr in sorted(planungen) for p in planungen[nr]]


def eingang(profil):
    return storage.load_document(_pfad(profil), {})


def _sichtbar(eintrag, scope):
    # Legacy-Fachpost wurde ausdrücklich je Firma eingerichtet; native Konten
    # sind zusätzlich an die angemeldete Benutzeridentität gebunden.
    keys=eintrag.get("native_scope_keys")
    return keys is None or bool(scope and scope.key in keys)


def sichtbarer_eingang(profil, scope):
    if scope and (scope.firma!=profil.get("profil_name") or
                  Path(scope.data_dir).resolve()!=Path(storage.data_dir()).resolve()):
        return {}
    return {i:e for i,e in eingang(profil).items() if _sichtbar(e,scope)}


def abrufen(profil, *, suchnummer="", imap_factory=imaplib.IMAP4_SSL, transport=None, active=lambda: True, benachrichtigen=True):
    profilpfad = storage.data_dir()
    profile = storage.load_profiles()
    if not any(_firma(p) == _firma(profil) for p in profile):
        raise ValueError("Das ausgewählte Unternehmen ist im aktiven Datenprofil nicht vorhanden.")
    konfig = reisevertrag.postfach(profil)
    if not konfig:
        raise ValueError("Für dieses Unternehmen ist kein Postfach eingerichtet.")
    konto = _konto(konfig)
    geteilt = {p["profil_name"] for p in profile if _firma(p) != _firma(profil)
               and _konto(reisevertrag.postfach(p)) == konto}
    planungen, fremde_nummern = _reiseplanungen(profil, profile, geteilte_profile=geteilt)
    suchnummer = suchnummer.strip()
    if suchnummer and not re.fullmatch(_REF, suchnummer):
        raise ValueError("Bitte eine gültige Reiseplanungsnummer eingeben, z. B. RP-123.")

    def klassifizieren(roh):
        kopf = _kopf(roh, klaerung=True)
        if kopf is None:
            return None
        nummer, art, absender, message_id = kopf
        key = nummer.casefold()
        eigene = planungen.get(key, [])
        if key in fremde_nummern or (geteilt and not eigene):
            return None
        if suchnummer and key != suchnummer.casefold():
            return None
        passende = [p for p in eigene if p["adresse"] == absender.casefold()]
        if suchnummer:
            grund = "Manuelle Nummernsuche · Absender ungeprüft"
        elif art == "Rückfrage":
            grund = "Abweichender Betreff · Zuordnung prüfen"
        elif len(passende) == 1:
            grund = "Belegnummer und gespeicherte Empfängeradresse stimmen überein"
        elif len(passende) > 1:
            grund = "Mehrere passende Reiseplanungen"
        elif not eigene:
            grund = "Keine Reiseplanung mit dieser Nummer gefunden"
        elif not any(p["adresse"] for p in eigene):
            grund = "Keine Empfängeradresse am Beleg gespeichert"
        else:
            grund = "Absender weicht von der gespeicherten Empfängeradresse ab"
        beleg_id = passende[0]["id"] if not suchnummer and art != "Rückfrage" and len(passende) == 1 else None
        return nummer, art, absender, message_id, beleg_id, grund

    suche = f'"Reiseplanung {suchnummer}"' if suchnummer else '"Reiseplanung"'
    zeilen, begrenzt, uidvalidity, genutzte_konfig = (transport or imap_reiseplanung)(
        profil, suche, klassifizieren, imap_factory=imap_factory, uidvalidity_noetig=True)
    if not active() or genutzte_konfig != konfig or storage.data_dir() != profilpfad:
        raise RuntimeError("Das Datenprofil oder Postfach hat sich geändert.")
    vorschauen = {}
    with storage.transaction():
        if not active() or storage.data_dir() != profilpfad:
            raise RuntimeError("Das Datenprofil oder Postfach hat sich geändert.")
        pfad = _pfad(profil)
        daten = storage.load_document(pfad, {})
        geaendert = False
        for uid, (nummer, art, absender, message_id, beleg_id, grund), zeit, text in zeilen:
            # Eine nachrichtenbezogene Kennung überlebt die Änderung von IMAP-UIDs.
            # Ohne Message-ID gilt nur die Kombination aus Postfach, UIDVALIDITY und UID.
            ident = (_hash(konto, message_id, nummer.casefold(), art, absender.casefold())
                     if message_id else _hash(konto, uidvalidity, uid))
            if ident not in daten:
                daten[ident] = {"id": ident, "konto": _hash(konto), "uidvalidity": uidvalidity, "uid": uid,
                                "nummer": nummer, "art": art, "absender": absender,
                                "zeit": zeit.isoformat() if zeit else "", "grund": grund,
                                "beleg_id": beleg_id, "status": "automatisch" if beleg_id else "offen",
                                "hinweis": bool(benachrichtigen), "erfasst_am": datetime.now(timezone.utc).isoformat(),
                                "message_key": message_key(message_id)}
                geaendert = True
            elif beleg_id and daten[ident]["status"] == "offen":
                daten[ident].update(status="automatisch", beleg_id=beleg_id, grund=grund)
                geaendert = True
            if message_id and not daten[ident].get("message_key"):
                daten[ident]["message_key"]=message_key(message_id)
                geaendert=True
            vorschauen[ident] = text
        if geaendert:
            storage.save_document(pfad, daten)
    return vorschauen, begrenzt


def zuordnen(profil, nachricht, beleg_id, *, scope=None, erwartet=None):
    with storage.transaction():
        pfad = _pfad(profil)
        daten = storage.load_document(pfad, {})
        eintrag = daten.get(nachricht)
        if (not eintrag or not _sichtbar(eintrag,scope) or (scope and (scope.firma!=profil.get("profil_name")
                or Path(scope.data_dir).resolve()!=Path(storage.data_dir()).resolve()))):
            raise ValueError("Diese Rückmeldung ist im aktuellen Firmen-/Benutzerscope nicht verfügbar.")
        if erwartet is not None and any(eintrag.get(k)!=erwartet.get(k) for k in ("beleg_id","status","grund")):
            raise ValueError("Die Rückmeldung wurde inzwischen geändert. Bitte erneut auswählen.")
        if beleg_id is not None and not any(p["id"] == beleg_id for p in reiseplanungen(profil)):
            raise ValueError("Die Reiseplanung gehört nicht zum gewählten Unternehmen.")
        eintrag.update(beleg_id=beleg_id, status="manuell" if beleg_id else "offen",
                       grund=("Manuell zugeordnet · Absender ungeprüft" if beleg_id
                              else "Zuordnung manuell aufgehoben · Absender ungeprüft"))
        # Eine ausdrückliche Korrektur bleibt auch nach erneutem Abruf erhalten.
        if not beleg_id:
            eintrag["status"] = "offen_manuell"
        storage.save_document(pfad, daten)


def native_konto(account):
    """Dieselbe Postfach-Identität wie bisherige Fachpost, ohne Zugangsdaten."""
    return _konto({"host":account.get("imap_host"),"port":account.get("imap_port"),
                   "benutzer":account.get("username")})


def native_verbuchen(scope, account, validity, uid, raw, zeit, *, active=lambda: True,
                     shared_firms=(), benachrichtigen=True, folder="INBOX", header=None):
    """Gelesenen echten Roh-MIME-Eingang sicher klassifizieren; kein Vertragsabschluss."""
    from services import aerion_mail as mail
    if not active() or Path(storage.data_dir()).resolve()!=Path(scope.data_dir).resolve():
        raise mail.MailError("scope")
    if folder.upper()!="INBOX" or not validity or not uid or not isinstance(raw,bytes):
        return None
    if len(raw)>reisevertrag.MAX_MAIL_BYTES:return None
    if mail.get_account(scope,account["id"])!=account:raise mail.MailError("scope")
    profile=storage.load_profiles()
    profil=next((p for p in profile if p.get("profil_name")==scope.firma
                 and str(p.get("mail_scope_id") or reisevertrag.firmen_id(p))==scope.firma_id),None)
    if not profil:return None
    kopf=_kopf(raw,klaerung=True)
    if kopf is None:return None
    nummer,art,absender,message_id=kopf;key=nummer.casefold()
    konto=native_konto(account)
    geteilt=set(shared_firms)|{p["profil_name"] for p in profile if _firma(p)!=_firma(profil)
              and reisevertrag.postfach(p) and _konto(reisevertrag.postfach(p))==konto}
    eigene,fremde=_reiseplanungen(profil,profile,geteilte_profile=geteilt)
    if key in fremde or (geteilt and key not in eigene):return None
    planungen=eigene.get(key,[])
    passende=[p for p in planungen if p["adresse"]==absender.casefold()]
    if art=="Rückfrage":grund="Abweichender Betreff – Zuordnung prüfen"
    elif len(passende)==1:grund="Belegnummer und gespeicherte Empfängeradresse stimmen überein"
    elif len(passende)>1:grund="Mehrere passende Reiseplanungen"
    elif not planungen:grund="Keine Reiseplanung mit dieser Nummer gefunden"
    elif not any(p["adresse"] for p in planungen):grund="Keine Empfängeradresse am Beleg gespeichert"
    else:grund="Absender weicht von der gespeicherten Empfängeradresse ab"
    beleg_id=passende[0]["id"] if art!="Rückfrage" and len(passende)==1 else None
    ident=(_hash(konto,message_id,nummer.casefold(),art,absender.casefold()) if message_id
           else _hash(konto,validity,uid))
    with storage.transaction():
        if (not active() or Path(storage.data_dir()).resolve()!=Path(scope.data_dir).resolve()
                or mail.get_account(scope,account["id"])!=account):
            raise mail.MailError("scope")
        pfad=_pfad(profil);daten=storage.load_document(pfad,{})
        row=daten.get(ident)
        before=dict(row) if row is not None else None
        if row is None:
            row={"id":ident,"konto":_hash(konto),"uidvalidity":validity,"uid":uid,
                 "nummer":nummer,"art":art,"absender":absender,
                 "zeit":zeit.isoformat() if zeit else "", "grund":grund,"beleg_id":beleg_id,
                 "status":"automatisch" if beleg_id else "offen",
                 "hinweis":bool(benachrichtigen),"erfasst_am":datetime.now(timezone.utc).isoformat(),
                 "native_scope_keys":[scope.key],"message_key":message_key(message_id)}
            daten[ident]=row
        else:
            if row.get("native_scope_keys") is not None:
                row["native_scope_keys"]=sorted(set(row["native_scope_keys"])|{scope.key})
            # Ein erneutes Lesen darf niemals eine manuelle Korrektur zurücksetzen.
            if beleg_id and row.get("status")=="offen":
                row.update(status="automatisch",beleg_id=beleg_id,grund=grund)
            row.update(uidvalidity=validity,uid=uid)
            if message_id:row["message_key"]=message_key(message_id)
        if isinstance(header,dict) and row.get("native_scope_keys") is not None:
            row["native_header"]={
                "subject":str(header.get("subject") or ("Reiseplanung "+nummer+" – "+art))[:320],
                "from":str(header.get("from") or absender)[:500],
                "to":str(header.get("to") or account.get("address") or "")[:500],
                "date":str(header.get("date") or row["zeit"])[:100],
                "seen":bool(header.get("seen")),"flagged":bool(header.get("flagged")),
                "attach":bool(header.get("attach"))}
        if before is not None and before==row:return dict(row)
        storage.save_document(pfad,daten)
        return dict(row)
