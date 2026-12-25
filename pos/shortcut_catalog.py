"""Pure POS shortcut registry without local profile access."""
AKTIONEN = [
    ("bar",         "Barzahlung starten"),
    ("karte",       "Kartenzahlung starten"),
    ("split",       "Zahlung aufteilen"),
    ("rechnung",    "Auf Rechnung (Kunde nötig)"),
    ("suche",       "Produktsuche fokussieren"),
    ("gruppe",      "Sammelgruppe laden"),
    ("menge_plus",  "Menge +1 (gewählte Position)"),
    ("menge_minus", "Menge −1 (gewählte Position)"),
    ("entfernen",   "Position entfernen"),
    ("leeren",      "Warenkorb leeren"),
    ("rabatt",      "Rabatt öffnen"),
    ("belege", "Kassenbelege öffnen"),
]

DEFAULT_SHORTCUTS = {
    "bar": "F2", "karte": "F3", "split": "F4", "rechnung": "F5",
    "suche": "Ctrl+F", "gruppe": "F6", "menge_plus": "+",
    "menge_minus": "-", "entfernen": "Del", "leeren": "Ctrl+Del",
    "rabatt": "F7","belege": "F8",
}

