"""Atomare Lagerbewegungen für Warenwirtschaft und POS."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import isfinite
from uuid import uuid4

from core import storage
from core.positionen_bearbeitung import ist_textposition
from core.record_operations import DatensatzKonflikt
from repositories.artikel_repository import ArtikelRepository


def _zahl(wert, feld):
    try:
        zahl = Decimal(str(wert))
    except InvalidOperation:
        raise ValueError(f"{feld} ist ungültig") from None
    if not zahl.is_finite() or not isfinite(float(zahl)):
        raise ValueError(f"{feld} muss endlich sein")
    return zahl


def _speicherbare_menge(menge):
    wert = float(menge)
    if not isfinite(wert) or Decimal(str(wert)) != menge:
        raise ValueError("Lagermenge kann nicht verlustfrei gespeichert werden")
    return wert


class LagerbewegungService:
    def __init__(self, repository=None):
        self.repository = repository or ArtikelRepository()

    @staticmethod
    def _menge(wert):
        menge = _zahl(wert, "Lagermenge")
        if menge <= 0:
            raise ValueError("Lagermenge muss positiv sein")
        _speicherbare_menge(menge)
        return menge

    @staticmethod
    def _orte():
        orte = storage._load(storage.WWS_PATH, "lagerorte", [])
        return {str(ort["id"]): ort.get("name", "") for ort in orte} or {"hl": "Hauptlager"}

    @staticmethod
    def _ort_pruefen(orte, wert):
        ort_id = str(wert)
        if ort_id not in orte:
            raise ValueError(f"Unbekannter Lagerort: {ort_id}")
        return ort_id

    @staticmethod
    def _bestand(art, orte):
        if art.get("bestand") is None:
            return None
        bestand = _zahl(art["bestand"], "Artikelbestand")
        bo = art.get("bestand_orte")
        if not isinstance(bo, dict):
            bo = {next(iter(orte)): bestand}
        else:
            bo = {str(k): _zahl(v or 0, "Lagerortbestand") for k, v in bo.items()}
        if bestand < 0 or any(v < 0 for v in bo.values()):
            raise ValueError("Ungültiger Lagerortbestand")
        if abs(sum(bo.values()) - bestand) > Decimal("0.00011"):
            raise ValueError("Bestandsabweichung zwischen Lagerorten und Gesamtbestand")
        return bo

    @staticmethod
    def _bestand_setzen(art, bo):
        art["bestand_orte"] = {ort: _speicherbare_menge(wert) for ort, wert in bo.items()}
        art["bestand"] = _speicherbare_menge(sum(bo.values(), Decimal(0)))

    @staticmethod
    def _einkaufspreis(wert):
        ek = _zahl(wert, "Einkaufspreis")
        if ek < 0:
            raise ValueError("Einkaufspreis darf nicht negativ sein")
        return ek

    @staticmethod
    def _journal(typ, art, delta, ek, info, ort, benutzer, *, ort_id, quelle=None):
        wert = delta * ek
        try:
            buchungswert = float(wert.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        except InvalidOperation:
            raise ValueError("Buchungswert liegt außerhalb des darstellbaren Bereichs") from None
        eintrag = {
            "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
            "typ": typ, "artikel": art["name"], "artikel_id": art.get("id"),
            "menge": _speicherbare_menge(delta), "wert": buchungswert,
            "info": info, "lagerort": ort, "lagerort_id": ort_id,
            "benutzer": benutzer or "System",
        }
        if quelle is not None:
            eintrag["quell_lagerort_id"] = quelle
        storage.append_array_item(storage.WWS_PATH, "journal", eintrag)

    def _artikel(self, name, artikel_id):
        if artikel_id:
            return self.repository.hole_id(artikel_id)
        return self.repository.hole(name)

    def _aendern(self, art, rev):
        if art.get("id"):
            self.repository.aendern_id(art["id"], art, rev)
        else:
            self.repository.aendern(art["name"], art, rev)

    @staticmethod
    def _delta(bo, ort_id, delta):
        vorher = bo.get(ort_id, Decimal(0))
        nachher = vorher + delta
        if nachher < 0:
            raise ValueError(f"Nicht genügend Bestand am Lagerort ({vorher:g} verfügbar)")
        bo[ort_id] = nachher

    def bewegung(self, name, delta, ort_id, *, typ, info="", ort_name="",
                 ek_preis=None, benutzer="System", unbegrenzt_umstellen=False,
                 neu_anlegen=False, artikel_id=None):
        delta = _zahl(delta, "Lagermenge")
        self._menge(abs(delta))
        with storage.transaction():
            orte = self._orte()
            ort_id = self._ort_pruefen(orte, ort_id)
            art, rev = self._artikel(name, artikel_id)
            if art is None:
                if artikel_id or not neu_anlegen or delta < 0:
                    raise ValueError("Artikel nicht gefunden")
                art = {"id": uuid4().hex, "name": name, "beschreibung": "",
                       "ek_preis": 0.0, "vk_preis": 0.0, "mwst": 19.0,
                       "bestand": 0.0, "bestand_orte": {}}
            elif art.get("bestand") is None and unbegrenzt_umstellen:
                art["bestand"] = 0.0
                art["bestand_orte"] = {}
            bo = self._bestand(art, orte)
            if bo is not None:
                self._delta(bo, ort_id, delta)
                for ort in orte:
                    bo.setdefault(ort, Decimal(0))
                self._bestand_setzen(art, bo)
            ek = self._einkaufspreis(ek_preis if ek_preis is not None else art.get("ek_preis") or 0)
            if ek_preis is not None:
                art["ek_preis"] = float(ek)
            if rev is None:
                self.repository.anlegen(art)
            elif bo is not None or ek_preis is not None:
                self._aendern(art, rev)
            self._journal(typ, art, delta, ek, info, ort_name or orte[ort_id],
                          benutzer, ort_id=ort_id)
            return art

    def umlagern(self, name, von, nach, menge, *, von_name="", nach_name="",
                  benutzer="System", artikel_id=None):
        menge = self._menge(menge)
        with storage.transaction():
            orte = self._orte()
            von = self._ort_pruefen(orte, von)
            nach = self._ort_pruefen(orte, nach)
            if von == nach:
                raise ValueError("Quell- und Ziellagerort müssen verschieden sein")
            art, rev = self._artikel(name, artikel_id)
            if art is None:
                raise DatensatzKonflikt("Artikel wurde gelöscht")
            bo = self._bestand(art, orte)
            if bo is None:
                raise ValueError("Unbegrenzt geführter Artikel kann nicht umgelagert werden")
            self._delta(bo, von, -menge)
            self._delta(bo, nach, menge)
            self._bestand_setzen(art, bo)
            self._aendern(art, rev)
            self._journal("Umlagerung", art, menge, Decimal(0),
                          f"{von_name or orte[von]} -> {nach_name or orte[nach]}",
                          nach_name or orte[nach], benutzer, ort_id=nach, quelle=von)
            return art

    def zaehlung_buchen(self, name, ort_id, soll, ist, *, typ="Inventur",
                        grund="", artikel_id=None, benutzer="System"):
        """Absolute Zählung gegen ursprünglichen Sollbestand, ohne Fremdbuchung zu verlieren."""
        soll = _zahl(soll, "Sollbestand")
        ist = _zahl(ist, "Istbestand")
        if min(soll, ist) < 0:
            raise ValueError("Bestand darf nicht negativ sein")
        _speicherbare_menge(ist)
        with storage.transaction():
            orte = self._orte()
            ort_id = self._ort_pruefen(orte, ort_id)
            art, _ = self._artikel(name, artikel_id)
            if art is None:
                raise DatensatzKonflikt("Artikel wurde gelöscht")
            bo = self._bestand(art, orte)
            if bo is None:
                raise ValueError("Artikel ist nicht bestandsgeführt")
            if bo.get(ort_id, Decimal(0)) != soll:
                raise DatensatzKonflikt("Bestand wurde zwischenzeitlich geändert. Bitte neu zählen.")
            if ist == soll:
                return False
            self.bewegung(name, _speicherbare_menge(ist - soll), ort_id,
                          typ=typ, info=f"Soll {soll:g} -> Ist {ist:g} – {grund}",
                          artikel_id=artikel_id, benutzer=benutzer)
            return True

    def lagerort_entfernen(self, ort_id, *, umbuchung_erlaubt=False, benutzer="System"):
        """Entfernt einen Lagerort samt Verteilung atomar, auch wenn er Hauptlager ist."""
        with storage.transaction():
            liste = storage._load(storage.WWS_PATH, "lagerorte", [])
            orte = self._orte()
            ort_id = self._ort_pruefen(orte, ort_id)
            rest = [o for o in liste if str(o["id"]) != ort_id]
            if not rest:
                raise ValueError("Mindestens ein Lagerort muss bleiben")
            ziel = str(rest[0]["id"])
            for gruppe in storage.load_gruppen():
                if any(it.get("reserviert_lagerort_id") == ort_id for it in gruppe.get("items",[])):
                    raise ValueError("Lagerort enthält noch Reservierungen offener Sammelgruppen")
            for art in self.repository.alle():
                bo = self._bestand(art, orte)
                if bo is None:
                    continue
                if ort_id not in bo:
                    continue
                menge = bo.pop(ort_id)
                if menge:
                    if not umbuchung_erlaubt:
                        raise ValueError("Lagerort enthält noch Bestand. Umbuchung bestätigen.")
                    self._delta(bo, ziel, menge)
                aktuell, rev = self._artikel(art["name"], art.get("id"))
                self._bestand_setzen(aktuell, bo)
                self._aendern(aktuell, rev)
                if menge:
                    self._journal("Umlagerung", aktuell, menge, Decimal(0),
                                  f"Lagerort entfernt: {orte[ort_id]} -> {orte[ziel]}",
                                  orte[ziel], benutzer, ort_id=ziel, quelle=ort_id)
            storage._save(storage.WWS_PATH, "lagerorte", rest)

    def _positionen_buchen(self, items, ort_id, *, typ, info, benutzer, nur_bestand=False):
        storno = typ == "Storno"
        with storage.transaction():
            orte = self._orte()
            ort_id = self._ort_pruefen(orte, ort_id)
            aktualisiert = []
            for item in items:
                name = str(item.get("name") or "").strip()
                if (item.get("text") == "Freitext" or not name
                        or (item.get("leerzeile") and ist_textposition(item))):
                    continue
                if _zahl(item.get("preis") or 0, "Positionspreis") < 0:
                    continue
                artikel_id = item.get("artikel_id")
                art, rev = self._artikel(name, artikel_id)
                if art is None and not artikel_id:
                    treffer = self.repository.gleicher_name(name)
                    if len(treffer) > 1:
                        raise DatensatzKonflikt(f"Mehrdeutige Artikelbezeichnung: {name}")
                    if treffer:
                        art, rev = self.repository.hole(treffer[0]["name"])
                if art is None:
                    if artikel_id:
                        raise DatensatzKonflikt(f"Artikel wurde gelöscht: {name}")
                    continue
                menge = self._menge(item.get("menge"))
                ek = self._einkaufspreis(art.get("ek_preis") or 0)
                bo = self._bestand(art, orte)
                if nur_bestand and bo is None:
                    continue
                delta = menge if storno else -menge
                zeilenort=self._ort_pruefen(orte,item.get("reserviert_lagerort_id") or ort_id) if storno else ort_id
                if bo is not None:
                    self._delta(bo, zeilenort, delta)
                    self._bestand_setzen(art, bo)
                    self._aendern(art, rev)
                self._journal(typ, art, delta,
                              ek, info, orte[zeilenort], benutzer, ort_id=zeilenort)
                if art["name"] not in aktualisiert:
                    aktualisiert.append(art["name"])
            return aktualisiert

    def pos_buchen(self, items, ort_id, info="", benutzer="System"):
        self._positionen_buchen(items, ort_id, typ="Verkauf (Kasse)", info=info, benutzer=benutzer)

    def dokument_buchen(self, items, ort_id, info="", benutzer="System"):
        return self._positionen_buchen(items, ort_id, typ="Verkauf", info=info,
                                      benutzer=benutzer, nur_bestand=True)

    def storno_rueckbuchen(self, items, ort_id="hl", info="Storno", benutzer="System"):
        return self._positionen_buchen(items, ort_id, typ="Storno", info=info,
                                      benutzer=benutzer, nur_bestand=True)

    def gruppen_korrektur(self, name, delta, ort_id, info="POS-Gruppe", *, artikel_id=None):
        if not delta:
            return
        with storage.transaction():
            self._ort_pruefen(self._orte(), ort_id)
            if not artikel_id and self.repository.hole(name)[0] is None:
                return
            typ = "Verkauf (Kasse)" if delta < 0 else "Korrektur (Kasse)"
            return self.bewegung(name, delta, ort_id, typ=typ, info=info, artikel_id=artikel_id)
