"""Shared document style defaults and numbering labels for DOCX layouts."""
import json
import os
import core.storage as _S

DEFAULT_DESIGN = {
    "accent": "#1e3d2f", "text_color": "#000000", "font": "Helvetica",
    "base_size": 9, "title_size": 20, "logo_mm": 40,
    "logo_pos": "links", "margin_mm": 20, "zebra": True,
    "zebra_color": "#f2f5f3", "show_grid": True,
    "grid_color": "#cccccc", "kopf_text": "", "schluss_text": "",
    "show_qr": True, "show_zahlung": True, "footer_align": "links",
}
FONT_MAP = {"Helvetica": ("Helvetica", "Helvetica-Bold"),
            "Times": ("Times-Roman", "Times-Bold"),
            "Courier": ("Courier", "Courier-Bold")}
NUMMER_LABEL = {"Kassenbon": "Beleg-Nr.", "Quittung": "Quittungs-Nr.",
                "Rechnung": "Rechnungs-Nr.", "Anforderung": "Rechnungs-Nr.",
                "Storno": "Storno-Nr."}
TITLE_MAP = {"Quittung": "Quittung", "Rechnung": "Rechnung",
             "Anforderung": "Zahlungsanforderung", "Storno": "Stornorechnung"}


def load_design():
    data = dict(DEFAULT_DESIGN)
    path = getattr(_S, "DESIGN_PATH")
    stored = _S.load_document(path, {})
    if isinstance(stored, dict):
        data.update(stored)
    return data


def save_design(data):
    path = getattr(_S, "DESIGN_PATH")
    _S.save_document(path, data)


DESIGN = load_design()
