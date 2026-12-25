'''Editable contract draft blocks; no signing, persistence, or legal validation.'''
from dataclasses import dataclass
from html import escape
import re
from uuid import uuid4

try:
    from . import vertrags_demo
except ImportError:  # standalone ReportLab desktop
    import vertrags_demo


@dataclass(frozen=True)
class Baustein:
    key: str
    titel: str
    text: str
    felder: tuple[str, ...] = ()


BAUSTEINE = (
    Baustein("parteien", "Vertragsparteien", "", ("auftraggeber", "auftragnehmer")),
    Baustein("leistung", "Leistungsumfang", "Der Leistungsumfang ergibt sich aus der nachstehenden Beschreibung. Die Parteien halten zugehörige Ergebnisse und Abgrenzungen gemeinsam fest.",
             ("leistung",)),
    Baustein("zeit", "Zeitraum und Termine", "Die Parteien stimmen die Meilensteine und die dafür erforderlichen Vorleistungen für den beschriebenen Zeitraum ab.",
             ("beginn", "ende")),
    Baustein("preis", "Vergütung und Fälligkeit",
             "Die Vergütung und der Zahlungstermin für die beschriebene Leistung sind nachfolgend festgehalten. Weitere vereinbarte Zahlungsdetails können hier aufgenommen werden.",
             ("preis", "faellig")),
    Baustein("mitwirkung", "Mitwirkung und Abstimmung",
             "Die Parteien benennen Ansprechpartner und vereinbaren, welche Informationen, Freigaben und Zugänge für die Durchführung erforderlich sind.",
             ("bearbeiter",)),
    Baustein("aenderungen", "Änderungen und Zusatzleistungen",
             "Die Parteien halten Änderungen des Leistungsumfangs und deren Auswirkungen auf Termine und Vergütung vor der Umsetzung gemeinsam fest."),
    Baustein("uebergabe", "Übergabe und Abschluss",
             "Die Ergebnisse werden an die benannten Ansprechpartner übergeben. Die Parteien halten Übergabemedium und übergebene Unterlagen gemeinsam fest."),
    Baustein("anlagen", "Anlagen und Bezug",
             "Die Parteien führen die zu diesem Auftrag vereinbarten Anlagen mit Titel und Versionsstand in der folgenden Übersicht auf."),
)
STANDARD_BAUSTEINE = frozenset({"parteien", "leistung", "zeit", "preis"})
FELDER = {"nummer": "Vertragsnummer", "auftraggeber": "Auftraggeber",
          "auftragnehmer": "Auftragnehmer", "leistung": "Vereinbarte Leistung",
          "beginn": "Beginn", "ende": "Ende", "preis": "Vergütung",
          "faellig": "Fälligkeit", "bearbeiter": "Issuer"}
assert set(FELDER) == {key for key, *_ in vertrags_demo.FELDER}


def _knoten(art, text, *, stufe=1):
    return {"id": "vertrag-" + uuid4().hex, "type": art,
            "props": {"text": text, **({"level": stufe} if art == "heading" else {})},
            "children": []}


KLAUSEL_TYP = "vertrag.dienstleistung.eigener_baustein"
_FELDMARKE = re.compile(r"\{\{\s*custom\.vertrag\.([a-z]+)\s*\}\}")


def eigene_bausteine(bibliothek):
    """Read only the separate clause documents in the caller's firm library."""
    result = []
    for meta in bibliothek.liste():
        if meta["dokumenttyp"] != KLAUSEL_TYP:
            continue
        spec = bibliothek.hole(meta["id"])["spec"]
        slot = next((node for node in spec["story"] if node.get("type") == "paragraph"), {})
        text = slot.get("props", {}).get("text", "")
        if isinstance(text, str) and text:
            result.append(Baustein("eigen:" + meta["id"], meta["name"], text))
    return tuple(result)


def eigenen_baustein_speichern(bibliothek, titel, text, *, erwartet=None):
    """Separately and revision-safely save one reusable clause, not the current template."""
    try:
        from .sortware_library import blank_spec
    except ImportError:
        from sortware_library import blank_spec

    titel = titel.strip()
    text = text.strip()
    if not titel or len(titel) > 80 or not text or len(text) > 8000 or any(not c.isprintable() for c in titel):
        raise ValueError("Bitte einen Namen (bis 80 Zeichen) und Text (bis 8.000 Zeichen) eingeben.")
    markers = _FELDMARKE.findall(text)
    rest = _FELDMARKE.sub("", text)
    if "{{" in rest or "}}" in rest or not set(markers) <= FELDER.keys():
        raise ValueError("Eigene Bausteine dürfen nur Platzhalter aus dem Vertragsfeld-Katalog enthalten.")
    spec = blank_spec(titel)
    spec["story"] = [_knoten("heading", escape(titel), stufe=0), _knoten("paragraph", text)]
    # Check that the paragraph is renderable with synthetic values only.
    vertrags_demo.pdf_bytes(spec, vertrags_demo.beispielwerte())
    if erwartet is not None:
        if erwartet["dokumenttyp"] != KLAUSEL_TYP:
            raise ValueError("Änderung nur für eigene Vertragsbausteine möglich.")
        return bibliothek.speichern(erwartet["id"], spec, erwartet=erwartet["revision"])
    return bibliothek.anlegen(titel, dokumenttyp=KLAUSEL_TYP, spec=spec)


def entwurf_bausteine(bausteine, felder, *, kompletter_text=False, eigene=()):
    '''Build fresh editable heading/paragraph nodes from the fixed field catalog.'''
    return _entwurf(BAUSTEINE + tuple(eigene), FELDER, bausteine, felder,
                    kompletter_text=kompletter_text, namensraum="vertrag", titel="Dienstleistungsvertrag")


def _entwurf(katalog, feldkatalog, bausteine, felder, *, kompletter_text, namensraum, titel):
    gewaehlte = frozenset(bausteine)
    felder = frozenset(felder)
    if not gewaehlte or not gewaehlte <= {modul.key for modul in katalog}:
        raise ValueError("Bitte mindestens einen gültigen Vertragsbaustein auswählen.")
    if not felder <= feldkatalog.keys():
        raise ValueError("Unbekanntes Vertragsfeld.")

    def variable(key):
        if namensraum == "reise" and key == "annahmelink":
            return '<link href="{{custom.reise.annahmelink}}">Angebot annehmen</link>'
        return feldkatalog[key] + ": {{custom." + namensraum + "." + key + "}}"

    story = []
    if kompletter_text:
        story.append(_knoten("heading", titel, stufe=0))
    if "nummer" in felder:
        story.append(_knoten("paragraph", variable("nummer")))
    for modul in katalog:
        if modul.key not in gewaehlte:
            continue
        story.append(_knoten("heading", escape(modul.titel), stufe=1))
        frei = [variable(key) for key in modul.felder if key in felder]
        if frei:
            story.extend(_knoten("paragraph", text) for text in frei)
        if modul.text or not frei:
            story.append(_knoten("paragraph", modul.text or "Vertragsparteien für diesen Entwurf ergänzen."))
    return story


REISE_TYP = "vertrag.reise"
REISE_FELDER = {"nummer": "Reisenummer", "kunde": "Reisender / Auftraggeber",
               "reiseziel": "Reiseziel", "reisezeit": "Reisezeitraum", "reisende": "Reisende",
               "leistung": "Reiseleistung", "preis": "Gesamtpreis",
               "gueltig_bis": "Gültig bis", "zahlung": "Zahlungsinformationen",
               "annahmelink": "Link zur Annahme"}
REISE_BAUSTEINE = (
    Baustein("parteien", "Reisende und Anbieter", "", ("kunde", "reisende")),
    Baustein("leistung", "Reiseleistung", "Die vorgesehene Reise und die enthaltenen Leistungen ergeben sich aus der folgenden Übersicht.", ("reiseziel", "reisezeit", "leistung")),
    Baustein("preis", "Preis und Zahlung", "Die Preis- und Zahlungsangaben beziehen sich auf die beschriebenen Reiseleistungen.", ("preis", "zahlung")),
    Baustein("annahme", "Gültigkeit und Annahme", "Für Rückfragen und Abstimmungen ist der Anbieter über die im Dokument angegebenen Kontaktdaten erreichbar.", ("gueltig_bis", "annahmelink")),
    Baustein("aenderungen", "Abstimmungen vor der Reise", "Die Beteiligten halten bestätigte Änderungen des Reiseablaufs und der enthaltenen Leistungen gemeinsam fest."),
    Baustein("anlagen", "Reiseunterlagen und Anlagen", "Hier werden die zugehörigen Reiseunterlagen und ergänzenden Hinweise aufgeführt."),
)
REISE_STANDARD = frozenset({"parteien", "leistung", "preis", "annahme"})


def vertragskatalog(dokumenttyp, bibliothek):
    if dokumenttyp == REISE_TYP:
        return REISE_BAUSTEINE, REISE_FELDER, REISE_STANDARD
    if dokumenttyp == vertrags_demo.TYP:
        return BAUSTEINE + eigene_bausteine(bibliothek), FELDER, STANDARD_BAUSTEINE
    return None


def designer_entwurf(dokumenttyp, bibliothek, bausteine, felder, *, ersetzen):
    katalog, feldkatalog, _ = vertragskatalog(dokumenttyp, bibliothek)
    reise = dokumenttyp == REISE_TYP
    story = _entwurf(katalog, feldkatalog, bausteine, felder, kompletter_text=ersetzen,
                     namensraum="reise" if reise else "vertrag",
                     titel="Reisevertrag" if reise else "Dienstleistungsvertrag")
    if reise and ersetzen and not any('href="{{custom.reise.annahmelink}}"' in n["props"]["text"]
                                    for n in story):
        story.append(_knoten("paragraph", '<link href="{{custom.reise.annahmelink}}">Angebot annehmen</link>'))
    return story
