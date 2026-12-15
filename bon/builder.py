"""Zentrale Weiche: baut den Bon in der eingestellten Druckersprache."""
import platform

from bon.epl import build_epl_bytes
from bon.zpl import build_zpl_bytes


def _drucker_sprache():
    """Liest 'drucker_sprache' aus den Einstellungen (epl oder zpl)."""
    try:
        from settings import load_settings, DEFAULT_SPRACHE
        return load_settings(include_secrets=False).get("drucker_sprache", DEFAULT_SPRACHE).lower()
    except ImportError:
        return "zpl" if platform.system() == "Darwin" else "epl"


def build_bon_bytes(header_lines, items, footer_lines, logo_path=None,
                    zahlung=None, qr_path=None, kasse_info=None,
                    instructions=None, doc_typ=None, doc_meta=None):
    """Delegiert an build_zpl_bytes (LP 2824 Plus) oder build_epl_bytes
    (LP 2824). Reicht kasse_info (Trinkgeld, Kartendaten, Rückgeld, TSE)
    und optional eine fertige Instruktionsliste durch."""
    if _drucker_sprache() == "zpl":
        return build_zpl_bytes(header_lines, items, footer_lines,
                               logo_path, zahlung, qr_path, kasse_info,
                               instructions=instructions, doc_typ=doc_typ, doc_meta=doc_meta)
    return build_epl_bytes(header_lines, items, footer_lines,
                           logo_path, zahlung, qr_path, kasse_info,
                           instructions=instructions, doc_typ=doc_typ, doc_meta=doc_meta)


def build_custom_bon_bytes(instructions):
    """Custom-Bon (Bondesigner) direkt aus einer Instruktionsliste drucken.
    Wird von tabs/bondruck_tab.py (Designer-Modus) verwendet."""
    fn = build_zpl_bytes if _drucker_sprache() == "zpl" else build_epl_bytes
    return fn([], [], [], instructions=instructions)