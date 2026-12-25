"""Lokales Wiederherstellungsjournal für bestätigte externe Kartenzahlungen.

Eine Terminalzahlung ist NICHT Teil einer SQLite-Transaktion. Deshalb wird
sie vor dem POS-Commit dokumentiert und innerhalb desselben DB-Commits als
verbucht markiert. Das ist ein lokaler Abgleich, KEIN API-Abgleich/Refund.
Es werden keine Kartennummern, Namen oder PANs gespeichert.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from core import storage


class ZahlungsAbgleichKonflikt(ValueError):
    """Gleiche externe Transaktions-ID mit abweichenden Angaben."""


class ZahlungsAbgleichService:
    FELD = 'karten_abgleich'

    @staticmethod
    def _cent(betrag):
        try:
            wert = Decimal(str(betrag))
        except (InvalidOperation, TypeError) as exc:
            raise ValueError('Ungültiger Terminalbetrag') from exc
        if not wert.is_finite() or wert <= 0 or wert >= Decimal("1e14"):
            raise ValueError('Terminalbetrag muss positiv und endlich sein')
        gerundet = wert.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if gerundet <= 0 or abs(wert - gerundet) > Decimal('0.000001'):
            raise ValueError('Terminalbetrag enthält Bruchteile eines Cents')
        return int(gerundet * 100)

    @staticmethod
    def _zeit():
        return datetime.now(timezone.utc).isoformat()

    def alle(self, status=None):
        daten = storage._load(storage.KASSE_PATH, self.FELD, [])
        return [dict(e) for e in daten if status is None or e.get('status') == status]

    def registrieren(self, *, transaktions_id, terminal, betrag, bon_nr):
        """Unmittelbar NACH Terminalbestätigung und VOR dem Beleg-Commit.

        Erneutes Registrieren derselben Transaktion mit identischen Angaben
        ist idempotent. Abweichende Angaben werden sicher abgewiesen.
        """
        tid = str(transaktions_id or '').strip()
        terminal = str(terminal or '').strip()
        bon_nr = str(bon_nr or '').strip()
        if not tid or not terminal or not bon_nr:
            raise ValueError('Terminal, externe Transaktion und Bonnummer erforderlich')
        cent = self._cent(betrag)
        with storage.transaction():
            daten = self.alle()
            treffer = next((e for e in daten if e['transaktions_id'] == tid and
                            e['terminal'] == terminal), None)
            if treffer:
                if treffer['betrag_cent'] != cent or treffer['bon_nr'] != bon_nr:
                    raise ZahlungsAbgleichKonflikt('Terminaltransaktion hat abweichende Angaben')
                return dict(treffer)
            eintrag = {
                'transaktions_id': tid, 'terminal': terminal,
                'betrag_cent': cent, 'bon_nr': bon_nr,
                'status': 'offen', 'registriert_utc': self._zeit(),
                'beleg_id': None, 'verbucht_utc': None,
            }
            daten.append(eintrag)
            storage._save(storage.KASSE_PATH, self.FELD, daten)
            return dict(eintrag)

    def verbuchen(self, *, transaktions_id, terminal, beleg, teilbetrag=None):
        """MUSS innerhalb der gleichen SQL-Transaktion wie der POS-Beleg laufen."""
        tid = str(transaktions_id or '').strip()
        terminal = str(terminal or '').strip()
        if not tid or not terminal:
            raise ValueError('Externe Transaktionsreferenz unvollständig')
        if not isinstance(beleg, dict) or not beleg.get('id'):
            raise ValueError('Gebuchter Beleg benötigt eine ID')
        with storage.transaction():
            daten = self.alle()
            match = next((e for e in daten if e['transaktions_id'] == tid and
                          e['terminal'] == terminal), None)
            if not match:
                raise ZahlungsAbgleichKonflikt('Terminalzahlung wurde nicht vorab registriert')
            if match['bon_nr'] != str(beleg['kasse'].get('bon_nr')):
                raise ZahlungsAbgleichKonflikt('Bonnummer der Terminalzahlung stimmt nicht überein')
            kasse=beleg.get('kasse') or {}
            if teilbetrag is None:
                passt=(str(kasse.get('transaktions_id') or '').strip()==tid and str(kasse.get('terminal') or '').strip()==terminal)
            else:
                treff=[e for e in kasse.get('splits',[]) if e.get('methode')=='Karte' and str(e.get('transaktions_id') or '').strip()==tid and str(e.get('terminal') or '').strip()==terminal]
                passt=len(treff)==1 and self._cent(treff[0].get('betrag'))==self._cent(teilbetrag)
            if not passt:raise ZahlungsAbgleichKonflikt('Terminalreferenz ist nicht eindeutig im Beleg enthalten')
            # Einzelzahlung: Gesamtbetrag inkl. Trinkgeld; Splitzahlung:
            # der jeweilige Anteil laut quittierter Terminaltransaktion.
            bezahlt = (teilbetrag if teilbetrag is not None else
                       beleg['kasse'].get('betrag_mit_tg', beleg.get('gesamtbetrag')))
            if match['betrag_cent'] != self._cent(bezahlt):
                raise ZahlungsAbgleichKonflikt('Terminalbetrag stimmt nicht mit dem Beleg überein')
            if match['status'] == 'verbucht':
                if match.get('beleg_id') != beleg['id']:
                    raise ZahlungsAbgleichKonflikt('Terminalzahlung bereits einem anderen Beleg zugeordnet')
                return dict(match)
            if match['status'] != 'offen':
                raise ZahlungsAbgleichKonflikt('Terminalzahlung wurde bereits abgeschlossen')
            match['status'] = 'verbucht'
            match['beleg_id'] = beleg['id']
            match['verbucht_utc'] = self._zeit()
            storage._save(storage.KASSE_PATH, self.FELD, daten)
            return dict(match)

    def anbieterpruefung_festhalten(self, *, transaktions_id, terminal,
                                  provider_status, checkout_id,
                                  provider_referenz, bemerkung=''):
        """Speichert eine READ-ONLY-Prüfung; bucht oder erstattet nichts.

        Ein unbekannter Status oder nicht stimmige Referenzen bleiben offen.
        Diese Prüfung kann keine externe Buchung bestätigen, wenn die
        lokale Referenz nicht eindeutig einem Provider-Checkout zuordenbar ist.
        """
        erlaubt = {'successful', 'failed', 'pending', 'unknown', 'cancelled'}
        if provider_status not in erlaubt:
            raise ValueError('Nicht unterstützter Providerstatus')
        if not str(provider_referenz or '').strip() or not str(checkout_id or '').strip():
            raise ValueError('Checkout-ID und bestätigte Anbieterreferenz fehlen')
        with storage.transaction():
            daten = self.alle()
            eintrag = next((e for e in daten if
                            e.get('transaktions_id') == str(transaktions_id) and
                            e.get('terminal') == str(terminal)), None)
            if eintrag is None:
                raise ZahlungsAbgleichKonflikt('Keine lokale Zahlung mit dieser Referenz')
            eintrag.setdefault('provider_pruefungen', []).append({
                'geprueft_utc': self._zeit(), 'checkout_id': str(checkout_id),
                'provider_status': provider_status,
                'provider_referenz': str(provider_referenz),
                'notiz': str(bemerkung)[:300],
            })
            # Der Belegstatus wird absichtlich NICHT verändert.
            storage._save(storage.KASSE_PATH, self.FELD, daten)
            return dict(eintrag)

    def pruefe_sumup_checkout(self, *, transaktions_id, terminal, reader_id,
                             checkout_id, client=None, merchant_code=None):
        """Fragt den schon EXISTIERENDEN Checkout per GET ab.

        Keine POST-Anfrage, keine Belastung, keine Erstattung. Bewusst ohne
        automatischen Belegabschluss. Für den Abgleich ist die konkrete
        Checkout-ID erforderlich, da Terminalbeleg und Provider-ID voneinander
        abweichen können. Fehlende eindeutige Referenz -> Konflikt.
        """
        from core import sumup
        if not str(reader_id or '').strip() or not str(checkout_id or '').strip():
            raise ValueError('Reader-ID und Checkout-ID erforderlich')
        if client is None:
            cfg = sumup.load_konfig()
            fehler = sumup.konfig_fehler(cfg)
            if fehler:
                raise ValueError(fehler)
            client = sumup.SumUpClient(cfg['api_key'])
            merchant_code = merchant_code or cfg['merchant_code']
        if not str(merchant_code or '').strip():
            raise ValueError('SumUp-Merchant-Code fehlt')
        check = client.get_checkout(merchant_code, reader_id, checkout_id)
        if not isinstance(check, dict):
            raise ZahlungsAbgleichKonflikt('Ungültige SumUp-Antwort')
        # Kein Treffer ohne belastbare Checkout-ID aus der API.
        result_id = str(check.get('id') or check.get('checkout_id') or '')
        if result_id != str(checkout_id):
            raise ZahlungsAbgleichKonflikt('SumUp meldet nicht die abgefragte Checkout-ID')
        status = str(check.get('status') or 'unknown').lower()
        if status not in ('successful', 'failed', 'pending', 'cancelled'):
            status = 'unknown'
        # Ein Provider-Betrag, soweit übertragen, muss genau dem lokal
        # erfassten Betrag entsprechen. Unklare Minor-Unit-Strukturen
        # führen ausdrücklich KEINE automatische Freigabe herbei.
        lokal = next((x for x in self.alle()
                       if x.get('transaktions_id') == str(transaktions_id)
                       and x.get('terminal') == str(terminal)), None)
        if lokal is None:
            raise ZahlungsAbgleichKonflikt('Lokale Terminalreferenz fehlt')
        total = check.get('total_amount') or {}
        if isinstance(total, dict) and 'value' in total:
            try: provider_cent = Decimal(str(total['value']))
            except (InvalidOperation,ValueError,TypeError):raise ZahlungsAbgleichKonflikt('Ungültiger Providerbetrag') from None
            if str(total.get('currency', '')) != 'EUR' or not provider_cent.is_finite() or provider_cent != lokal['betrag_cent']:
                raise ZahlungsAbgleichKonflikt('Providerbetrag oder Währung abweichend')
        return self.anbieterpruefung_festhalten(
            transaktions_id=transaktions_id, terminal=terminal,
            provider_status=status, checkout_id=checkout_id,
            provider_referenz=result_id,
            bemerkung='SumUp-Checkoutstatus nur lesend geprüft')

    def offene(self):
        """Für einen manuellen Abgleich mit Terminal/Provider nach Fehlern."""
        return self.alle(status='offen')
