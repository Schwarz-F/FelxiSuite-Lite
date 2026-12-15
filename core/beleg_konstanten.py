# -*- coding: utf-8 -*-
"""Gemeinsame Anzeige- und Typkonstanten für Belege."""

STATUS_LABELS = {"bezahlt": "Bezahlt", "teilweise": "Teilweise bezahlt",
                 "zu bezahlen": "Zu bezahlen", "ausstehend": "Ausstehend", "storniert": "Storniert",
                 "entwurf": "ENTWURF", "offen": "Offen",
                 "ausgestellt": "Ausgestellt","abgebrochen": "Abgebrochen"}
STATUS_COLORS = {"bezahlt": "#4caf7d", "teilweise": "#d9a441",
                 "zu bezahlen": "#d9a441", "ausstehend": "#e05c5c", "storniert": "#8a8a8a",
                 "entwurf": "#6f9fd8", "offen": "#d9a441",
                 "ausgestellt": "#6fbf92","abgebrochen": "#e05c5c"}
TYP_PREFIX = {"Kassenbon": "K", "Quittung": "Q", "Rechnung": "R",
              "Anforderung": "A", "Storno": "S", "Gutschein": "G",
              "Bestellung": "B", "Lieferschein": "L",
              "Angebot": "AN", "Leistungsnachweis": "LN"}
TYP_GENUS = {"Kassenbon": "m", "Quittung": "f", "Rechnung": "f",
             "Anforderung": "f", "Storno": "f", "Gutschein": "m",
             "Bestellung": "f", "Lieferschein": "m",
             "Angebot": "m", "Leistungsnachweis": "m"}
ZAHLUNGSMETHODEN = ["Bar", "PayPal", "Überweisung", "SEPA-Lastschrift",
                    "Andere"]


def typ_artikel(typ, capital=True):
    art = "Der" if TYP_GENUS.get(typ, "f") == "m" else "Die"
    return art if capital else art.lower()


