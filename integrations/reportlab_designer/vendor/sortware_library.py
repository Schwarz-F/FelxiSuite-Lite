"""Versionierte, gemeinsam von Sortware und ReportLab Designer verwendete JSON-Bibliothek.

Absichtlich ohne Qt, Datenbank, FastAPI und Designer-Imports: Laden der Bibliothek
beeinflusst die Startzeit nicht. Es werden ausschließlich eigene Benutzerdateien
im dafür übergebenen Datenordner geändert; Systemvorlagen bleiben unberührt.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import copy
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

MAX_SPEC_BYTES = 5_000_000
MAX_NODES = 2000
_ID = re.compile(r"^[0-9a-f]{32}$")
BLOCKED_ELEMENTS = frozenset({"python", "raw_flowable", "code"})


class VorlagenFehler(ValueError):
    pass


class Versionskonflikt(VorlagenFehler):
    pass


def blank_spec(name="Neue Vorlage"):
    return {
        "version": "1.0", "name": name,
        "meta": {"title": name, "author": "", "subject": ""},
        "page": {"size": "A4", "orientation": "portrait", "columns": 1,
                 "margins": {"top": "20mm", "right": "15mm", "bottom": "20mm", "left": "15mm"},
                 "gutter": "6mm"},
        "build": {"compression": True, "pdf_version": "1.7", "toc": False},
        "fonts": [], "styles": {},
        "decorations": {"all": [], "first": [], "later": []},
        "story": [],
    }


def spec_pruefen(spec):
    """Keine frei ausführbaren Python-Flowables in gewöhnlichen Sortware-Vorlagen.

    Die Vorschau nutzt denselben Schutz. Andere Sortware-Builder und die
    TSE-/Kassenbeleg-Verarbeitung sind hiervon vollständig getrennt.
    """
    if not isinstance(spec, dict) or not isinstance(spec.get("page"), dict) or not isinstance(spec.get("story"), list):
        raise VorlagenFehler("Die Vorlage benötigt ein JSON-Objekt mit 'page' und 'story'.")
    raw = json.dumps(spec, ensure_ascii=False, allow_nan=False)
    if len(raw.encode("utf-8")) > MAX_SPEC_BYTES:
        raise VorlagenFehler("Vorlage zu groß (maximal 5 MB).")
    count = 0

    def visit(nodes, depth=0):
        nonlocal count
        if depth > 30 or not isinstance(nodes, list):
            raise VorlagenFehler("Ungültige oder zu tief verschachtelte Elemente.")
        for node in nodes:
            count += 1
            if count > MAX_NODES:
                raise VorlagenFehler("Vorlage enthält zu viele Elemente.")
            if not isinstance(node, dict):
                raise VorlagenFehler("Element muss ein JSON-Objekt sein.")
            if str(node.get("type", "")).lower() in BLOCKED_ELEMENTS:
                raise VorlagenFehler("Ausführbarer Python-Code ist in Sortware-Vorlagen gesperrt.")
            # Im Renderpfad können Dekorationen und Canvas-Elemente
            # auch über props.python freie Python-Anweisungen ausführen.
            props = node.get("props") or {}
            if not isinstance(props, dict):
                raise VorlagenFehler("Element-Eigenschaften sind ungültig.")
            if props.get("python") or props.get("expression") or props.get("imports"):
                raise VorlagenFehler("Ausführbare Python-Ausdrücke sind in Sortware-Vorlagen gesperrt.")
            visit(node.get("children") or [], depth + 1)

    visit(spec["story"])
    deco = spec.get("decorations") or {}
    if not isinstance(deco, dict):
        raise VorlagenFehler("Dekorationen sind ungültig.")
    for group in ("all", "first", "later"):
        visit(deco.get(group) or [])
    return copy.deepcopy(spec)


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_atomic(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".sortware-", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, ensure_ascii=False, indent=2)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@contextmanager
def _lock(path: Path):
    """Cross-process Sperre gegen konkurrierendes Speichern aus zwei Fenstern."""
    path.mkdir(parents=True, exist_ok=True)
    with open(path / ".vorlagen.lock", "a+b") as handle:
        handle.seek(0)
        if handle.tell() == 0 and not handle.read(1):
            handle.seek(0)
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class Bibliothek:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()

    def _catalog(self):
        path = self.root / "katalog.json"
        if not path.is_file():
            return {"schema": 1, "vorlagen": {}}
        with path.open(encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict) or not isinstance(raw.get("vorlagen"), dict):
            raise VorlagenFehler("Vorlagenkatalog ist beschädigt.")
        return raw

    def _spec_path(self, ident, revision):
        if not _ID.fullmatch(str(ident)) or not 1 <= int(revision) <= 999999:
            raise VorlagenFehler("Ungültige Vorlagen-ID oder Version.")
        return self.root / "versionen" / ident / f"v{int(revision):06d}.json"

    def liste(self, include_archived=False):
        entries = self._catalog()["vorlagen"].values()
        return sorted([copy.deepcopy(m) for m in entries if include_archived or not m.get("archiviert")],
                      key=lambda x: (x.get("name", "").casefold(), x.get("id", "")))

    def hole(self, ident, revision=None):
        m = self._catalog()["vorlagen"].get(str(ident))
        if not m or m.get("archiviert"):
            raise VorlagenFehler("Diese Vorlage ist nicht vorhanden.")
        rev = int(revision if revision is not None else m["revision"])
        if rev < 1 or rev > int(m["revision"]):
            raise VorlagenFehler("Unbekannte Vorlagenversion.")
        with self._spec_path(ident, rev).open(encoding="utf-8") as fh:
            spec = json.load(fh)
        return {"meta": copy.deepcopy(m), "revision": rev, "spec": spec}

    def anlegen(self, name, dokumenttyp="", unternehmen="", spec=None, eigentuemer="", *, builtin_key=""):
        name = str(name).strip()
        if not name or len(name) > 160:
            raise VorlagenFehler("Bitte einen Vorlagennamen bis 160 Zeichen angeben.")
        spec = spec_pruefen(spec or blank_spec(name))
        ident, now = uuid.uuid4().hex, _timestamp()
        meta = {"id": ident, "name": name, "dokumenttyp": str(dokumenttyp or ""),
                "unternehmen": str(unternehmen or ""), "eigentuemer": str(eigentuemer or ""),
                "revision": 1, "erstellt": now, "geaendert": now,
                "status": "Entwurf", "archiviert": False}
        with _lock(self.root):
            catalog = self._catalog()
            if builtin_key:
                aktiv = next((entry for entry in catalog["vorlagen"].values()
                              if entry.get("builtin_key") == builtin_key and not entry.get("archiviert")), None)
                if aktiv is not None:
                    return copy.deepcopy(aktiv)
                meta["builtin_key"] = str(builtin_key)
            _write_atomic(self._spec_path(ident, 1), spec)
            catalog["vorlagen"][ident] = meta
            _write_atomic(self.root / "katalog.json", catalog)
        return copy.deepcopy(meta)

    def speichern(self, ident, spec, erwartet=None):
        spec = spec_pruefen(spec)
        with _lock(self.root):
            catalog = self._catalog()
            meta = catalog["vorlagen"].get(str(ident))
            if not meta or meta.get("archiviert"):
                raise VorlagenFehler("Vorlage nicht gefunden.")
            if erwartet is None:
                raise Versionskonflikt("Die erwartete Vorlagenversion muss angegeben werden.")
            if int(erwartet) != int(meta["revision"]):
                raise Versionskonflikt("Die Vorlage wurde in einem anderen Fenster geändert. Bitte neu öffnen.")
            rev = int(meta["revision"]) + 1
            _write_atomic(self._spec_path(ident, rev), spec)
            meta.update(revision=rev, name=str(spec.get("name") or meta["name"])[:160], geaendert=_timestamp())
            _write_atomic(self.root / "katalog.json", catalog)
            return copy.deepcopy(meta)

    def duplizieren(self, ident, name=None):
        doc = self.hole(ident)
        spec = doc["spec"]
        spec["name"] = str(name or (doc["meta"]["name"] + " – Kopie"))
        return self.anlegen(spec["name"], doc["meta"].get("dokumenttyp", ""),
                           "", spec)

    def archivieren(self, ident):
        with _lock(self.root):
            catalog = self._catalog()
            meta = catalog["vorlagen"].get(str(ident))
            if not meta:
                raise VorlagenFehler("Vorlage nicht gefunden.")
            meta["archiviert"] = True
            meta["geaendert"] = _timestamp()
            _write_atomic(self.root / "katalog.json", catalog)

    def wiederherstellen(self, ident, revision):
        doc = self.hole(ident, revision)
        return self.speichern(ident, doc["spec"], erwartet=doc["meta"]["revision"])

# Diese Zuordnung ist opt-in, bleibt unabhängig von den vorhandenen
# Systemvorlagen und verändert weder Kassen-/TSE-Ausgabepfade noch deren Daten.
GESPERRTE_DOKUMENTTYPEN = frozenset({
    'Kassenbon', 'Kassenbeleg', 'Kassenabschluss', 'Kassenrechnung',
    'Kassenstorno', 'TSE', 'Z-Bon', 'Z-Bericht',
})


def _zuordnung_key(dokumenttyp, unternehmen):
    typ = str(dokumenttyp or '').strip()
    unternehmen = str(unternehmen or '').strip()
    if not typ or len(typ) > 120 or len(unternehmen) > 160:
        raise VorlagenFehler('Dokumenttyp und Unternehmen sind ungültig.')
    if (typ.casefold() in {t.casefold() for t in GESPERRTE_DOKUMENTTYPEN}
            or typ.lower().startswith(('tse', 'kasse'))):
        raise VorlagenFehler('Kassen-/TSE-Dokumente dürfen nicht umgestellt werden.')
    return typ + '\n' + unternehmen


def _zuordnungen(self):
    path = self.root / 'zuordnungen.json'
    if not path.is_file():
        return {}
    with path.open(encoding='utf-8') as handle:
        result = json.load(handle)
    if not isinstance(result, dict):
        raise VorlagenFehler('Die ReportLab-Zuordnungen sind beschädigt.')
    return result


def _vorlage_fuer(self, dokumenttyp, unternehmen=''):
    # Globale Vorlage pro Dokumenttyp. Vorhandene ältere Firmen-Zuordnungen
    # bleiben archiviert und können separat migriert werden.
    key = _zuordnung_key(dokumenttyp, '')
    mapping = self.zuordnungen()
    ident = mapping.get(key)
    if not ident:
        # Altbestand: Es gab früher getrennte Zuordnungen je Unternehmen.
        # Nur eine EINDEUTIGE Altzuordnung darf firmenübergreifend gelten;
        # bei mehreren verschiedenen Vorlagen muss die Person neu wählen.
        matches = {str(value) for oldkey, value in mapping.items()
                   if oldkey.split("\n", 1)[0] == str(dokumenttyp).strip()
                   and value}
        if len(matches) == 1:
            ident = next(iter(matches))
    if not ident:
        return None
    try:
        doc = self.hole(ident)
    except (VorlagenFehler, OSError):
        raise VorlagenFehler('Zugeordnete ReportLab-Vorlage wurde entfernt. Zuordnung bitte korrigieren.') from None
    return doc


def _zuordnen(self, ident, dokumenttyp, unternehmen=''):
    key = _zuordnung_key(dokumenttyp, '')
    with _lock(self.root):
        if ident:
            doc = self.hole(ident)
            meta = doc['meta']
            # Wie bei DOCX dürfen Vorlagen für verschiedene Dokumenttypen
            # verwendet werden. Der ursprüngliche Dokumenttyp ist nur Metadatum.
        mapping = self.zuordnungen()
        if ident:
            mapping[key] = str(ident)
        else:
            mapping.pop(key, None)
        _write_atomic(self.root / 'zuordnungen.json', mapping)


Bibliothek.zuordnungen = _zuordnungen
Bibliothek.vorlage_fuer = _vorlage_fuer
Bibliothek.zuordnen = _zuordnen
