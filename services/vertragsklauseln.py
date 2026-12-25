"""Standard- und eigene Klauseln: ein gemeinsamer JSON-Snapshot und ReportLab-Block."""
from copy import deepcopy
from functools import lru_cache
from html import escape, unescape
import re
from uuid import NAMESPACE_URL, uuid4, uuid5

# Die bisherigen 30 eigenen Klauseln passen auch nach Übernahme der vier
# eingebauten Abschnitte noch vollständig in den Entwurf.
MAX_ANZAHL = 34
MAX_TITEL = 160
MAX_TEXT = 8000
MAX_ABSAETZE = 210
_ABSATZTRENNER = re.compile(r"\n[ \t]*\n+")
PRAEFIX = "sortware-entwurfsklausel-"
_ID = re.compile(r"[0-9a-f]{32}\Z")
_MARKER = re.compile(r"\{\{\s*custom\.vertrag\.([a-z_]+)\s*\}\}")
_ABSCHLUSS = re.compile(r"(?:unterschriften?|unterzeichnung|signaturen?)", re.IGNORECASE)
_NUMMER = re.compile(r"^\s*§\s*[0-9]+(?:[.:])?\s*")


def _klartext(markup):
    return unescape(re.sub(r"<[^>]*>", "", re.sub(r"<br\s*/?>", "\n", markup, flags=re.I))).strip()


@lru_cache(maxsize=1)
def _standardabschnitte():
    """Nur bekannte, unveränderte eingebaute Abschnitte erkennen."""
    from integrations.reportlab_designer.vendor import vertrags_demo

    vorlage = vertrags_demo.modernes_layout()["story"]
    result = {}
    for i, kopf in enumerate(vorlage):
        props = kopf.get("props") or {}
        titel = _NUMMER.sub("", props.get("text", ""))
        if kopf["type"] != "heading" or titel == props.get("text") or _unterschrift(kopf):
            continue
        ende = i + 1
        while ende < len(vorlage) and vorlage[ende]["type"] == "paragraph":
            ende += 1
        absaetze = vorlage[i + 1:ende]
        if absaetze:
            ident = uuid5(NAMESPACE_URL, "sortware:dienstvertrag:standard:" + kopf["id"]).hex
            result[kopf["id"]] = (ident, titel, kopf, absaetze)
    return result



def _unveraenderte_standardabschnitte(spec):
    story = spec.get("story") or []
    standard = _standardabschnitte()
    bearbeitet = {stelle[0] for stelle in (spec.get("_vertrag_editor_gebundene_stellen") or [])
                   if isinstance(stelle, (tuple, list)) and stelle and isinstance(stelle[0], str)}

    def gleich(ist, soll):
        if ist.get("id") != soll["id"] or ist.get("type") != soll["type"] or ist.get("children"):
            return False
        props = dict(ist.get("props") or {})
        vorlage = dict(soll["props"])
        if ist["type"] == "heading":
            if not isinstance(props.get("text"), str):
                return False
            props["text"] = _NUMMER.sub("", props["text"])
            vorlage["text"] = _NUMMER.sub("", vorlage["text"])
            props.pop("vertragAbschnitt", None)
            vorlage.pop("vertragAbschnitt", None)
        return props == vorlage

    for i, node in enumerate(story):
        eintrag = standard.get(node.get("id"))
        if not eintrag:
            continue
        ident, titel, kopf, absaetze = eintrag
        ende = i + 1 + len(absaetze)
        kandidat = story[i:ende]
        if len(kandidat) != 1 + len(absaetze) or any(n.get("id") in bearbeitet for n in kandidat):
            continue
        if not all(gleich(ist, soll) for ist, soll in zip(kandidat, [kopf, *absaetze])):
            continue
        yield i, ende, kandidat, ident, titel, kopf, absaetze


def _anker_umlegen(klauseln, neue_anker):
    result = []
    for klausel in klauseln:
        vor = klausel.get("vor")
        while vor in neue_anker:
            vor = neue_anker[vor]
        result.append({**klausel, "vor": vor} if vor != klausel.get("vor") else klausel)
    return result


def standardklauseln_uebernehmen(spec, bisher):
    """Eingebaute Abschnitte verlustfrei in die Entwurfs-Klauseln überführen.

    Die Originalvorlage und alte Verträge auf dem Datenträger bleiben dabei
    unverändert. Abweichend gestaltete Gruppen und von Hand eingefügte
    Elemente werden nicht umgebaut. Eine eigene Klausel, die früher mitten
    in einem unveränderten Standardabschnitt landete, folgt ihm jetzt komplett.
    """
    from integrations.reportlab_designer.vendor.vertrags_demo import signaturblock_aus_altbestand
    modernisiert = signaturblock_aus_altbestand(spec)
    basis = entfernen(modernisiert)
    story = basis["story"]
    entfernte_ids, bloecke, neue_anker = set(), {}, {}
    vorhandene = {k["id"] for k in bisher}
    for i, ende, kandidat, ident, titel, kopf, absaetze in _unveraenderte_standardabschnitte(basis):
        # Bei einem bereits vorhandenen Klauselobjekt gilt dessen Text und
        # Platzierung. Nur die parallelen losen Originalknoten entfallen.
        if ident not in vorhandene:
            bloecke[kopf["id"]] = {
                "id": PRAEFIX + ident, "type": "keep_together", "children": [],
                "props": {"sortwareContractClause": True, "vertragKlauselTitel": titel,
                          "vertragKlauselText": "\n\n".join(_klartext(n["props"]["text"]) for n in absaetze)}}
        entfernte_ids.update(n["id"] for n in kandidat)
        nach = next((n["id"] for n in story[ende:] if n.get("id")), "__ende__")
        neue_anker.update((n["id"], nach) for n in kandidat[1:])
        if ident in vorhandene:
            neue_anker[kopf["id"]] = nach

    if not entfernte_ids:
        if modernisiert is not spec:
            return basis, entnehmen(einsetzen(basis, bisher))
        return spec, bisher

    umgelegt = _anker_umlegen(bisher, neue_anker)
    eingefuegt = einsetzen(basis, umgelegt)["story"]
    zusammen = [bloecke.get(n.get("id"), n) for n in eingefuegt
                if n.get("id") in bloecke or n.get("id") not in entfernte_ids]
    basis["story"] = [node for node in story if node.get("id") not in entfernte_ids]
    return basis, entnehmen({"story": zusammen})


def neue_klausel(titel="", text=""):
    return {"id": uuid4().hex, "titel": titel, "text": text}


def pruefen(klauseln, *, vollstaendig=True):
    """Prüft eigene Daten und übernimmt eine optionale Dokumentposition."""
    if not isinstance(klauseln, list) or len(klauseln) > MAX_ANZAHL:
        raise ValueError(f"Bitte höchstens {MAX_ANZAHL} Klauseln eintragen.")
    ergebnis, ids, absaetze = [], set(), 0
    for pos, klausel in enumerate(klauseln, 1):
        if not isinstance(klausel, dict):
            raise ValueError(f"Klausel {pos} ist ungültig.")
        ident, titel, text = (klausel.get(k) for k in ("id", "titel", "text"))
        if not isinstance(ident, str) or not _ID.fullmatch(ident) or ident in ids:
            raise ValueError(f"Klausel {pos} hat keine eindeutige Kennung.")
        if not isinstance(titel, str) or not isinstance(text, str):
            raise ValueError(f"Bitte Überschrift und Text für Klausel {pos} eintragen.")
        titel = titel.strip()
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if (len(titel) > MAX_TITEL or len(text) > MAX_TEXT or not all(c.isprintable() for c in titel)
                or any(not c.isprintable() and c not in "\n\t" for c in text)):
            raise ValueError(f"Klausel {pos}: Überschrift maximal {MAX_TITEL}, Text maximal {MAX_TEXT} Zeichen.")
        if vollstaendig and (not titel or not text):
            raise ValueError(f"Bitte in Klausel {pos} eine Überschrift und den Klauseltext eintragen.")
        absaetze += sum(bool(t.strip()) for t in _ABSATZTRENNER.split(text))
        if absaetze > MAX_ABSAETZE:
            raise ValueError(f"Bitte insgesamt höchstens {MAX_ABSAETZE} Klauselabsätze eintragen.")
        eintrag = {"id": ident, "titel": titel, "text": text}
        if "vor" in klausel:
            vor = klausel["vor"]
            if (not isinstance(vor, str) or not vor or len(vor) > 160
                    or not vor.isprintable() or ist_klauselknoten(vor)):
                raise ValueError(f"Klausel {pos}: ungültige Dokumentposition.")
            eintrag["vor"] = vor
        ergebnis.append(eintrag)
        ids.add(ident)
    return ergebnis


def ist_klauselknoten(ident):
    return isinstance(ident, str) and ident.startswith(PRAEFIX)


def entfernen(spec):
    """Entfernt nur durch die Vertragsmaske verwaltete Klauselknoten aus einer Kopie."""
    result = deepcopy(spec)

    def bereinigen_referenzen(wert):
        if isinstance(wert, dict):
            return {k: ([v for v in x if not ist_klauselknoten(v)] if k == "nodes" and isinstance(x, list)
                        else bereinigen_referenzen(x)) for k, x in wert.items()}
        if isinstance(wert, list):
            return [bereinigen_referenzen(x) for x in wert]
        return wert

    def bereinigen(nodes):
        bereinigt = []
        for node in nodes or []:
            kinder = bereinigen(node.get("children"))
            if ist_klauselknoten(node.get("id")):
                continue
            if "children" in node:
                node["children"] = kinder
            if node.get("type") == "table" and "data" in (node.get("props") or {}):
                node["props"]["data"] = bereinigen_referenzen(node["props"]["data"])
            bereinigt.append(node)
        return bereinigt

    result["story"] = bereinigen(result.get("story"))
    for name, nodes in (result.get("decorations") or {}).items():
        result["decorations"][name] = bereinigen(nodes)
    return result


def _text(text, *, felder=False):
    """Eigener Text ist kein ReportLab-Markup; nur bekannte Vertragsfelder binden."""
    def literal(fragment):
        return escape(fragment, quote=False).replace("{", "&#123;").replace("}", "&#125;").replace("\n", "<br/>")
    if not felder:
        return literal(text)
    from integrations.reportlab_designer.vendor.vertrags_demo import VERTRAGSFELDER, angaben_felder

    erlaubte = {key for key, *_ in (*VERTRAGSFELDER, *angaben_felder())}
    teile, position = [], 0
    for m in _MARKER.finditer(text):
        if m[1] not in erlaubte:
            continue
        teile.extend((literal(text[position:m.start()]), "{{custom.vertrag." + m[1] + "}}"))
        position = m.end()
    return "".join(teile) + literal(text[position:])


def _klausel_id(node):
    ident = node.get("id")
    if node.get("type") == "keep_together" and ist_klauselknoten(ident):
        roh = ident[len(PRAEFIX):]
        if _ID.fullmatch(roh):
            return roh
    return None


def entnehmen(spec):
    """Liest echte Klauseln samt Nachbaranker aus dem bearbeiteten Dokument."""
    ergebnis = []
    story = spec.get("story") or []
    for pos, node in enumerate(story):
        ident = _klausel_id(node)
        if not ident:
            continue
        props = node.get("props") or {}
        vor = next((n["id"] for n in story[pos + 1:] if n.get("id") and not ist_klauselknoten(n["id"])),
                   "__ende__")
        ergebnis.append({"id": ident, "titel": props.get("vertragKlauselTitel"),
                         "text": props.get("vertragKlauselText"), "vor": vor})
    return pruefen(ergebnis, vollstaendig=False)


def _unterschrift(node):
    if node.get("type") == "signature_block":
        return True
    if node.get("type") != "heading":
        return False
    props = node.get("props") or {}
    text = _NUMMER.sub("", str(props.get("text") or "")).strip()
    return bool(props.get("vertragUnterschrift") is True
                or _ABSCHLUSS.fullmatch(re.sub(r"<[^>]*>", "", text).strip().rstrip(":")))


def nummerieren(spec):
    """Nummeriert nur Vertragsabschnitte und eigene Klauseln im Lesefluss."""
    result = deepcopy(spec)
    nummer = 0

    def walk(nodes):
        nonlocal nummer
        for node in nodes:
            props = node.get("props") or {}
            ident = node.get("id") or ""
            text = props.get("text") or ""
            if node.get("type") == "heading" and isinstance(text, str):
                basis = _NUMMER.sub("", text)
                klausel = ist_klauselknoten(ident) and ident.endswith("-titel")
                if not klausel and _unterschrift(node):
                    props["text"] = basis
                elif klausel or basis != text or props.get("vertragAbschnitt") is True:
                    nummer += 1
                    props["text"] = f"§ {nummer}  {basis}"
            walk(node.get("children") or [])

    walk(result.get("story") or [])
    return result


def einsetzen(spec, klauseln):
    """Materialisiert verschiebbare Klauseln und ihre sichtbaren §-Nummern."""
    from integrations.reportlab_designer.vendor.vertrags_demo import signaturblock_aus_altbestand
    result = signaturblock_aus_altbestand(entfernen(spec))
    beschriftungen = [k for k in pruefen(klauseln, vollstaendig=False) if k["titel"] or k["text"]]
    # Ältere Entwürfe können die alte Basis und dieselben bereits in
    # Klauselobjekte überführten Abschnitte parallel gespeichert haben.
    vorhandene = {k["id"] for k in beschriftungen}
    alte_story, doppelte, neue_anker = result["story"], set(), {}
    for _, ende, kandidat, ident, *_ in _unveraenderte_standardabschnitte(result):
        if ident in vorhandene:
            nach = next((n["id"] for n in alte_story[ende:] if n.get("id")), "__ende__")
            doppelte.update(n["id"] for n in kandidat)
            neue_anker.update((n["id"], nach) for n in kandidat)
    if doppelte:
        result["story"] = [n for n in alte_story if n.get("id") not in doppelte]
        beschriftungen = _anker_umlegen(beschriftungen, neue_anker)
    styles = result.get("styles") or {}
    abschnittstil = {"style": "VertragAbschnitt"} if "VertragAbschnitt" in styles else {}
    textstil = {"style": "VertragText"} if "VertragText" in styles else {}

    def node(ident, art, text, props=None):
        return {"id": PRAEFIX + ident, "type": art,
                "props": {"text": text, **(props or {})}, "children": []}

    story = result["story"]
    anker = {n.get("id") for n in story if n.get("id")}
    standard = next((n["id"] for n in story if n.get("id") and _unterschrift(n)), "__ende__")
    alte_signaturanker = {n["props"]["_formerSignatureTableId"]:
        next((m["id"] for m in story[i + 1:] if m.get("id")), "__ende__")
        for i, n in enumerate(story) if n.get("type") == "signature_block"
        and (n.get("props") or {}).get("_formerSignatureTableId")}
    gruppen = {}
    standardtexte = {ident: [_n["props"]["text"] for _n in absaetze]
                      for ident, _, _, absaetze in _standardabschnitte().values()}
    for pos, klausel in enumerate(beschriftungen, 1):
        ident = klausel["id"]
        titel, text = klausel["titel"], klausel["text"]
        ziel = klausel.get("vor", standard)
        ziel = alte_signaturanker.get(ziel, ziel)
        if ziel != "__ende__" and ziel not in anker:
            ziel = standard
        kinder = [node(ident + "-titel", "heading", _text(titel or f"Klausel {pos}"),
                       {"level": 1, **abschnittstil})]
        rohtexte = standardtexte.get(ident, ())
        for nr, absatz in enumerate(a for a in _ABSATZTRENNER.split(text) if a.strip()):
            # Unveränderte Originale behalten Fettdruck und Variablen.
            # Bearbeitete Texte durchlaufen die übliche Klartext-Bindung.
            original = rohtexte[nr] if nr < len(rohtexte) else ""
            markup = original if original and _klartext(original) == absatz else _text(absatz, felder=True)
            kinder.append(node(ident + f"-text-{nr}", "paragraph", markup, textstil))
        gruppen.setdefault(ziel, []).append({
            "id": PRAEFIX + ident, "type": "keep_together", "children": kinder,
            "props": {"sortwareContractClause": True, "vertragKlauselTitel": titel, "vertragKlauselText": text},
        })
    result["story"] = [element for n in story for element in (*gruppen.get(n.get("id"), []), n)]
    result["story"].extend(gruppen.get("__ende__", []))
    return nummerieren(result)
