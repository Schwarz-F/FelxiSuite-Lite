"""Reiner Python-Snapshot des sichtbaren Belegzustands.

Die Qt-Oberfläche übergibt nur Filterwerte. Ohne Qt importier- und testbar;
alle 26 bisherigen Eintragsfelder und die 12-teilige Signatur bleiben exakt
kompatibel mit den konservativen Teilrefresh-Planern.
"""
from __future__ import annotations


def baum_signatur(records, *, unternehmen, wawi_version, getrennt, bereich,
                  konto, firma, status, gruppe, suche, heute):
    eintraege = tuple((
        id(rec), rec.get("id"), rec.get("typ"), rec.get("status"),
        rec.get("datum"), rec.get("uhrzeit"), rec.get("faellig"),
        rec.get("gesamtbetrag"), rec.get("bezahlter_betrag"),
        rec.get("rechnungsnummer"), rec.get("bestellnr"),
        rec.get("rechnung_fuer"), rec.get("bon_fuer"),
        rec.get("rueckzahlung_fuer_id") or rec.get("aenderung_fuer_id"), rec.get("aenderung_fuer"),
        rec.get("quittung_fuer"), rec.get("storno_fuer"),
        rec.get("bestellung_fuer"), rec.get("angebots_status"),
        rec.get("auftragsart"), rec.get("entwurf"),
        rec.get("beleg_richtung"),
        tuple(sorted((str(k), str(v)) for k, v in
                     (rec.get("empfaenger") or {}).items())),
        unternehmen(rec),
        tuple(str(item.get("name", "")) for item in (rec.get("items") or [])),
        tuple((m.get("stufe"), m.get("datum"), m.get("faellig"),
               m.get("gebuehr"), m.get("richtung"))
              for m in (rec.get("mahnungen") or [])),
    ) for rec in records)
    return (id(records), len(records), eintraege, wawi_version, getrennt,
            bereich, konto, firma, status, gruppe, suche, heute)
