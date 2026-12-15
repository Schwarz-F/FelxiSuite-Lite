"""GoBD-Kassenbuch: append-only, SHA-256-Hash-Kette, TSE-Simulation."""
import json
import hashlib
from datetime import datetime

from core import storage as _S
from core.storage import _load, _save


def _eintrag_hash(e):
    payload = json.dumps({k: e.get(k) for k in
                          ("lfd_nr", "zeit", "typ", "betrag", "saldo", "info",
                           "stueckelung", "bon_nr", "prev_hash")},
                         sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _migriere_kassenbuch(buch):
    """Ergänzt Alt-Einträge (vor Einführung der Hash-Kette) um lfd_nr,
    prev_hash und hash. Migrierte Einträge werden markiert."""
    if not buch or all("hash" in e for e in buch):
        return buch, False
    prev = "0" * 64
    for i, e in enumerate(buch):
        e.setdefault("lfd_nr", i + 1)
        e.setdefault("stueckelung", {})
        e.setdefault("bon_nr", e.get("bon_nr"))
        e.setdefault("info", e.get("info", ""))
        if "hash" not in e:
            e["prev_hash"] = prev
            e["migriert"] = True   # Kennzeichnung: nachträglich gesichert
            e["hash"] = _eintrag_hash(e)
        prev = e["hash"]
    return buch, True


def load_kassenbuch():
    buch = _load(_S.KASSE_PATH, "kassenbuch", [])
    buch, migriert = _migriere_kassenbuch(buch)
    if migriert:
        _save(_S.KASSE_PATH, "kassenbuch", buch)
    return buch


def kassenbuch_eintrag(typ, betrag, saldo, info="", stueckelung=None, bon_nr=None):
    with _S.transaction():
        buch = load_kassenbuch()
        prev_hash = buch[-1].get("hash", "0" * 64) if buch else "0" * 64
        eintrag = {"lfd_nr": len(buch) + 1,
                   "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                   "typ": typ, "betrag": round(betrag, 2), "saldo": round(saldo, 2),
                   "info": info, "stueckelung": stueckelung or {},
                   "bon_nr": bon_nr, "prev_hash": prev_hash}
        eintrag["hash"] = _eintrag_hash(eintrag)
        buch.append(eintrag)
        _S.append_array_item(_S.KASSE_PATH, "kassenbuch", eintrag)
        return eintrag


def kassenbuch_verifizieren():
    """Prüft die Hash-Kette. Rückgabe: (ok, fehler_nr, anzahl_migriert)."""
    buch = load_kassenbuch()
    prev = "0" * 64
    migriert = 0
    for e in buch:
        if e.get("migriert"):
            migriert += 1
        if e.get("prev_hash") != prev or _eintrag_hash(e) != e.get("hash"):
            return False, e.get("lfd_nr"), migriert
        prev = e["hash"]
    return True, None, migriert


import base64

class TSESimulation:
    SERIENNUMMER = "9c2e5f4a-0000-4b8e-a1c3-devsim000001"

    @staticmethod
    def sign(bon_nr, betrag, zahlart):
        with _S.transaction():
            counter = _S._db.read_integer_field(_S.KASSE_PATH, "tse_counter", 0) + 1
            _S._db.write_integer_field(_S.KASSE_PATH, "tse_counter", counter)
        start = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        payload = (f"{TSESimulation.SERIENNUMMER}|{counter}|{bon_nr}|"
                   f"{betrag:.2f}|{zahlart}|{start}")
        sig = base64.b64encode(
            hashlib.sha256(payload.encode()).digest()).decode()[:44]
        return {"tse_seriennummer": TSESimulation.SERIENNUMMER,
                "transaktionsnummer": counter,
                "signatur_zaehler": counter,
                "start_zeit": start,
                "ende_zeit": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "signatur": sig,
                "simuliert": True}   # bleibt im Datensatz, wird NICHT gedruckt