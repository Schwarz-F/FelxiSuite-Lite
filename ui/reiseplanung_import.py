"""Background metadata import, keeps all travel form values user-editable."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import re

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QLabel, QLineEdit, QFileDialog, QInputDialog

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='hotel-links')
_MONEY_RE = re.compile(r'(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})|\d+(?:,\d{1,2})?)\s*(EUR|€|USD|\$|GBP|CHF)?', re.I)


def _parse_date(value):
    text = (value or '').strip()
    if not text:
        return ''
    for fmt in ('%Y-%m-%d', '%d.%m.%Y', '%d.%m.%y'):
        try:
            return datetime.strptime(text, fmt).strftime('%Y-%m-%d')
        except ValueError:
            pass
    return text


def _currency_symbol(code):
    mapping = {'€': 'EUR', '$': 'USD'}
    return mapping.get((code or '').strip(), (code or '').strip().upper())


def _amounts(text):
    result = []
    for number, curr in _MONEY_RE.findall(text or ''):
        cleaned = number.replace(' ', '').replace('.', '').replace(',', '.')
        try:
            value = float(cleaned)
        except ValueError:
            continue
        result.append((value, _currency_symbol(curr), number))
    return result


def _first_amount(text):
    values = _amounts(text)
    return values[0] if values else None


def _contains_any(text, *needles):
    source = (text or '').casefold()
    return any(n.casefold() in source for n in needles)


def _contains_phrase(text, positive, negative=()):
    source = (text or '').casefold()
    if any(n.casefold() in source for n in negative):
        return False
    return any(p.casefold() in source for p in positive)


def _extract_anbieter(values, fallback_link=''):
    condition_text = values.get('bedingungen', '')
    for line in condition_text.splitlines():
        if line.lower().startswith('anbieter:'):
            return line.split(':', 1)[1].strip()
    source = values.get('quelle') or fallback_link
    return source.split('/')[2] if '://' in source else source


def _is_generic_marketing_text(text):
    text = str(text or '').strip()
    if not text:
        return False
    folded = text.casefold()
    patterns = (
        'entdecken sie unsere angebote', 'ob sie mit oder ohne kinder reisen',
        'wir haben das beste hotel für sie', 'bestes hotel für sie',
        'discover our offers', 'we have the best hotel for you',
    )
    return any(p in folded for p in patterns)


def _clean_offer_description(text):
    if _is_generic_marketing_text(text):
        return ''
    lines = []
    for raw in str(text or '').splitlines():
        line = raw.strip()
        if not line:
            continue
        if _is_generic_marketing_text(line):
            continue
        if line not in lines:
            lines.append(line)
    return '\n'.join(lines)[:1200]


def _host_from_link(link):
    try:
        from urllib.parse import urlsplit
        return (urlsplit(str(link or '')).hostname or '').lower()
    except Exception:
        return ''


def _is_reference_offer_line(line):
    return _contains_any(line, 'referenzpreis', 'preisindikator', 'unverifizierter url-wert')


def _infer_tui_board(board_code):
    code = str(board_code or '').strip().upper()
    mapping = {
        'BB': 'Frühstück', 'HB': 'Halbpension', 'FB': 'Vollpension',
        'AI': 'All Inclusive', 'AO': 'Ohne Verpflegung', 'RO': 'Ohne Verpflegung',
    }
    return mapping.get(code, '')


def _build_structured_values(values, selected_tariff, link=''):
    details = _clean_offer_description(values.get('details', '') or '')
    cond = values.get('bedingungen', '') or ''
    offer = values.get('angebot', '') or ''
    host = _host_from_link(link)
    tariff = selected_tariff or {}
    basis_text = str(tariff.get('bezug') or '')
    price_text = str(tariff.get('preis') or '')
    tariff_text = '\n'.join(filter(None, [tariff.get('name', ''), tariff.get('zimmer', ''), price_text, basis_text, tariff.get('bedingungen', '')]))
    all_text = '\n'.join(filter(None, [details, cond, offer, tariff_text]))
    # On a multi-tariff page, only the explicitly selected tariff establishes
    # its price, included services and conditions; general text may describe a
    # different option. General hotel/date metadata remains available.
    tarif_leistungen = tariff_text if tariff else all_text
    preis_quelle = tariff_text if tariff else offer
    reisezeitraum = values.get('reisezeitraum') or {}

    anreise = _parse_date(reisezeitraum.get('reise.beginn') or '')
    abreise = _parse_date(reisezeitraum.get('reise.ende') or '')
    if not anreise:
        m = re.search(r'Anreise\D+((?:\d{2}\.\d{2}\.\d{4})|(?:\d{4}-\d{2}-\d{2}))', all_text, re.I)
        anreise = _parse_date(m.group(1)) if m else ''
    if not abreise:
        m = re.search(r'Abreise\D+((?:\d{2}\.\d{2}\.\d{4})|(?:\d{4}-\d{2}-\d{2}))', all_text, re.I)
        abreise = _parse_date(m.group(1)) if m else ''
    nights_match = re.search(r'(\d+)\s+(?:Nacht|Nächte)', all_text, re.I)
    persons_match = re.search(r'(\d+)\s*(?:Person|Erwachsene|Gast|Gäste|Reisende)', all_text, re.I)
    rooms_match = re.search(r'(\d+)\s*(?:Zimmer|Room)', all_text, re.I)

    preis_pro_nacht = ''
    gesamtpreis = ''
    preis_pro_person = ''
    referenzpreis = ''
    waehrung = ''
    preisbasis = ''
    preis_status = 'Unverifiziert'

    if price_text:
        amount = _first_amount(price_text)
        if amount:
            waehrung = amount[1] or waehrung
        if 'tui.' in host and not basis_text.strip():
            referenzpreis = price_text
            preisbasis = 'Referenzpreis'
        elif _contains_any(basis_text, 'nacht', 'night'):
            preis_pro_nacht = price_text
            preisbasis = basis_text or 'pro Nacht'
        elif _contains_any(basis_text, 'gesamt', 'total', 'aufenthalt', 'stay'):
            gesamtpreis = price_text
            preisbasis = basis_text or 'Gesamtpreis'
        elif _contains_any(basis_text, 'person'):
            preisbasis = basis_text or 'pro Person'
            preis_pro_person = price_text
        elif _contains_any(basis_text, 'referenz', 'indikator', 'ab '):
            preisbasis = basis_text or 'Referenzpreis'
            referenzpreis = price_text
        else:
            if 'tui.' in host or _contains_any(price_text, 'referenzpreis', 'preisindikator'):
                referenzpreis = price_text
                preisbasis = basis_text or 'Referenzpreis'
            else:
                gesamtpreis = price_text
                preisbasis = basis_text or 'Angebotspreis'
        preis_status = 'Öffentlich ausgewiesener Tarif'

    for line in preis_quelle.splitlines():
        if not gesamtpreis and _contains_any(line, 'gesamt', 'gesamtpreis', 'total', 'endpreis'):
            amount = _first_amount(line)
            if amount:
                gesamtpreis = f'{amount[2]} {amount[1]}'.strip()
                waehrung = waehrung or amount[1]
                preisbasis = preisbasis or 'Gesamtpreis'
        if not preis_pro_nacht and _contains_any(line, 'pro nacht', 'per night', 'nachtpreis'):
            amount = _first_amount(line)
            if amount:
                preis_pro_nacht = f'{amount[2]} {amount[1]}'.strip()
                waehrung = waehrung or amount[1]
                preisbasis = preisbasis or 'pro Nacht'
        if not referenzpreis and not gesamtpreis and not preis_pro_nacht and _contains_any(line, 'referenzpreis', 'preisindikator', 'ab ') and 'gesamt' not in line.casefold():
            amount = _first_amount(line)
            if amount:
                referenzpreis = f'{amount[2]} {amount[1]}'.strip()
                waehrung = waehrung or amount[1]
                preisbasis = preisbasis or 'Referenzpreis'

    if not waehrung:
        found = (_first_amount(tariff_text) if tariff else
                 _first_amount(offer) or _first_amount(details) or _first_amount(cond))
        if found:
            waehrung = found[1]

    breakfast_yes = _contains_phrase(tarif_leistungen, ('frühstück', 'breakfast included', 'boardcode=bb'), ('ohne frühstück', 'breakfast not included', 'frühstück nicht'))
    breakfast_no = _contains_any(tarif_leistungen, 'ohne frühstück', 'breakfast not included', 'frühstück nicht')
    breakfast = bool(breakfast_yes and not breakfast_no)

    from core.reise_stornofrist import stornofrist
    frist = stornofrist(tariff.get('bedingungen') if tariff else "\n".join((cond, offer)))

    structured = {
        'anbieter': _extract_anbieter(values, link),
        'stornierbar_bis': frist,
        'name': values.get('name', ''),
        'adresse': '',
        'zimmer': tariff.get('zimmer', ''),
        'tarif': tariff.get('name', ''),
        'anreise': anreise,
        'abreise': abreise,
        'naechte': nights_match.group(1) if nights_match else '',
        'personen': persons_match.group(1) if persons_match else '',
        'zimmeranzahl': rooms_match.group(1) if rooms_match else '',
        'preis_pro_nacht': preis_pro_nacht,
        'preis_pro_person': preis_pro_person,
        'referenzpreis': referenzpreis,
        'gesamtpreis': gesamtpreis,
        'waehrung': waehrung,
        'steuern_gebuehren': ('zusätzliche Gebühren/Steuern prüfen' if _contains_any(tarif_leistungen, 'nicht enthalten', 'zzgl.', 'zusätzliche gebühren', 'excludes taxes', 'not included')
                              else 'inklusive' if _contains_any(tarif_leistungen, 'inkl. steuern', 'inklusive steuern', 'inkl. gebühren', 'inklusive gebühren') else ''),
        'preisbasis': preisbasis,
        'preis_status': preis_status,
        'fruehstueck': breakfast,
        'halbpension': _contains_any(tarif_leistungen, 'halbpension', 'half board'),
        'vollpension': _contains_any(tarif_leistungen, 'vollpension', 'full board'),
        'all_inclusive': _contains_any(tarif_leistungen, 'all inclusive'),
        'kostenlose_stornierung': _contains_phrase(tarif_leistungen, ('kostenlose stornierung', 'free cancellation', 'kostenfrei stornierbar', 'kostenlos stornierbar'), ('nicht erstattbar', 'non-refundable', 'non refundable', 'keine kostenlose stornierung', 'nicht kostenlos stornierbar', 'no free cancellation', 'not free cancellation')),
        'umbuchbar': _contains_any(tarif_leistungen, 'umbuchbar', 'flexibel umbuchen', 'rebook'),
        'jetzt_zahlen': _contains_any(tarif_leistungen, 'jetzt zahlen', 'pay now', 'prepaid', 'vorauszahlung'),
        'spaeter_zahlen': _contains_any(tarif_leistungen, 'später zahlen', 'spater zahlen', 'pay later', 'später bezahlen', 'spater bezahlen'),
        'nicht_erstattbar': _contains_any(tarif_leistungen, 'nicht erstattbar', 'non-refundable', 'non refundable'),
        'verfuegbarkeit': 'Unverbindlich / beim Anbieter prüfen',
        'kurzbeschreibung': (details or '').strip()[:1200],
        'vergleich_notiz': '',
        'import_diagnose': '\n'.join(line for line in cond.splitlines() if line.strip())[:1800],
    }

    if 'tui.' in host and not tariff and not structured['referenzpreis']:
        amount = _first_amount(offer)
        if amount and _is_reference_offer_line(offer):
            structured['referenzpreis'] = f'{amount[2]} {amount[1]}'.strip()
            structured['waehrung'] = structured['waehrung'] or amount[1]
            structured['preisbasis'] = structured['preisbasis'] or 'Referenzpreis'
            structured['preis_status'] = 'Unverifiziert'
            if structured['gesamtpreis'] == structured['referenzpreis']:
                structured['gesamtpreis'] = ''
    tui_board = ''
    if 'tui.' in host:
        m = re.search(r'[?&]boardCode=([^&#]+)', link or '', re.I)
        tui_board = _infer_tui_board(m.group(1) if m else '')
    if tui_board == 'Frühstück':
        structured['fruehstueck'] = True
    elif tui_board == 'Halbpension':
        structured['halbpension'] = True
    elif tui_board == 'Vollpension':
        structured['vollpension'] = True
    elif tui_board == 'All Inclusive':
        structured['all_inclusive'] = True
    breakfast_no = breakfast_no or (tui_board == 'Ohne Verpflegung')
    if structured['all_inclusive']:
        structured['verpflegung'] = 'All Inclusive'
    elif structured['vollpension']:
        structured['verpflegung'] = 'Vollpension'
    elif structured['halbpension']:
        structured['verpflegung'] = 'Halbpension'
    elif structured['fruehstueck']:
        structured['verpflegung'] = 'Frühstück'
    elif breakfast_no:
        structured['verpflegung'] = 'Ohne Verpflegung'
    structured['kurzbeschreibung'] = _clean_offer_description(structured['kurzbeschreibung'])

    badges = []
    if structured['fruehstueck']:
        badges.append('Frühstück inklusive')
    elif breakfast_no:
        badges.append('ohne Frühstück')
    if structured['kostenlose_stornierung']:
        badges.append('kostenlose Stornierung')
    if structured['spaeter_zahlen']:
        badges.append('später zahlen')
    if structured['jetzt_zahlen']:
        badges.append('jetzt zahlen')
    if structured['nicht_erstattbar']:
        badges.append('nicht erstattbar')
    summary = []
    if structured['zimmer']:
        summary.append('Zimmer: ' + structured['zimmer'])
    if structured['tarif']:
        summary.append('Tarif: ' + structured['tarif'])
    prices = ' · '.join(x for x in [structured['preis_pro_nacht'], structured['preis_pro_person'], structured['referenzpreis'], structured['gesamtpreis']] if x)
    if prices:
        summary.append(prices)
    if badges:
        summary.append(', '.join(badges))
    structured['vergleich_notiz'] = '\n'.join(summary)

    compact_offer = []
    if structured['gesamtpreis']:
        compact_offer.append('Gesamtpreis: ' + structured['gesamtpreis'])
    if structured['preis_pro_nacht']:
        compact_offer.append('Preis pro Nacht: ' + structured['preis_pro_nacht'])
    if structured['preis_pro_person']:
        compact_offer.append('Preis pro Person: ' + structured['preis_pro_person'])
    if structured['referenzpreis']:
        compact_offer.append('Referenzpreis: ' + structured['referenzpreis'])
    if structured['preisbasis']:
        compact_offer.append('Basis: ' + structured['preisbasis'])
    values['angebot'] = '\n'.join(compact_offer)
    values['bedingungen'] = ', '.join(badges) if badges else 'Leistungen und Bedingungen beim Anbieter prüfen.'
    values['details'] = structured['kurzbeschreibung']
    return structured


def _apply_structured(editor, index, structured):
    """Ergänzt Daten, ohne manuelle oder bereits geprüfte Angaben zu ersetzen."""
    for key, value in structured.items():
        target = f'hotel{index}.{key}'
        if value not in (None, '') and not str(editor._zielwert(target)).strip():
            editor._ziel_setzen(target, value)


def reise_import_aktion(editor, _layout):
    """Verarbeitet nur bewusst bearbeitete Links und explizit gewählte PDFs."""
    from shiboken6 import isValid
    from ui.shell import svg_icon

    panel = editor._hotel_panel
    timer = QTimer(panel)
    timer.setInterval(120)
    felder, jobs = {}, {}
    offen = True

    def stop():
        nonlocal offen
        offen = False
        timer.stop()
        for future, *_ in jobs.values():
            future.cancel()
        jobs.clear()

    def aktuell(i, feld, revision, link):
        eingabe = feld['eingabe']
        return (offen and isValid(panel) and getattr(editor, '_hotel_panel', None) is panel
                and i in panel.ids and isValid(eingabe) and eingabe.isEnabled()
                and feld['revision'] == revision and eingabe.text().strip() == link)

    def meldung(feld, text):
        status = feld['status']
        if not isValid(status):
            return
        status.setText(text)
        feld['form'].setRowVisible(status, bool(text))

    def starten(i, feld, pdf=None):
        eingabe = feld['eingabe']
        revision, link = feld['revision'], eingabe.text().strip()
        if not aktuell(i, feld, revision, link) or (not pdf and not link):
            return
        reisedaten = {key: str(editor._zielwert(key)).strip() for key in ('reise.beginn', 'reise.ende')}
        foto_url = str(editor._zielwert(f'hotel{i}.foto_url')).strip()
        fotosnapshot = editor._zielwert(f'hotel{i}.foto')
        alt = jobs.pop(i, None)
        if alt:
            alt[0].cancel()
        if pdf:
            from services.reiseangebot_pdf import pdf_angebote_laden
            future = _POOL.submit(pdf_angebote_laden, pdf)
        else:
            from services.reiseplanung import hotel_optionen
            args = ({i: link}, {i: foto_url})
            if all(reisedaten.values()):
                args += (reisedaten,)
            future = _POOL.submit(hotel_optionen, *args, browser_pruefung='installiert')
        jobs[i] = future, feld, revision, link, bool(pdf), foto_url, fotosnapshot, reisedaten
        meldung(feld, 'PDF wird gelesen …' if pdf else 'Hotel-Link wird geprüft …')
        timer.start()

    def check():
        # A tariff picker runs a nested Qt loop. Consume each finished job first.
        timer.stop()
        for i, job in list(jobs.items()):
            future, feld, revision, link, is_pdf, foto_url, fotosnapshot, reisedaten = job
            if not future.done() or jobs.get(i) is not job:
                continue
            jobs.pop(i)
            if not aktuell(i, feld, revision, link):
                continue
            if not is_pdf and reisedaten != {k: str(editor._zielwert(k)).strip() for k in reisedaten}:
                meldung(feld, 'Reisezeit geändert; der frühere Abruf wurde verworfen.')
                continue
            try:
                ergebnis = future.result()
            except Exception:
                meldung(feld, 'Hotelangebot konnte nicht gelesen werden.')
                continue
            if is_pdf:
                hotels = ergebnis.get('hotels') or []
                if not hotels:
                    meldung(feld, 'Keine Hotelangebote im PDF gefunden.')
                    continue
                chosen = hotels[0]
                if len(hotels) > 1:
                    labels = [f'{n + 1}. {h["name"]} (Seite {h.get("pdf_seite", "?")})' for n, h in enumerate(hotels)]
                    selected, ok = QInputDialog.getItem(editor, 'Hotel aus PDF auswählen',
                                                       'Hotelangebot:', labels, 0, False)
                    if not ok:
                        meldung(feld, 'PDF-Import abgebrochen.')
                        continue
                    chosen = hotels[labels.index(selected)]
                values = dict(chosen)
            else:
                values = dict(ergebnis.get(i) or {})
            if not aktuell(i, feld, revision, link):
                continue
            if not values or values.get('fehler'):
                meldung(feld, str(values.get('fehler') or 'Keine Hotelangaben gefunden.')[:250])
                continue
            tarife = values.pop('tarife', []) or []
            tarif = tarife[0] if len(tarife) == 1 else None
            if len(tarife) > 1 or (is_pdf and tarife):
                from ui.reise_tarifdialog import tarif_auswaehlen
                tarif = tarif_auswaehlen(editor, values.get('name') or f'Hoteloption {i}', tarife)
                if not tarif:
                    meldung(feld, 'Kein Tarif ausgewählt; nichts übernommen.')
                    continue
            if not aktuell(i, feld, revision, link):
                continue
            period = values.get('reisezeitraum') or {}
            foto = editor._zielwert(f'hotel{i}.foto')
            if (values.get('foto') and not foto and foto == fotosnapshot and
                    (is_pdf or foto_url == str(editor._zielwert(f'hotel{i}.foto_url')).strip())):
                if editor._ziel_setzen(f'hotel{i}.foto', values['foto']):
                    editor._ziel_setzen(f'hotel{i}.foto_quelle', values.get('foto_quelle', ''))
            strukturiert = _build_structured_values(values, tarif, link)
            _apply_structured(editor, i, strukturiert)
            for key, value in values.items():
                if key not in ('fehler', 'foto_fehler', 'foto', 'foto_quelle', 'reisezeitraum',
                               'bild_url', 'abruf_hinweis', 'pdf_seite', 'quelle'):
                    _apply_structured(editor, i, {key: value})
            for key in ('reise.beginn', 'reise.ende'):
                if period.get(key) and not str(editor._zielwert(key)).strip():
                    editor._ziel_setzen(key, period[key])
            from services.reiseplanung import reiseentwurf
            for key, value in reiseentwurf(editor._formular_werte()).items():
                if not str(editor._zielwert(key)).strip():
                    editor._ziel_setzen(key, value)
            editor._formular_geaendert()
            hinweis = values.get('abruf_hinweis') or values.get('foto_fehler')
            standard = ('Hotelangaben ergänzt; vorhandene Werte blieben erhalten.' if strukturiert else
                         'Keine strukturierten Angaben gefunden.')
            meldung(feld, str(hinweis or standard)[:250])
        if offen and jobs:
            timer.start()

    def registrieren(i):
        eingabe = editor._formular_widgets.get(f'hotel{i}.link')
        if not isinstance(eingabe, QLineEdit) or i in felder:
            return
        status = QLabel()
        status.setTextFormat(Qt.TextFormat.PlainText)
        status.setWordWrap(True)
        status.hide()
        form = eingabe.parentWidget().layout()
        zeile, _ = form.getWidgetPosition(eingabe)
        if zeile < 0:
            status.deleteLater()
            return
        form.insertRow(zeile + 1, status)
        form.setRowVisible(status, False)
        feld = felder[i] = {'eingabe': eingabe, 'status': status, 'form': form,
                            'revision': 0, 'pending': False}
        pdf_aktion = eingabe.addAction(svg_icon(
            '<path d="M6 3h8l4 4v14H6zM14 3v5h5M9 13h6M9 16h6"/>',
            eingabe.palette().text().color().name(), size=18), QLineEdit.TrailingPosition)
        pdf_aktion.setText('Hotelangebot aus PDF importieren …')
        pdf_aktion.setToolTip(pdf_aktion.text())

        def bearbeitet(_):
            feld['revision'] += 1
            feld['pending'] = True
            meldung(feld, '')

        def fertig():
            if feld['pending']:
                feld['pending'] = False
                revision = feld['revision']
                # PDF selection from the same control wins over focus leaving.
                QTimer.singleShot(120, eingabe, lambda: starten(i, feld)
                                  if feld['revision'] == revision else None)

        def pdf_waehlen():
            feld['revision'] += 1
            feld['pending'] = False
            pfad, _ = QFileDialog.getOpenFileName(editor, 'Hotelangebot aus PDF öffnen', '',
                                                  'PDF-Dokumente (*.pdf)')
            if pfad and isValid(eingabe):
                starten(i, feld, pdf=pfad)
            elif isValid(eingabe):
                meldung(feld, '')

        eingabe.textEdited.connect(bearbeitet)
        eingabe.editingFinished.connect(fertig)
        pdf_aktion.triggered.connect(pdf_waehlen)
        eingabe.destroyed.connect(lambda *_: felder.pop(i, None))

    panel._reise_link_feld = registrieren
    for i in panel.ids:
        registrieren(i)
    timer.timeout.connect(check)
    editor.finished.connect(stop)
