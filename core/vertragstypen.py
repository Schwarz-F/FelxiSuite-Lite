"""Registry helpers for ordinary contract types; travel retains its special workflow."""
from contextlib import contextmanager
from contextvars import ContextVar

from core.doktypen import doktyp, load_doktypen
from core.storage import data_dir
from core.auftragstypen import load_auftragstypen

DIENSTLEISTUNGSVERTRAG = "Dienstleistungsvertrag"
REISEVERTRAG = "Reisevertrag"
EIGENER_VERTRAG = "Eigener Vertrag"
# Established order types from the former setup; keep their written names.
_ALTE_VERTRAGSARTEN = {"ramenvertrag": "RV", "rahmenvertrag": "RV", "wartungsvertrag": "WV"}


_alt_snapshot = ContextVar("sortware_altvertrag_snapshot", default=None)


@contextmanager
def alt_auftragsarten_lesesnapshot():
    # A refresh is synchronous and may inspect thousands of orders; use one
    # lazily populated registry at most, scoped to this refresh and profile.
    token = _alt_snapshot.set({})
    try:
        yield
    finally:
        _alt_snapshot.reset(token)


def _auftragstypen():
    snapshot = _alt_snapshot.get()
    if snapshot is None:
        return load_auftragstypen()
    pfad = data_dir()
    if pfad not in snapshot:
        snapshot[pfad] = load_auftragstypen()
    return snapshot[pfad]


def _alte_vertragsart(name, cfg):
    return (name.strip().casefold() in _ALTE_VERTRAGSARTEN
            or str(cfg.get("art") or "").casefold() == "vertrag"
            or str(cfg.get("kategorie") or "").casefold() in ("vertrag", "verträge"))


def allgemeine_vertragstypen(*, nur_aktive=True):
    """Use existing type configuration; do not invent entries or alter stored records."""
    dokumenttypen = {name: cfg for name, cfg in load_doktypen().items()
                     if name.strip().casefold() != REISEVERTRAG.casefold() and cfg.get("art") == "vertrag"}
    typen = {name: cfg for name, cfg in dokumenttypen.items()
             if not nur_aktive or (cfg.get("aktiv", True) and not cfg.get("intern"))}
    registriert = {name.strip().casefold() for name in dokumenttypen}
    for name, cfg in _auftragstypen().items():
        if (name.strip().casefold() != REISEVERTRAG.casefold() and _alte_vertragsart(name, cfg)
                and (not nur_aktive or (cfg.get("aktiv", True) and not cfg.get("intern")))
                and name.strip().casefold() not in registriert):
            prefix = cfg.get("prefix") or _ALTE_VERTRAGSARTEN.get(name.strip().casefold(), "V")
            typen[name] = {**cfg, "art": "vertrag", "prefix": prefix, "historische_auftragsart": True}
            registriert.add(name.strip().casefold())
    if not any(name.casefold() == EIGENER_VERTRAG.casefold() for name in dokumenttypen):
        typen.setdefault(EIGENER_VERTRAG, {"art": "vertrag", "aktiv": True, "prefix": "EV"})
    return dict(sorted(typen.items(), key=lambda item: (
        item[0] != DIENSTLEISTUNGSVERTRAG, item[0].casefold()
    )))


def vertragstyp_erlaubt(typ):
    return typ in allgemeine_vertragstypen()


def vertragsart_fuer_beleg(record):
    """Classify old order rows by historic type; never convert their payload."""
    typ = record.get("typ", "")
    if typ in (REISEVERTRAG, EIGENER_VERTRAG):
        return typ
    if typ == "Bestellung":
        art = str(record.get("auftragsart") or "").strip()
        if art and art not in ("Bestellung", "Auftrag", "Abonnement"):
            if art.casefold() in _ALTE_VERTRAGSARTEN or art.casefold() == EIGENER_VERTRAG.casefold():
                return art
            if (doktyp(art).get("art") == "vertrag"
                    or _alte_vertragsart(art, _auftragstypen().get(art, {}))):
                return art
        return ""
    return typ if typ and doktyp(typ).get("art") == "vertrag" else ""


def vertragstyp_titel(typ):
    cfg = allgemeine_vertragstypen(nur_aktive=False).get(typ, {})
    titel = str(cfg.get("pdf_titel") or "").strip()
    if not titel or titel == DIENSTLEISTUNGSVERTRAG:
        titel = typ
    return titel

