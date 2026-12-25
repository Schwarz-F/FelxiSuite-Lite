"""Vertragsbezug als Herkunft im regulären Belegablauf."""
from copy import deepcopy
from pathlib import Path

from core import reisevertrag, storage
from core.doktypen import erstellbare_typen
from core.firmen_snapshot import beleg_profilname, firmenprofil_index
from services import vertragsakte


def dokumenttypen():
    """Die gleichen regulär anlegbaren Typen wie in „Neues Dokument“."""
    return ["Bestellung", *erstellbare_typen()]


def quelle(profil, art, ident, fassung=None, beleg=None, *, akte=None):
    if not profil or not ident:
        raise ValueError("Für dieses Dokument fehlt ein eindeutiger Unternehmens- oder Vertragsbezug.")
    link = {"art": art, "akte": str(ident), "firma": reisevertrag.firmen_id(profil)}
    if art == "dienst" and fassung:
        link.update(fassung=str(fassung.get("id") or ""), nummer=str(fassung.get("nummer") or ""))
        partner = deepcopy(fassung.get("empfaenger_daten") or {})
        partner.update(deepcopy(fassung.get("empfaenger_kontakt") or {}))
        partner.setdefault("name", fassung.get("werte", {}).get("auftraggeber") or "")
        partner.setdefault("email", fassung.get("empfaenger") or "")
    elif art == "dienst" and akte and akte.get("entwurf") and akte.get("stand") is not None:
        entwurf = akte["entwurf"]
        link.update(quelle="entwurf", entwurf_stand=akte["stand"])
        if akte.get("nummer"):
            link["nummer"] = str(akte["nummer"])
        partner = deepcopy(entwurf.get("empfaenger_daten") or {})
        partner.setdefault("name", entwurf.get("werte", {}).get("auftraggeber") or "")
        partner.setdefault("email", entwurf.get("empfaenger") or "")
        partner.update(deepcopy(entwurf.get("empfaenger_kontakt") or {}))
    elif art == "reise" and fassung:
        if str(fassung.get("beleg_id") or fassung.get("nummer") or "") != str(ident):
            raise ValueError("Die Reisefassung gehört nicht zur ausgewählten Akte.")
        link.update(fassung=str(fassung.get("pdf_sha256") or ""),
                    nummer=str(fassung.get("nummer") or ""))
        partner = deepcopy(fassung.get("kunde_snapshot") or {})
        partner.setdefault("name", fassung.get("kunde") or "")
        partner.setdefault("email", fassung.get("kunde_mail") or "")
    elif art == "beleg" and beleg and str(beleg.get("id")) == str(ident):
        link.update(fassung=str(ident), nummer=str(beleg.get("rechnungsnummer") or ""))
        partner = deepcopy(beleg.get("empfaenger") or {})
    else:
        raise ValueError("Für den ausgewählten Vertrag ist kein verwendbarer Stand verfügbar.")
    if link.get("quelle") != "entwurf" and not link.get("fassung"):
        raise ValueError("Die ausgewählte Vertragsfassung ist nicht verfügbar.")
    # Die Quelle belegt die Herkunft des neuen Vorgangs, nicht dessen
    # Vertragspartner. Ein leerer Empfänger bleibt ein normales Formular.
    return link, partner if str(partner.get("name") or "").strip() else {}


def vorbereiten(profil, art, ident, typ, fassung=None, beleg=None, *, akte=None):
    if typ not in dokumenttypen():
        raise ValueError("Dieser Dokumenttyp ist nicht regulär anlegbar.")
    link, partner = quelle(profil, art, ident, fassung, beleg, akte=akte)
    kontext = {"profilpfad": Path(storage.data_dir()).resolve(), "typ": typ,
               "link": link}
    return kontext, {"empfaenger": deepcopy(partner)} if partner else {}


def _profil(link, record):
    profile = storage.load_profiles()
    firma = beleg_profilname(record, firmenprofil_index(profile))
    profil = next((p for p in profile if p["profil_name"] == firma), None)
    if not profil or reisevertrag.firmen_id(profil) != link["firma"]:
        raise ValueError("Folgedokument und Vertrag müssen zum selben Unternehmen gehören.")
    return profil


def _quelle_vorhanden(link, profil, app):
    ident, art = link["akte"], link["art"]
    if art == "dienst":
        akte = vertragsakte.akten(profil).get(ident, {})
        if link.get("quelle") == "entwurf":
            return akte.get("stand") == link.get("entwurf_stand") and bool(akte.get("entwurf"))
        return any(f.get("id") == link["fassung"] for f in akte.get("fassungen", []))
    if art == "reise":
        return any(f.get("pdf_sha256") == link["fassung"]
                   for f in vertragsakte.reiseakten(profil).get(ident, []))
    if art == "beleg":
        from core.vertragstypen import vertragsart_fuer_beleg
        return any(str(r.get("id")) == link["fassung"] == ident
                   and vertragsart_fuer_beleg(r)
                   and beleg_profilname(r, firmenprofil_index(storage.load_profiles())) == profil["profil_name"]
                   for r in app.belege_records)
    return False


def folgelink_anwenden(kontext, record, app):
    if not kontext:
        return
    session = getattr(app, "session", None)
    if session is not None and (not session.darf("tab_vertraege") or
                                not session.darf_aktion("auftraege.neues_dokument")):
        raise ValueError("Das Recht zum Anlegen des ausgewählten Dokuments fehlt.")
    if Path(storage.data_dir()).resolve() != kontext["profilpfad"]:
        raise ValueError("Das Datenprofil hat sich geändert. Bitte den Vorgang neu öffnen.")
    typ = record.get("typ")
    if typ not in dokumenttypen() or (typ == "Bestellung") != (kontext["typ"] == "Bestellung"):
        raise ValueError("Dieser Dokumenttyp passt nicht zur geöffneten Neuanlage.")
    link = kontext["link"]
    profil = _profil(link, record)
    if not _quelle_vorhanden(link, profil, app):
        raise ValueError("Der ausgewählte Vertrag ist nicht mehr verfügbar oder wurde geändert. "
                         "Bitte markieren Sie ihn erneut und öffnen Sie das Dokument neu.")
    record["unternehmen_profil"] = profil["profil_name"]
    record["vertragsbezug"] = dict(link)
    if kontext.get("anzeige_vertragsnummer"):
        record["vertragsbezug"]["vertragsnummer"] = str(kontext["anzeige_vertragsnummer"])


def bestehender_folgelink_anwenden(original, record, app):
    link = (original or {}).get("vertragsbezug")
    # Aus einem bereits verknüpften Auftrag generierte Automatik-Belege
    # behalten ihre Auftragsnummer, sind aber keine direkten Vertragsfolgen.
    if not link or record.get("typ") != original.get("typ"):
        return
    _profil(link, record)
    record["vertragsbezug"] = dict(link)


def folgedokumente(profil, art, ident, belege):
    index = firmenprofil_index(storage.load_profiles())
    firma = reisevertrag.firmen_id(profil)
    return [r for r in belege if (r.get("vertragsbezug") or {}).get("akte") == str(ident)
            and r["vertragsbezug"].get("art") == art and r["vertragsbezug"].get("firma") == firma
            and beleg_profilname(r, index) == profil["profil_name"]]

