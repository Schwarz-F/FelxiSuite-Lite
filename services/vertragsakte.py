"""Revisionsfeste Vertragsakten und lesender Zugriff auf Reise-Altbestand."""

import base64
import hashlib
import json
import uuid
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path

from core import reisevertrag, storage
from core.mailentwurf import adresse_pruefen
from integrations.reportlab_designer.vendor import vertrags_demo
from integrations.reportlab_designer.vendor.sortware_library import Bibliothek


MAX_PDF_BYTES = 20 * 1024 * 1024


def _jetzt():
    return datetime.now(timezone.utc).isoformat()


def _firma(profil):
    ident = reisevertrag.firmen_id(profil)
    if not any(reisevertrag.firmen_id(p) == ident for p in storage.load_profiles()):
        raise ValueError("Das Unternehmen ist im aktiven Datenprofil nicht vorhanden.")
    return ident


def _ablage_schluessel(profil):
    firma = _firma(profil)
    return hashlib.sha256(str(profil.get("vorgangsablage_id") or firma).encode("utf-8")).hexdigest()


def _pfad(profil):
    return Path(storage.data_dir()) / "vertraege" / f"{_ablage_schluessel(profil)}.json"


def akten(profil):
    return storage.load_document(_pfad(profil), {})


def reiseakten(profil):
    """Lesender Adapter. Bestehende Angebote, Codes und Nachweise bleiben Originale."""
    _firma(profil)
    gruppen = {}
    for fassung in reisevertrag.angebote(profil):
        referenz = fassung.get("beleg_id") or fassung.get("nummer")
        gruppen.setdefault(referenz, []).append(fassung)
    return {key: sorted(fassungen, key=lambda f: f.get("erstellt_utc", ""))
            for key, fassungen in gruppen.items()}


def reise_status(fassung):
    if fassung.get("annahme"):
        return "Angenommen"
    try:
        if datetime.fromisoformat(fassung["endet_utc"]) <= datetime.now(timezone.utc):
            return "Abgelaufen"
    except (KeyError, ValueError, TypeError):
        return "Ausgegeben"
    return "Annahme ausstehend"


def _firma_vorlagen(profil):
    return Bibliothek(Path(storage.data_dir()) / "vertraege" / _ablage_schluessel(profil) / "vorlagen")


def firmenbibliothek(profil):
    """Freigegebener Zugriff für die zentrale Designvorlagen-Ansicht."""
    return _firma_vorlagen(profil)


def _vertragsvorlage_fuer(profil, typ, *, anlegen=False, prototyp_uebernehmen=False):
    from integrations.reportlab_designer.contract_templates import (
        DIENST, dienst_prototyp_in_firmenvorlage, ist_unbearbeiteter_altstandard,
        zentrale_vertragsvorlage,
    )

    bibliothek = _firma_vorlagen(profil)
    varianten = [eintrag for eintrag in bibliothek.liste() if eintrag.get("dokumenttyp") == typ]
    zugeordnet = bibliothek.zuordnungen().get(typ + "\n")
    gesichtet = [bibliothek.hole(item["id"]) for item in varianten]
    explizit = next((doc for doc in gesichtet if doc["meta"]["id"] == zugeordnet), None)
    if explizit:
        return bibliothek, explizit
    firma = next((doc for doc in gesichtet if not ist_unbearbeiteter_altstandard(doc)), None)
    if firma:
        return bibliothek, firma
    if gesichtet:
        firma = gesichtet[0]
        meta = firma["meta"]
        basis = zentrale_vertragsvorlage(typ)
        spec = basis["spec"]
        if anlegen:
            neu = bibliothek.speichern(meta["id"], spec, erwartet=firma["revision"])
            return bibliothek, bibliothek.hole(neu["id"])
        return bibliothek, {**firma, "spec": spec, "basis_id": basis["meta"]["id"],
                            "basis_revision": basis["revision"]}

    if typ == DIENST and (anlegen or prototyp_uebernehmen):
        demo = Bibliothek(Path(storage.data_dir()) / "vertraege" / "prototyp" / "vorlagen")
        alt = next((v for v in demo.liste() if v.get("dokumenttyp") == typ), None)
        if alt:
            doc = demo.hole(alt["id"])
            if not ist_unbearbeiteter_altstandard(doc):
                spec = dienst_prototyp_in_firmenvorlage(doc["spec"])
                if not anlegen:
                    return bibliothek, {"revision": 0, "meta": {"id": None}, "spec": spec}
                meta = bibliothek.anlegen(spec["name"], dokumenttyp=typ, spec=spec)
                return bibliothek, bibliothek.hole(meta["id"])

    basis = zentrale_vertragsvorlage(typ)
    spec = basis["spec"]
    if anlegen:
        meta = bibliothek.anlegen(spec["name"], dokumenttyp=typ, spec=spec)
        return bibliothek, bibliothek.hole(meta["id"])
    return bibliothek, {"revision": 0, "meta": {"id": None}, "spec": spec,
                        "basis_id": basis["meta"]["id"], "basis_revision": basis["revision"]}


def vertragstyp_bibliothek_schluessel(vertragstyp):
    from core.vertragstypen import DIENSTLEISTUNGSVERTRAG
    if not vertragstyp or vertragstyp == DIENSTLEISTUNGSVERTRAG:
        return vertrags_demo.TYP
    return "vertrag.auftrag." + hashlib.sha256(vertragstyp.encode("utf-8")).hexdigest()


def vorlage_fuer(profil, *, anlegen=False, prototyp_uebernehmen=False, vertragstyp=None):
    """Use the firm/registered layout of this type, without rewriting legacy templates."""
    from core.vertragstypen import DIENSTLEISTUNGSVERTRAG, EIGENER_VERTRAG, vertragstyp_titel
    if not vertragstyp or vertragstyp == DIENSTLEISTUNGSVERTRAG:
        return _vertragsvorlage_fuer(profil, vertrags_demo.TYP, anlegen=anlegen,
                                   prototyp_uebernehmen=prototyp_uebernehmen)
    typ = vertragstyp_bibliothek_schluessel(vertragstyp)
    bibliothek = _firma_vorlagen(profil)
    document = bibliothek.vorlage_fuer(typ)
    if document is None:
        meta = next((eintrag for eintrag in bibliothek.liste() if eintrag.get("dokumenttyp") == typ), None)
        if meta:
            document = bibliothek.hole(meta["id"])
    if document:
        return bibliothek, document

    # A formerly registered ReportLab type may already have an assigned
    # layout in the regular document library. Read it, never repoint it.
    global_bibliothek = Bibliothek(Path(storage.data_dir()) / "vorlagen" / "reportlab_designer")
    zuordnungen = global_bibliothek.zuordnungen()
    namen = (str(profil.get("profil_name") or "").strip(), str(profil.get("name") or "").strip(), "")
    zuordnung = next((zuordnungen[vertragstyp + "\n" + name] for name in namen
                     if zuordnungen.get(vertragstyp + "\n" + name)), None)
    document = global_bibliothek.hole(zuordnung) if zuordnung else None
    if document:
        spec = document["spec"]
    else:
        from html import escape
        from integrations.reportlab_designer.contract_templates import zentrale_vertragsvorlage
        document = zentrale_vertragsvorlage(vertrags_demo.TYP)
        spec = deepcopy(document["spec"])
        titel = vertragstyp_titel(vertragstyp)
        for group in (spec, spec.get("meta") or {}):
            group["name"] = titel
            if "title" in group:
                group["title"] = titel
        headline = next((node for node in spec["story"] if node.get("type") == "heading"), None)
        if headline is not None:
            headline.setdefault("props", {})["text"] = (
                "{{custom.vertrag.titel}}" if vertragstyp == EIGENER_VERTRAG else escape(titel)
            )
    if anlegen:
        meta = bibliothek.anlegen(spec.get("name") or vertragstyp, dokumenttyp=typ, spec=spec)
        return bibliothek, bibliothek.hole(meta["id"])
    return bibliothek, {"revision": 0, "meta": {"id": None}, "spec": spec,
                        "basis_id": document["meta"]["id"], "basis_revision": document["revision"]}


def reisevorlage_fuer(profil, *, anlegen=False):
    from integrations.reportlab_designer.contract_templates import REISE
    return _vertragsvorlage_fuer(profil, REISE, anlegen=anlegen)


def _empfaenger_anschrift(daten, name):
    """Speichert nur die für den Fensterbriefkopf benötigten Adressdaten."""
    if not isinstance(daten, dict) or not name or str(daten.get("name") or "").strip() != name:
        return None
    zeilen = daten.get("adresse_zeilen") or []
    if not isinstance(zeilen, (list, tuple)):
        zeilen = []
    zeilen = [" ".join(str(wert).split())[:160] for wert in zeilen[:6] if str(wert or "").strip()]
    if not zeilen:
        return None
    return {"name": name, "adresse_zeilen": zeilen}


def _empfaenger_dokumentkontakt(daten):
    """Eigens gespeicherte Folgedaten, nicht Teil des Adress-/PDF-Snapshots."""
    if not isinstance(daten, dict):
        return {}
    return {key: daten[key].strip()[:254] for key in ("kundennr", "objekt_id", "telefon")
            if isinstance(daten.get(key), str) and daten[key].strip()}


def vertrag_editor_bindestand(werte, empfaenger=None, *, angaben=None):
    """Fingerprint the live values frozen by a manually edited bound field."""
    felder = {key: str(werte.get(key) or "").strip() for key, *_ in vertrags_demo.FELDER}
    if "titel" in werte:
        felder["titel"] = vertrags_demo.vertragstitel_pruefen(werte["titel"])
    anschrift = _empfaenger_anschrift(empfaenger, felder["auftraggeber"])
    payload = {"werte": felder, "empfaenger": anschrift or {}}
    if angaben:
        from core.vertragsangaben import bereinigen
        if daten := bereinigen(angaben):
            payload["angaben"] = daten
    return _dokumentstand(payload)


def _pruefe_dokument_bindestand(spec, werte, empfaenger=None, *, angaben=None):
    stand = (spec or {}).get("_vertrag_editor_bindestand")
    if stand is not None and stand != vertrag_editor_bindestand(werte, empfaenger, angaben=angaben):
        raise ValueError("Vertragsdaten oder Anschrift haben sich geändert. Bitte das Dokumentlayout "
                         "erneut öffnen, die manuell bearbeiteten Werte prüfen und speichern.")


def entwurf_speichern(profil, werte, empfaenger, bearbeiter, *, ident=None, erwartet=None,
                     ausgabe=None, empfaenger_daten=None, dokument_spec=None, klauseln=None,
                     vertragstyp=None, empfaenger_kontakt=None, angaben=None, mailanhaenge=None):
    """Unvollständige Entwürfe dürfen gespeichert werden."""
    from services import vertragsklauseln
    from core.vertragstypen import EIGENER_VERTRAG
    from core.vertragsangaben import bereinigen
    if angaben is not None:
        angaben = bereinigen(angaben)
    if klauseln is not None:
        klauseln = vertragsklauseln.pruefen(klauseln)
    if ausgabe is not None:
        if not isinstance(ausgabe, dict):
            raise ValueError("Das Ausgabeformat muss aus der Auswahlliste stammen.")
        if ausgabe.get("format_spec"):
            from integrations.reportlab_designer.vendor.output_formats import validate_format
            ausgabe = {**ausgabe, "format_spec": validate_format(ausgabe["format_spec"])}
    if dokument_spec is not None and dokument_spec != {}:
        from integrations.reportlab_designer.vendor.sortware_library import spec_pruefen
        dokument_spec = vertragsklauseln.entfernen(spec_pruefen(dokument_spec))
    pfad = _pfad(profil)
    nummer = str(werte.get("nummer") or "").strip()
    if not nummer or len(nummer) > 160:
        raise ValueError("Bitte eine Vertragsnummer bis 160 Zeichen eingeben.")
    empfaenger = adresse_pruefen(empfaenger)
    felder = {key: str(werte.get(key) or "").strip() for key, *_ in vertrags_demo.FELDER}
    with storage.transaction():
        daten = storage.load_document(pfad, {})
        if ident:
            akte = daten.get(ident)
            if not akte or akte["stand"] != erwartet:
                raise ValueError("Die Vertragsakte wurde zwischenzeitlich geändert. Bitte neu öffnen.")
            if vertragstyp is not None and vertragstyp != akte.get("typ", "Dienstleistungsvertrag"):
                raise ValueError("Die Vertragsart bleibt bei einer bestehenden Akte unverändert.")
            if akte["nummer"] != nummer:
                raise ValueError("Die Nummer einer bestehenden Akte bleibt erhalten.")
            if (akte.get("entwurf") or {}).get("nachtrag"):
                raise ValueError("Für diese Akte besteht bereits ein Nachtragsentwurf.")
        else:
            from core.vertragstypen import DIENSTLEISTUNGSVERTRAG, vertragstyp_erlaubt
            if vertragstyp is None:
                vertragstyp = DIENSTLEISTUNGSVERTRAG  # compatibility with old callers
            elif not vertragstyp_erlaubt(vertragstyp):
                raise ValueError("Diese Vertragsart ist nicht zur Neuanlage freigegeben.")
            if any(a["nummer"].casefold() == nummer.casefold() for a in daten.values()):
                raise ValueError("Diese Vertragsnummer ist für das Unternehmen bereits vergeben.")
            ident = uuid.uuid4().hex
            akte = {"id": ident, "firma": _firma(profil), "typ": vertragstyp,
                    "nummer": nummer, "stand": 0, "fassungen": [], "verlauf": []}
            daten[ident] = akte
        letzter_stand = akte.get("entwurf") or next(
            (fassung for fassung in reversed(akte["fassungen"]) if not fassung.get("nachtrag")), {})
        if akte.get("typ") == EIGENER_VERTRAG:
            felder["titel"] = vertrags_demo.vertragstitel_pruefen(
                werte.get("titel", (letzter_stand.get("werte") or {}).get("titel"))
            )
        anschrift = letzter_stand.get("empfaenger_daten") if empfaenger_daten is None else empfaenger_daten
        akte["entwurf"] = {"werte": felder, "empfaenger": empfaenger, "bearbeiter": bearbeiter,
                           "empfaenger_daten": _empfaenger_anschrift(anschrift, felder["auftraggeber"]),
                           "ausgabe": deepcopy(letzter_stand.get("ausgabe") if ausgabe is None else ausgabe),
                           "klauseln": deepcopy(letzter_stand.get("klauseln") or []) if klauseln is None else klauseln}
        angaben_stand = letzter_stand.get("angaben") if angaben is None else angaben
        if angaben_stand:
            akte["entwurf"]["angaben"] = deepcopy(angaben_stand)
        kontakt = empfaenger_kontakt
        if kontakt is None and (letzter_stand.get("werte") or {}).get("auftraggeber") == felder["auftraggeber"]:
            kontakt = letzter_stand.get("empfaenger_kontakt")
        kontakt = _empfaenger_dokumentkontakt(kontakt)
        if kontakt and felder["auftraggeber"]:
            akte["entwurf"]["empfaenger_kontakt"] = kontakt
        layout = letzter_stand.get("dokument_spec") if dokument_spec is None else dokument_spec
        if layout:
            _pruefe_dokument_bindestand(layout, felder, akte["entwurf"]["empfaenger_daten"],
                                        angaben=akte["entwurf"].get("angaben"))
            akte["entwurf"]["dokument_spec"] = deepcopy(layout)
        if mailanhaenge is not None:
            from services.dokument_anhaenge import ist_mailanlage, persistieren, nummeriere_anhaenge
            if not all(ist_mailanlage(e) for e in mailanhaenge):
                raise ValueError("In der Vertragsakte sind hier nur interne E-Mail-Anlagen zulässig.")
            akte["anhaenge"] = persistieren(nummeriere_anhaenge(mailanhaenge), "vertrag-" + ident)
        akte["stand"] += 1
        akte["verlauf"].append({"art": "Entwurf gespeichert", "zeit": _jetzt(),
                                 "bearbeiter": bearbeiter})
        storage.save_document(pfad, daten)
    return ident


def interne_mailanlage_ablegen(profil, ident, erwartet, eintrag, bearbeiter):
    """Interner Aktenanhang für einen bearbeitbaren Vertragsentwurf (kein PDF-Schreibzugriff)."""
    from services.dokument_anhaenge import ist_mailanlage, persistieren, nummeriere_anhaenge
    if not ist_mailanlage(eintrag):
        raise ValueError("Nur interne E-Mail-Anlagen zulässig.")
    pfad = _pfad(profil)
    with storage.transaction():
        daten = storage.load_document(pfad, {})
        akte = daten.get(ident)
        if (not akte or akte.get("stand") != erwartet or not akte.get("entwurf")
                or akte["entwurf"].get("nachtrag")):
            raise ValueError("Der Vertragsentwurf wurde geändert oder ausgegeben.")
        akte["anhaenge"] = persistieren(nummeriere_anhaenge([*(akte.get("anhaenge") or []), eintrag]), "vertrag-" + ident)
        akte["stand"] += 1
        akte["verlauf"].append({"art": "Interne E-Mail-Anlage", "zeit": _jetzt(), "bearbeiter": bearbeiter})
        storage.save_document(pfad, daten)


def _kopfstand(profil):
    aktuell = next(p for p in storage.load_profiles() if reisevertrag.firmen_id(p) == _firma(profil))
    felder = ("name", "profil_name", "adresse_zeilen", "kontakt", "logo_path", "logo_b64", "logo_ext", "ausgabe")
    def stand(p):
        daten = {key: p.get(key) for key in felder}
        logo = p.get("logo_path")
        if logo and not p.get("logo_b64"):
            try:
                daten["logo_zeit"] = Path(logo).stat().st_mtime_ns
            except OSError:
                pass
        return hashlib.sha256(json.dumps(daten, sort_keys=True, default=str).encode()).hexdigest()
    if stand(aktuell) != stand(profil):
        raise ValueError("Der Firmenbriefkopf hat sich geändert. Bitte das Unternehmen neu öffnen.")
    return stand(aktuell)


def vertrag_pdf_bytes(profil, spec, werte, *, empfaenger=None, ausgabe=None, klauseln=None, angaben=None,
                      vertragstyp=None):
    _pruefe_dokument_bindestand(spec, werte, empfaenger, angaben=angaben)
    if klauseln is not None:
        from services import vertragsklauseln
        spec = vertragsklauseln.einsetzen(spec, klauseln)
    firma = {**profil, "name": profil.get("name") or profil.get("profil_name") or ""}
    return vertrags_demo.pdf_bytes(spec, werte, firma=firma, empfaenger=empfaenger,
                                   ausgabe=profil.get("ausgabe") if ausgabe is None else ausgabe,
                                   **({"angaben": angaben, "vertragstyp": vertragstyp} if angaben else {}))


def _dokumentstand(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def entwurf_vorschau(profil, ident):
    akte = akten(profil).get(ident)
    if not akte or not akte.get("entwurf"):
        raise ValueError("Für diese Vertragsakte liegt kein Entwurf vor.")
    entwurf = akte["entwurf"]
    _eigenen_vertragstitel_pruefen(akte)
    kopfstand = _kopfstand(profil)
    dokument_spec = entwurf.get("dokument_spec")
    if entwurf.get("nachtrag"):
        from integrations.reportlab_designer.vertragsnachtrag import pdf_nachtrag
        vorlage = {"meta": {"id": None}, "revision": 0}
        pdf = pdf_nachtrag(entwurf["werte"], entwurf["nachtrag"], firma=profil,
                           ausgabe=entwurf.get("ausgabe"), empfaenger=entwurf.get("empfaenger_daten"))
    else:
        if dokument_spec:
            vorlage = {"meta": {"id": None}, "revision": 0, "spec": dokument_spec}
        else:
            _, vorlage = vorlage_fuer(profil, vertragstyp=akte.get("typ"))
        pdf = vertrag_pdf_bytes(profil, vorlage["spec"], entwurf["werte"],
                               ausgabe=entwurf.get("ausgabe"), empfaenger=entwurf.get("empfaenger_daten"),
                               klauseln=entwurf.get("klauseln") or [], angaben=entwurf.get("angaben"),
                               vertragstyp=akte.get("typ"))
    return {"profilpfad": storage.data_dir(), "firma": _firma(profil), "akte": ident,
            "stand": akte["stand"], "vorlage": vorlage["meta"]["id"],
            "revision": vorlage["revision"], "kopfstand": kopfstand,
            "dokumentstand": _dokumentstand(dokument_spec),
            "klauselstand": _dokumentstand(entwurf.get("klauseln") or []),
            "angabenstand": _dokumentstand(entwurf.get("angaben") or {}),
            "vorlagenstand": _dokumentstand(vorlage.get("spec")), "pdf": pdf,
            "pdf_sha256": hashlib.sha256(pdf).hexdigest()}


def nachtrag_speichern(profil, ident, basis_id, bearbeiter, *, titel, aenderung, wirksam_ab, erwartet):
    titel, aenderung = titel.strip(), aenderung.strip()
    if not titel or len(titel) > 160 or not aenderung or len(aenderung) > 8000:
        raise ValueError("Bitte einen Titel bis 160 und eine Änderung bis 8000 Zeichen eingeben.")
    wirksam_ab = _kalendertag(wirksam_ab)
    pfad = _pfad(profil)
    with storage.transaction():
        daten = storage.load_document(pfad, {})
        akte = daten.get(ident)
        if not akte or akte["stand"] != erwartet:
            raise ValueError("Die Vertragsakte hat sich geändert. Bitte neu öffnen.")
        basis = next((f for f in akte["fassungen"] if f["id"] == basis_id), None)
        if basis is None:
            raise ValueError("Bitte eine ausgegebene Bezugsfassung auswählen.")
        bisher = akte.get("entwurf")
        if bisher and (bisher.get("nachtrag") or {}).get("basis_id") != basis_id:
            raise ValueError("Für diese Akte ist bereits ein anderer Entwurf geöffnet.")
        nachtrag = {"basis_id": basis_id, "basis_nummer": basis["nummer"],
                    "titel": titel, "aenderung": aenderung, "wirksam_ab": wirksam_ab}
        akte["entwurf"] = {"werte": dict(basis["werte"]), "empfaenger": basis["empfaenger"],
                           "bearbeiter": bearbeiter, "nachtrag": nachtrag,
                           "empfaenger_daten": deepcopy(basis.get("empfaenger_daten")),
                           "ausgabe": deepcopy(basis.get("ausgabe"))}
        if basis.get("angaben"):
            akte["entwurf"]["angaben"] = deepcopy(basis["angaben"])
        if basis.get("empfaenger_kontakt"):
            akte["entwurf"]["empfaenger_kontakt"] = deepcopy(basis["empfaenger_kontakt"])
        akte["stand"] += 1
        akte["verlauf"].append({"art": f"Nachtrag zu Fassung {basis['nummer']} entworfen",
                                 "zeit": _jetzt(), "bearbeiter": bearbeiter})
        storage.save_document(pfad, daten)


def _pdf_speichern(pdf):
    if len(pdf) > MAX_PDF_BYTES or not pdf.startswith(b"%PDF-"):
        raise ValueError("Bitte eine PDF-Datei mit höchstens 20 MB verwenden.")
    return {"pdf": base64.b64encode(pdf).decode("ascii"),
            "sha256": hashlib.sha256(pdf).hexdigest()}


def pdf_lesen(eintrag):
    pdf = base64.b64decode(eintrag["pdf"], validate=True)
    if hashlib.sha256(pdf).hexdigest() != eintrag["sha256"]:
        raise ValueError("Die Prüfsumme der gespeicherten Vertragsdatei stimmt nicht.")
    return pdf


def _eigenen_vertragstitel_pruefen(akte):
    from core.vertragstypen import EIGENER_VERTRAG
    if akte.get("typ") == EIGENER_VERTRAG:
        vertrags_demo.vertragstitel_pruefen(akte["entwurf"]["werte"].get("titel"), erforderlich=True)


def fassung_ausgeben(profil, vorschau, bearbeiter):
    aktenpfad = _pfad(profil)
    if vorschau["profilpfad"] != storage.data_dir() or vorschau["firma"] != _firma(profil):
        raise ValueError("Die Vorschau gehört zu einem anderen Datenprofil oder Unternehmen.")
    with storage.transaction():
        daten = storage.load_document(aktenpfad, {})
        akte = daten.get(vorschau["akte"])
        if not akte or akte["stand"] != vorschau["stand"] or not akte.get("entwurf"):
            raise ValueError("Der Entwurf hat sich geändert. Bitte eine neue Vorschau erstellen.")
        entwurf = akte["entwurf"]
        if _kopfstand(profil) != vorschau.get("kopfstand"):
            raise ValueError("Der Firmenbriefkopf hat sich geändert. Bitte eine neue Vorschau erstellen.")
        dokument_spec = entwurf.get("dokument_spec")
        _pruefe_dokument_bindestand(dokument_spec, entwurf["werte"], entwurf.get("empfaenger_daten"),
                                    angaben=entwurf.get("angaben"))
        if _dokumentstand(dokument_spec) != vorschau.get("dokumentstand"):
            raise ValueError("Das Dokumentlayout hat sich geändert. Bitte eine neue Vorschau erstellen.")
        klauseln = entwurf.get("klauseln") or []
        if _dokumentstand(klauseln) != vorschau.get("klauselstand", _dokumentstand([])):
            raise ValueError("Die Vertragsklauseln haben sich geändert. Bitte eine neue Vorschau erstellen.")
        if _dokumentstand(entwurf.get("angaben") or {}) != vorschau.get("angabenstand", _dokumentstand({})):
            raise ValueError("Die Vertragsangaben haben sich geändert. Bitte eine neue Vorschau erstellen.")
        if not entwurf.get("nachtrag") and not dokument_spec:
            _, aktuell = vorlage_fuer(profil, vertragstyp=akte.get("typ"))
            if ((aktuell["meta"]["id"], aktuell["revision"]) != (vorschau["vorlage"], vorschau["revision"])
                    or _dokumentstand(aktuell["spec"]) != vorschau.get("vorlagenstand")):
                raise ValueError("Die Vertragsvorlage hat sich geändert. Bitte eine neue Vorschau erstellen.")
        _eigenen_vertragstitel_pruefen(akte)
        if not entwurf.get("nachtrag"):
            from core.vertragsangaben import ausgabe_hinweise
            hinweise = ausgabe_hinweise(entwurf.get("angaben"), entwurf.get("werte"), profil)
            if hinweise:
                raise ValueError("Vertragsangaben für den gewählten Abschlusskontext prüfen:"
                                 + "\n• " + "\n• ".join(hinweise))
        vertrags_demo.kontext(entwurf["werte"])
        datei = _pdf_speichern(vorschau["pdf"])
        if datei["sha256"] != vorschau.get("pdf_sha256"):
            raise ValueError("Die geprüfte PDF-Vorschau wurde verändert. Bitte eine neue Vorschau erstellen.")
        fassung = {"id": uuid.uuid4().hex, "nummer": len(akte["fassungen"]) + 1,
                   "quellentwurf_stand": akte["stand"],
                   "vorlage": vorschau["vorlage"], "revision": vorschau["revision"],
                   "ausgegeben": _jetzt(), "ausgegeben_von": bearbeiter,
                   "firma": _firma(profil), "typ": akte.get("typ", "Dienstleistungsvertrag"),
                   "werte": dict(entwurf["werte"]),
                   "empfaenger": entwurf["empfaenger"], "bearbeiter": entwurf["bearbeiter"],
                   "ausgabe": deepcopy(entwurf.get("ausgabe")),
                   "empfaenger_daten": deepcopy(entwurf.get("empfaenger_daten")), **datei}
        if entwurf.get("angaben"):
            fassung["angaben"] = deepcopy(entwurf["angaben"])
        if entwurf.get("empfaenger_kontakt"):
            fassung["empfaenger_kontakt"] = deepcopy(entwurf["empfaenger_kontakt"])
        if dokument_spec:
            fassung["dokument_spec"] = deepcopy(dokument_spec)
        if klauseln:
            fassung["klauseln"] = deepcopy(klauseln)
        bezeichnung = f"Fassung {fassung['nummer']}"
        if nachtrag := entwurf.get("nachtrag"):
            fassung["nachtrag"] = dict(nachtrag)
            bezeichnung = f"Nachtrag {fassung['nummer']} zu Fassung {nachtrag['basis_nummer']}"
        akte["fassungen"].append(fassung)
        akte["stand"] += 1
        akte["entwurf"] = None
        akte["verlauf"].append({"art": f"{bezeichnung} ausgegeben",
                                 "zeit": fassung["ausgegeben"], "bearbeiter": bearbeiter})
        storage.save_document(aktenpfad, daten)
    return fassung["id"]


def nachweis_ablegen(profil, ident, fassung_id, pdf, bearbeiter, *, beschreibung):
    import pymupdf

    datei = _pdf_speichern(pdf)
    try:
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            if doc.is_encrypted or not doc.page_count or doc.is_repaired:
                raise ValueError("Der Nachweis muss ein lesbares PDF sein.")
    except (RuntimeError, ValueError) as exc:
        raise ValueError("Der Nachweis muss ein lesbares PDF sein.") from exc
    pfad = _pfad(profil)
    with storage.transaction():
        daten = storage.load_document(pfad, {})
        akte = daten.get(ident) or {}
        fassung = next((f for f in akte.get("fassungen", []) if f["id"] == fassung_id), None)
        if fassung is None:
            raise ValueError("Die gewählte Vertragsfassung ist nicht vorhanden.")
        nachweise = fassung.setdefault("nachweise", [])
        if any(n["sha256"] == datei["sha256"] for n in nachweise):
            return
        zeit = _jetzt()
        nachweise.append({**datei, "zeit": zeit, "bearbeiter": bearbeiter,
                          "beschreibung": str(beschreibung)[:200]})
        akte["stand"] += 1
        akte["verlauf"].append({"art": f"Manueller Nachweis zu Fassung {fassung['nummer']}",
                                 "zeit": zeit, "bearbeiter": bearbeiter})
        storage.save_document(pfad, daten)


def mailentwurf_protokollieren(profil, ident, fassung_id, bearbeiter, *, geoeffnet):
    pfad = _pfad(profil)
    with storage.transaction():
        daten = storage.load_document(pfad, {})
        akte = daten.get(ident) or {}
        fassung = next((f for f in akte.get("fassungen", []) if f["id"] == fassung_id), None)
        if fassung is None:
            raise ValueError("Die gewählte Vertragsfassung ist nicht vorhanden.")
        status = "Mailentwurf geöffnet" if geoeffnet else "Mailentwurf konnte nicht geöffnet werden"
        akte["verlauf"].append({"art": f"Fassung {fassung['nummer']} · {status}",
                                 "zeit": _jetzt(), "bearbeiter": bearbeiter})
        storage.save_document(pfad, daten)


def _kalendertag(wert):
    for muster in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(wert).strip(), muster).date().isoformat()
        except ValueError:
            continue
    raise ValueError("Bitte ein gültiges Datum eingeben (TT.MM.JJJJ oder JJJJ-MM-TT).")


def fristen(akte):
    """Interne und abgeleitete Termine. Historische Fassungen bleiben erhalten."""
    liste = list(akte.get("fristen", {}).values())
    folgen = akte.get("fassungen", [])
    letzte = next((f for f in reversed(folgen) if not f.get("nachtrag")), None)
    if letzte:
        for key, titel in (("ende", "Vertragsende"), ("faellig", "Zahlungsfälligkeit")):
            liste.append({"id": f"{letzte['id']}:{key}", "titel": titel,
                          "datum": date.fromisoformat(letzte["werte"][key]).isoformat(), "manuell": False})
    for fassung in folgen:
        if nachtrag := fassung.get("nachtrag"):
            liste.append({"id": f"{fassung['id']}:wirksam_ab",
                          "titel": f"Nachtrag {fassung['nummer']} wirksam",
                          "datum": nachtrag["wirksam_ab"], "manuell": False})
    erledigt = akte.get("fristen_erledigt", {})
    return sorted(({**eintrag, "erledigt": eintrag["id"] in erledigt} for eintrag in liste),
                  key=lambda f: (f["erledigt"], f["datum"], f["titel"]))


def reisefristen(fassung):
    liste = []
    for datum, titel, erledigt in (
        (fassung.get("gueltig_bis"), "Angebot gültig bis", bool(fassung.get("annahme"))),
        ((fassung.get("annahme") or {}).get("vorauszahlung_faellig"), "Vorauszahlung fällig", False),
    ):
        if datum:
            try:
                liste.append({"titel": titel, "datum": _kalendertag(datum), "erledigt": erledigt})
            except ValueError:
                continue
    return liste


def friststatus(frist, heute=None):
    if frist["erledigt"]:
        return "Erledigt"
    tage = (date.fromisoformat(frist["datum"]) - (heute or date.today())).days
    if tage < 0:
        return "Überfällig"
    if tage == 0:
        return "Heute"
    return "Demnächst" if tage <= 7 else "Offen"


def frist_speichern(profil, ident, bearbeiter, *, titel, datum, frist_id=None):
    titel = titel.strip()
    if not titel or len(titel) > 160:
        raise ValueError("Bitte eine Fristbezeichnung bis 160 Zeichen eingeben.")
    datum = _kalendertag(datum)
    pfad = _pfad(profil)
    with storage.transaction():
        daten = storage.load_document(pfad, {})
        akte = daten.get(ident)
        if akte is None:
            raise ValueError("Die Vertragsakte ist nicht vorhanden.")
        eintraege = akte.setdefault("fristen", {})
        if frist_id and frist_id not in eintraege:
            raise ValueError("Es lassen sich nur eigene Fristen bearbeiten.")
        frist_id = frist_id or uuid.uuid4().hex
        eintraege[frist_id] = {"id": frist_id, "titel": titel, "datum": datum, "manuell": True}
        akte["verlauf"].append({"art": f"Interne Frist gespeichert: {titel} ({datum})",
                                 "zeit": _jetzt(), "bearbeiter": bearbeiter})
        storage.save_document(pfad, daten)


def frist_erledigen(profil, ident, frist_id, bearbeiter, *, erledigt):
    pfad = _pfad(profil)
    with storage.transaction():
        daten = storage.load_document(pfad, {})
        akte = daten.get(ident)
        frist = next((f for f in fristen(akte or {}) if f["id"] == frist_id), None)
        if frist is None:
            raise ValueError("Diese Frist ist in der Vertragsakte nicht verfügbar.")
        if frist["erledigt"] == erledigt:
            return
        status = akte.setdefault("fristen_erledigt", {})
        zeit = _jetzt()
        if erledigt:
            status[frist_id] = {"zeit": zeit, "bearbeiter": bearbeiter}
        else:
            status.pop(frist_id, None)
        akte["verlauf"].append({"art": f"Frist {'erledigt' if erledigt else 'wieder geöffnet'}: {frist['titel']}",
                                 "zeit": zeit, "bearbeiter": bearbeiter})
        storage.save_document(pfad, daten)
