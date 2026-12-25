"""Ausgabedokument für einen Nachtrag zu einer gespeicherten Vertragsfassung."""

from datetime import date
from html import escape

from .vendor.sortware_library import blank_spec
from .vendor.vertrags_demo import pdf_bytes


def pdf_nachtrag(werte, nachtrag, *, firma=None, ausgabe=None, empfaenger=None):
    def als_text(wert):
        return escape(wert).replace("{", "&#123;").replace("}", "&#125;")

    spec = blank_spec("Vertragsnachtrag")
    inhalt = [
        ("heading", "Nachtrag zum Dienstleistungsvertrag"),
        ("paragraph", f"Vertrag {{{{custom.vertrag.nummer}}}} · Bezug auf Fassung {nachtrag['basis_nummer']}"),
        ("paragraph", "Auftraggeber: {{custom.vertrag.auftraggeber}}"),
        ("paragraph", "Auftragnehmer: {{custom.vertrag.auftragnehmer}}"),
        ("heading", als_text(nachtrag["titel"])),
        ("paragraph", "Wirksam ab " + date.fromisoformat(nachtrag["wirksam_ab"]).strftime("%d.%m.%Y")),
        *[("paragraph", als_text(zeile)) for zeile in nachtrag["aenderung"].splitlines() if zeile.strip()],
        ("heading", "Unterschriften"),
        ("paragraph", "Auftraggeber _______________________  Auftragnehmer _______________________"),
    ]
    spec["story"] = [{"id": f"nachtrag-{i}", "type": typ, "props": {
        "text": text, **({"level": 1} if typ == "heading" and i else {})}}
        for i, (typ, text) in enumerate(inhalt)]
    return pdf_bytes(spec, werte, firma=firma, empfaenger=empfaenger,
                     ausgabe=(firma or {}).get("ausgabe") if ausgabe is None else ausgabe)
