"""Konfiguration des Bon-Layouts (Boneditor).
Speichert Reihenfolge + Sichtbarkeit der Bon-Blöcke sowie Custom-Bons
in ~/.beleg_generator/bon_layout.json."""
import os
import json

from core import storage as _S


def _path():
    return os.path.join(_S.data_dir(), "bon_layout.json")

# (key, Anzeigename, standardmäßig aktiv)
BLOCK_DEFS = [
    ("logo",        "Firmenlogo",                       True),
    ("header",      "Firmenkopf (Name + Adresse)",      True),
    ("bon_nr",      "Bon-Nummer",                       True),
    ("doc_meta",    "Dokumentdaten (Kundennr/Bestellnr)", True),
    ("kunde",       "Kunde (falls ausgewählt)",         True),
    ("gruppe",      "Sammelgruppen-Name",               True),
    ("extra_oben",  "Eigene Zeilen (oben)",             True),
    ("items",       "Positionen",                       True),
    ("gutschein",   "Gutschein-Barcode + -Nummer",      True),
    ("steuern",     "MwSt-Aufschlüsselung + GESAMT",    True),
    ("trinkgeld",   "Trinkgeld",                        True),
    ("bar_info",    "Gegeben / Rückgeld",               True),
    ("splits",      "Teilzahlungen (Split)",            True),
    ("zahlung",     "Zahlungsblock (inkl. IBAN)",       True),
    ("qr",          "Girocode (QR)",                    True),
    ("karte",       "Kartenzahlungs-Kundenbeleg",       True),
    ("tse",         "TSE-Block",                        True),
    ("bewirtung",   "Bewirtungsbeleg-Felder",           True),
    ("extra_unten", "Eigene Zeilen (unten)",            True),
    ("datum",       "Datum / Uhrzeit",                  True),
    ("footer",      "Fußzeile",                         True),
]
BLOCK_LABELS = {k: l for k, l, _d in BLOCK_DEFS}

DEFAULT_BON_LAYOUT = {
    "reihenfolge": [k for k, _l, _d in BLOCK_DEFS],
    "aktiv": {k: d for k, _l, d in BLOCK_DEFS},
    "extra_oben": [],          # Liste von Strings
    "extra_unten": [],
    "trennlinien": True,
    # Ausrichtung je Block (Bon-Druck-Menü): {'header': 'mitte', ...}
    "aligns": {},
}


def load_bon_layout():
    cfg = json.loads(json.dumps(DEFAULT_BON_LAYOUT))   # tiefe Kopie
    data = _S.load_document(_path(), {})
    cfg.update({k: v for k, v in data.items() if k in DEFAULT_BON_LAYOUT})
    if not isinstance(cfg.get("aligns"), dict):
        cfg["aligns"] = {}
    # neue Blöcke aus BLOCK_DEFS ergänzen (nach Updates)
    for k, _l, d in BLOCK_DEFS:
        if k not in cfg["reihenfolge"]:
            cfg["reihenfolge"].append(k)
        cfg["aktiv"].setdefault(k, d)
    return cfg


def save_bon_layout(cfg):
    with _S.transaction():
        data = _S.load_document(_path(), {})
        data.update(cfg)                      # custom_bons bleibt erhalten
        _S.save_document(_path(), data)


# ---------------------------------------------------------- Custom-Bons
def load_custom_bons():
    return _S.load_document(_path(), {}).get("custom_bons", [])


def save_custom_bons(bons):
    with _S.transaction():
        data = _S.load_document(_path(), {})
        data["custom_bons"] = bons
        _S.save_document(_path(), data)