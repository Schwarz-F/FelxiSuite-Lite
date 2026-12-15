"""Verbindliches Reiseangebot im *selben* Layout wie die Reiseplanung.

Anders als die laufend editierbare Planung wird jede Version inklusive
Reise-/Briefkopf-Snapshot einmalig gerendert und unveränderlich gespeichert.
"""
from datetime import datetime
from io import BytesIO

from pdfs.reisevergleich import build_reisevergleich_pdf


def render_angebot(angebot):
    """Vollständiges Reiseangebot inkl. Vergleichs-/Reisedaten und Annahme-Link."""
    daten = angebot.get('reise_snapshot') or {}
    firma = angebot.get('firma_snapshot') or {
        'name': angebot.get('firma'), 'adresse_zeilen': angebot.get('firma_adresse') or []}
    empfaenger = angebot.get('kunde_snapshot') or {
        'name': angebot.get('kunde') or angebot.get('kunde_mail'),
        'email': angebot.get('kunde_mail')}
    erzeugt = angebot.get('erstellt_utc')
    try:
        datum = datetime.fromisoformat(erzeugt).astimezone().strftime('%d.%m.%Y') if erzeugt else ''
    except (ValueError, TypeError, OverflowError):
        datum = ''
    stream = BytesIO()
    build_reisevergleich_pdf(
        stream,
        company=firma,
        recipient=empfaenger,
        meta={'nummer_label': 'Angebots-Nr.', 'nummer': angebot['nummer'], 'datum': datum},
        record=daten,
        verbindliches_angebot=angebot,
    )
    return stream.getvalue()
