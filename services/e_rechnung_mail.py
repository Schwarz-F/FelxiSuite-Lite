"""Strukturierte Rechnungen als reguläre E-Mail-Anhänge (ohne GUI).

Die Rechnungs- und Firmendatenprüfung ist identisch zum manuellen
E-Rechnungs-Export. Es gibt keinen stillen Fallback auf ein normales PDF.
"""
from __future__ import annotations
import os
import re
import tempfile

from core.firmen_snapshot import beleg_profilname, firmenprofil_index
from core.storage import load_kunden, load_profiles
from services.e_rechnung import (export_vorbelegung, offene_exportfelder,
    rechnungsdaten, xrechnung_xml, zugferd_mit_rechnungsvorlage)


def e_rechnung_anhang(record, modus, *, render_pdf):
    if modus not in ("xrechnung", "zugferd"):
        raise ValueError("Unbekanntes E-Rechnungs-Format")
    if record.get("typ") != "Rechnung":
        raise ValueError("E-Rechnung darf nur für Rechnungen erstellt werden")
    profiles = load_profiles()
    zuordnung = beleg_profilname(record, firmenprofil_index(profiles))
    if not zuordnung and not (record.get("unternehmen_profil") or
                              record.get("firma_snapshot")):
        raise ValueError("Dem Beleg ist kein Aussteller zugeordnet")
    company, options = export_vorbelegung(record, profiles, load_kunden())
    xml = modus == "xrechnung"
    fehlend = offene_exportfelder(record, company, xrechnung=xml, angaben=options)
    if fehlend:
        namen = ", ".join(f"{label}" for label in fehlend.values())
        raise ValueError("Pflichtangaben fehlen: " + namen)
    data = rechnungsdaten(record, company, xrechnung=xml, angaben=options)
    if xml:
        inhalt, ext = xrechnung_xml(data), ".xml"
    else:
        inhalt, ext = zugferd_mit_rechnungsvorlage(
            record, company, data, render_pdf), ".pdf"
    if not isinstance(inhalt, bytes) or not inhalt:
        raise ValueError("E-Rechnungserzeugung hat keine Datei geliefert")
    nummer = re.sub(r"[^\w.-]+", "_", str(data["number"]))
    # Nicht sofort löschen: Outlook/andere Clients lesen den Anhang oft
    # erst nach dem Öffnen des E-Mail-Entwurfs ein.
    fd, ziel = tempfile.mkstemp(prefix=f"Rechnung_{nummer}_", suffix=ext)
    try:
        with os.fdopen(fd, "wb") as datei:
            datei.write(inhalt)
    except BaseException:
        os.unlink(ziel)
        raise
    return ziel
