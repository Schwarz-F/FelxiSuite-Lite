"""Darstellung einzelner Belegknoten, unabhängig von Aktionen und Refresh-Steuerung.

Die Methoden werden in ``UebersichtTab`` geerbt. Der Widget-Adapter und die
Datenknoten bleiben unverändert; keine Datenbankzugriffe in diesem Modul.
"""
from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from core.doktypen import ist_intern
from core.firmen_snapshot import beleg_unternehmen
from core.beleg_regeln import ist_eingang, anzeigebetrag
from pos.beleg_uebersicht import uhrzeit_of
from ui.belegbaum_auswahl import mahnungsidentitaet

STATUS_LABELS = {"bezahlt": "Bezahlt", "teilweise": "Teilweise bezahlt",
                 "zu bezahlen": "Zu bezahlen", "ausstehend": "Ausstehend", "storniert": "Storniert",
                 "entwurf": "ENTWURF", "abgebrochen": "Abgebrochen",
                 "rueckzahlung_offen": "Rückzahlung offen", "rueckzahlung_teilweise": "Teilweise rückgezahlt",
                 "rueckgezahlt": "Rückgezahlt", "rueckzahlung_pruefen": "Rückzahlung prüfen"}
STATUS_COLORS = {"bezahlt": "#4caf7d", "teilweise": "#d9a441",
                 "zu bezahlen": "#d9a441", "ausstehend": "#e05c5c", "storniert": "#8a8a8a",
                 "entwurf": "#6f9fd8", "abgebrochen": "#e05c5c",
                 "rueckzahlung_offen": "#d9a441", "rueckzahlung_teilweise": "#d9a441",
                 "rueckgezahlt": "#4caf7d", "rueckzahlung_pruefen": "#e05c5c"}

# Angebots-Lebenszyklus (unabhängig vom Beleg-Status): offen = noch
# nicht angenommen/abgelehnt; angenommen = Bestellung existiert
# ('bestellung_fuer' gesetzt); abgelehnt = vom Kunden abgelehnt.
ANGEBOTS_STATUS = {"offen": "Offen", "angenommen": "Angenommen",
                   "abgelehnt": "Abgelehnt"}
ANGEBOTS_FARBEN = {"offen": "#d9a441", "angenommen": "#4caf7d",
                   "abgelehnt": "#e05c5c"}


def angebots_status(rec):
    """Lebenszyklus-Status eines Angebots ermitteln (auto abgeleitet:
    'angenommen', sobald die referenzierte Bestellung existiert;
    explizit 'abgelehnt' schlägt alles)."""
    if rec.get("typ") != "Angebot":
        return ""
    if rec.get("angebots_status") == "abgelehnt":
        return "abgelehnt"
    if rec.get("bestellung_fuer"):
        return "angenommen"
    return rec.get("angebots_status") or "offen"



class UebersichtBaumDarstellung:
    def _belegbaum_item(self, texts, *, sortable=False):
        """Nur noch Qt-unabhaengige Datenknoten fuer die Beleguebersicht.

        ``sortable`` bleibt als Aufrufer-Kompatibilitaetsargument bestehen:
        die datumsrichtige Sortierung erfolgt ausschliesslich im Modell.
        """
        return self.tree.create_item(texts)


    def _make_node(self, rec):
        empf = rec.get("empfaenger") or {}
        rest = rec["gesamtbetrag"] - rec["bezahlter_betrag"]
        status_anzeige = rec["status"]
        faellig_anzeige = rec.get("faellig")
        stand = getattr(self, "_rueckzahlung_anzeige", {}).get(rec.get("id"))
        if stand is not None:
            status_anzeige, offen, _, faellig_anzeige = stand
            rest = -float(offen) if offen else 0.0
        zuordnung = self._beleg_profil(rec)
        firma = zuordnung or beleg_unternehmen(rec) or "-"
        if rec.get("unternehmen_profil") and not zuordnung:
            firma = f"{firma} (Profil fehlt)"
        tage_text, overdue = "-", False
        if faellig_anzeige and status_anzeige not in ("bezahlt", "storniert", "rueckgezahlt"):
            try:
                d = datetime.strptime(faellig_anzeige, "%d.%m.%Y").date()
                delta = (d - datetime.now().date()).days
                tage_text = (f"Noch {delta} Tage" if delta > 0 else
                             "Heute fällig!" if delta == 0 else
                             f"{abs(delta)} Tage überfällig")
                overdue = delta < 0
            except ValueError:
                pass
        info = empf.get("name", "")
        if empf.get("kundennr"):
            info = f"{info} [{empf['kundennr']}]" if info \
                else empf["kundennr"]
        if rec.get("storno_fuer"):
            info = f"Storno zu {rec['storno_fuer']}" \
                + (f" – {info}" if info else "")
        typ_text = rec.get("typ", "")
        kreditor = typ_text in ("Rechnung","Eingangsrechnung") and ist_eingang(rec)
        if kreditor:
            typ_text="Rückzahlung" if rec.get("rueckzahlung_fuer_id") else "Eingangsrechnung"
            original=str(rec.get("originalbelegnummer") or "").strip()
            if original:info += (" · " if info else "")+"Original: "+original
        if rec.get("typ") == "Bestellung":
            typ_text = rec.get("auftragsart", "Bestellung")
        # Interne Belege deutlich markieren – ausgenommen Bestellungen
        # (erscheinen als Auftrag) und Stornos ("Storno zu …" steht schon
        # in der Info-Spalte)
        _rtyp = rec.get("typ", "")
        intern = (ist_intern(_rtyp) and _rtyp != "Bestellung"
                  and not rec.get("storno_fuer"))
        if intern:
            typ_text = f"{typ_text} (intern)"
        # Angebots-Lebenszyklus in die Typ-Spalte mitanzeigen (Offen/
        # Angenommen/Abgelehnt) — Status-Spalte bleibt der Beleg-Status.
        _ang_status = angebots_status(rec)
        if _ang_status:
            typ_text = f"{typ_text} — {ANGEBOTS_STATUS[_ang_status]}"
        if rec.get('typ') == 'Reiseplanung' and rec.get('reise_rueckmeldung'):
            from core.reise_rueckmeldung import RUECKMELDUNGEN
            status = (rec.get('reise_rueckmeldung') or {}).get('status', '')
            if status in RUECKMELDUNGEN:
                typ_text += f" — Rückmeldung: {RUECKMELDUNGEN[status]}"
        node = self._belegbaum_item(
            [rec.get("rechnungsnummer", ""), typ_text, info,
             firma, rec.get("datum", ""), uhrzeit_of(rec),
             faellig_anzeige or "-",
             f"{anzeigebetrag(rec, rec['gesamtbetrag']):.2f} EUR",
             f"{anzeigebetrag(rec, rec['bezahlter_betrag']):.2f} EUR", f"{anzeigebetrag(rec, rest):.2f} EUR",
             STATUS_LABELS.get(status_anzeige, status_anzeige), tage_text], sortable=True)
        node.setData(0, Qt.UserRole, rec["id"])
        # Erstes Auftreten gewinnt wie bei der bisherigen Tiefensuche.
        if rec.get('id') is not None:
            self._knoten_nach_id.setdefault(rec['id'], node)
        # Sortierung: Datumsspalte (4) als TT.MM.JJJJ in eine vergleichbare
        # Form bringen und die Uhrzeit als zweite Quelle anhängen — beim
        # Sortieren nach Datum werden gleichnamige Belege dann sekunden-
        # genau geordnet (Spalte Uhrzeit selbst bleibt im Format stehen).
        try:
            _sort_datum = datetime.strptime(
                rec.get("datum", ""), "%d.%m.%Y").strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            _sort_datum = rec.get("datum", "") or ""
        _uhr = uhrzeit_of(rec) or ""
        node.setData(4, Qt.UserRole, _sort_datum + " " + _uhr)
        # Betragsspalten rechtsbündig (wie td.num im Prototyp)
        for c in (7, 8, 9):
            node.setTextAlignment(c, Qt.AlignRight | Qt.AlignVCenter)
        node.setForeground(10, QColor(
            STATUS_COLORS.get(status_anzeige, "#d4d4d4")))
        if kreditor:
            node.setForeground(1,QColor("#d9a441"));f=node.font(1);f.setBold(True);node.setFont(1,f)
            node.setData(1,Qt.ToolTipRole,"Rückzahlung (Verbindlichkeit)" if rec.get("rueckzahlung_fuer_id") else "Kreditoren · Eingangsrechnung (Verbindlichkeit)")
        if _ang_status:
            # Angebots-Lebenszyklus farblich hervorheben (Typ-Spalte)
            node.setForeground(1, QColor(ANGEBOTS_FARBEN[_ang_status]))
        if rec["status"] == "storniert":
            for c in range(12):
                node.setForeground(c, QColor("#8a8a8a"))
        if overdue:
            node.setForeground(11, QColor("#e05c5c"))
        if rec.get("typ") == "Bestellung":
            f = node.font(0); f.setBold(True); node.setFont(0, f)
            node.setForeground(1, QColor("#6fbf92"))
            if rec.get("entwurf"):
                node.setText(1, f"{typ_text} (ENTWURF)")
                node.setForeground(10, QColor("#6f9fd8"))
        if intern:
            f = node.font(1)
            f.setItalic(True)
            node.setFont(1, f)
            node.setForeground(1, QColor("#6f9fd8"))
        for m in rec.get("mahnungen", []):
            child = self._belegbaum_item(
                [m.get("nummer") or f"M-{m['stufe']}{rec.get('rechnungsnummer', '')}",
                 f"{m['stufe']}. Mahnung" + (" (empfangen)" if ist_eingang(rec) else ""), "inkl. Mahngebühr", firma,
                 m["datum"], "", m["faellig"],
                 f"{anzeigebetrag(rec, m['gebuehr']):+.2f} EUR", "", "",
                 "Bezahlt" if rec["status"] == "bezahlt"
                 else "Ausstehend", "Frist bis " + m["faellig"]])
            child.setData(0, Qt.UserRole, rec["id"])
            child.setData(0, Qt.UserRole + 1, m["stufe"])
            child.setData(0, Qt.UserRole + 25, mahnungsidentitaet(m))
            for c in range(12):
                child.setForeground(c, QColor("#8a8a8a"))
            node.addChild(child)
        return node
