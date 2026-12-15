"""Atomarer POS-Verkaufsabschluss ohne Abhängigkeit von Qt oder TSE-Modul.

Das Signieren wird vom Aufrufer als Callback innerhalb der laufenden
Datenbanktransaktion übergeben. Die vorhandene TSESimulation bleibt unverändert.
Externe Terminalzahlungen und Ausgaben liegen ausdrücklich außerhalb dieser
lokalen Transaktion und benötigen separate Abstimmung im Fehlerfall.
"""
from __future__ import annotations

from core import storage
from core.record_operations import hole
from application.gutschein_service import GutscheinService
from application.kassenbuch_service import KassenBuchungsService
from application.sammelgruppen_service import SammelgruppenService
from application.zahlungs_abgleich_service import ZahlungsAbgleichService


class POSAbschlussService:
    """Verknüpft Kassenbuch, Signierung, Gutscheine, Beleg, Lager und Gruppe."""

    def abschliessen(self, *, beleg, kassenstatus, buchungen=(),
                    signieren=None, lager_buchen=None, gruppe_id=None,
                    terminal_abgleich=None):
        if not isinstance(beleg, dict) or not beleg.get('id') or not beleg.get('rechnungsnummer'):
            raise ValueError('Der POS-Beleg benötigt eine ID und Rechnungsnummer')
        if not isinstance(beleg.get('items'), list):
            raise ValueError('Der POS-Beleg benötigt eine Positionsliste')
        with storage.transaction():
            # Serielle Prüfung unter der Schreibsperre verhindert doppelte
            # Bon-Nummern, auch bei Wiederholung nach einem UI-/Druckfehler.
            for feld in ('id', 'rechnungsnummer'):
                if hole(storage.BELEGE_PATH, 'belege', feld,
                        str(beleg[feld]))[0] is not None:
                    raise ValueError(f'POS-Beleg bereits gespeichert ({feld})')
            neuer_status = KassenBuchungsService().verbuchen(
                kassenstatus, buchungen)
            # Optionaler DeJuPo-orientierter Entwicklungscontroller; die
            # bisherige, geschützte pos/kassenbuch.py wird nicht verändert.
            # Ein signierter Testvorgang ist NICHT BSI-/KassenSichV-konform.
            from core.runtime_preferences import tse_backend
            tse_modus = tse_backend()
            if tse_modus in ("se_api_demo", "se_api_native"):
                # Historische Einstellung wird auf die neuere native Engine
                # abgebildet; alte Testdaten bleiben unangetastet.

                from core.tse_se_api import signiere_nativen_testbeleg
                beleg.setdefault("kasse", {})["tse"] = signiere_nativen_testbeleg(beleg)
            elif tse_modus == "legacy":
                if signieren is not None:
                    signieren()  # Altsimulation unverändert
            else:
                raise ValueError("Unbekannter TSE-Backendmodus: " + str(tse_modus))
            GutscheinService().verbuchen(
                beleg['items'], beleg['datum'], beleg['rechnungsnummer'],
                beleg['kasse']['zeitpunkt'])
            storage.append_beleg(beleg)
            if terminal_abgleich is not None:
                abgleiche = (terminal_abgleich if isinstance(terminal_abgleich, list)
                            else [terminal_abgleich])
                if not abgleiche:
                    raise ValueError('Leere Kartenzahlungsreferenz')
                for abgleich in abgleiche:
                    ZahlungsAbgleichService().verbuchen(
                        transaktions_id=abgleich['transaktions_id'],
                        terminal=abgleich['terminal'], beleg=beleg,
                        teilbetrag=abgleich.get('betrag'))
            if lager_buchen is not None:
                lager_buchen(beleg)
            if gruppe_id is not None:
                SammelgruppenService().abrechnen(gruppe_id, beleg['items'])
        return neuer_status
