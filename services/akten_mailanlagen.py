"""Interne Original-Mails an Akten, getrennt von unveränderlichen Ausgaben."""
from datetime import datetime, timezone
from pathlib import Path
from core import storage
from services import aerion_mail as mail
from services.dokument_anhaenge import ist_mailanlage, persistieren, _safe_path

def _pfad():
    return str(Path(storage.data_dir())/"interne_mailanlagen.json")

def berechtigt(app,scope,art,*,schreiben=False):
    if scope is None or mail.scope(app)!=scope or not mail.darf(app,"akt_mail_lesen"):return False
    s=getattr(app,"session",None)
    rechte=["tab_uebersicht"]
    if art in ("dienst","reise"):rechte.append("tab_vertraege")
    if schreiben:
        rechte.extend(("akt_kommunikation_zuordnen","akt_vertraege_entwurf" if art in ("dienst","reise") else "akt_auftraege_neu"))
    return s is None or all(s.darf(r) for r in rechte)

def _profil(scope):
    return next((p for p in storage.load_profiles() if p.get("profil_name")==scope.firma),None)

def ziel(app,scope,art,ident,*,schreiben=False):
    if not ident or not berechtigt(app,scope,art,schreiben=schreiben):return None
    if art=="beleg":
        fund=[r for r in storage.load_belege() if str(r.get("id"))==str(ident)]
        if len(fund)!=1 or mail.beleg_firma(fund[0])!=scope.firma:return None
        return fund[0]
    profil=_profil(scope)
    if not profil:return None
    from services import vertragsakte
    if art=="dienst":return vertragsakte.akten(profil).get(ident)
    if art=="reise":return vertragsakte.reiseakten(profil).get(ident)
    return None

def ziele(app,scope):
    result=[]
    if berechtigt(app,scope,"beleg",schreiben=True):
        records=storage.load_belege()
        from core.firmen_snapshot import beleg_profilname,firmenprofil_index
        index=firmenprofil_index(storage.load_profiles())
        from collections import Counter
        ids=Counter(str(r.get("id") or "") for r in records)
        for r in records:
            ident=str(r.get("id") or "")
            if not ident or ids[ident]!=1 or beleg_profilname(r,index)!=scope.firma:continue
            result.append({**r,"_mailakte_art":"beleg","_mailakte_id":ident})
    if berechtigt(app,scope,"dienst",schreiben=True) and (profil:=_profil(scope)):
        from services import vertragsakte
        for ident,akte in vertragsakte.akten(profil).items():
            stand=akte.get("entwurf") or (akte.get("fassungen") or [{}])[-1]
            result.append({"id":"mailakte:dienst:"+ident,"_mailakte_art":"dienst","_mailakte_id":ident,
                "rechnungsnummer":akte.get("nummer",""),"typ":akte.get("typ","Vertrag"),
                "name":(stand.get("werte") or {}).get("auftraggeber",""),
                "datum":stand.get("ausgegeben") or stand.get("erstellt_utc") or ((akte.get("verlauf") or [{}])[-1].get("zeit","")),
                "status":"entwurf" if akte.get("entwurf") else "Ausgegeben"})
        for ident,fassungen in vertragsakte.reiseakten(profil).items():
            if not fassungen:continue
            stand=fassungen[-1]
            result.append({"id":"mailakte:reise:"+ident,"_mailakte_art":"reise","_mailakte_id":ident,
              "rechnungsnummer":stand.get("nummer",""),"typ":"Reisevertrag","name":stand.get("kunde",""),
              "datum":stand.get("erstellt_utc") or stand.get("ausgegeben") or "",
              "status":vertragsakte.reise_status(stand)})
    return result

def _key(scope,art,ident):
    # Stable firm identity, data profile and record kind; not the personal inbox key.
    import hashlib,json
    return hashlib.sha256(json.dumps([scope.firma_id or scope.firma,art,str(ident)],ensure_ascii=False).encode()).hexdigest()

def anlagen(app,scope,art,ident):
    record=ziel(app,scope,art,ident)
    if record is None:return []
    bestehend=(record.get("anhaenge") or []) if isinstance(record,dict) else []
    mehr=storage.load_document(_pfad(),{}).get(_key(scope,art,ident),[])
    return [dict(e) for e in [*bestehend,*mehr] if ist_mailanlage(e)]

def anhaengen(app,scope,art,ident,entry):
    if not ist_mailanlage(entry):raise ValueError("Nur Original-E-Mails sind hier möglich.")
    gespeichert=None
    try:
        with storage.transaction():
            if ziel(app,scope,art,ident,schreiben=True) is None:
                raise ValueError("Vorgang nicht mehr verfügbar oder keine Berechtigung.")
            key=_key(scope,art,ident)
            daten=storage.load_document(_pfad(),{})
            ausgang=list(daten.get(key,[]))
            gespeichert=persistieren([entry],"mailakte-"+key)[0]
            gespeichert["zeit"]=datetime.now(timezone.utc).isoformat()
            gespeichert["bearbeiter"]=str(getattr(getattr(app,"session",None),"login","lokal"))
            daten[key]=[*ausgang,gespeichert]
            storage.save_document(_pfad(),daten)
        return gespeichert
    except Exception:
        if gespeichert is not None:
            try:_safe_path(gespeichert).unlink(missing_ok=True)
            except (OSError,ValueError):pass
        raise
