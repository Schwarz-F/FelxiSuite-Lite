"""Background metadata import, keeps all travel form values user-editable."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import re

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QPushButton, QLabel, QHBoxLayout, QComboBox, QCheckBox, QFileDialog, QInputDialog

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

    for line in offer.splitlines():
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
        found = _first_amount(offer) or _first_amount(details) or _first_amount(cond)
        if found:
            waehrung = found[1]

    breakfast_yes = _contains_phrase(all_text, ('frühstück', 'breakfast included', 'boardcode=bb'), ('ohne frühstück', 'breakfast not included', 'frühstück nicht'))
    breakfast_no = _contains_any(all_text, 'ohne frühstück', 'breakfast not included', 'frühstück nicht')
    breakfast = bool(breakfast_yes and not breakfast_no)

    structured = {
        'anbieter': _extract_anbieter(values, link),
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
        'steuern_gebuehren': 'inklusive' if _contains_any(all_text, 'inkl. steuern', 'inklusive steuern', 'inkl. gebühren', 'inklusive gebühren') else '',
        'preisbasis': preisbasis,
        'preis_status': preis_status,
        'fruehstueck': breakfast,
        'halbpension': _contains_any(all_text, 'halbpension', 'half board'),
        'vollpension': _contains_any(all_text, 'vollpension', 'full board'),
        'all_inclusive': _contains_any(all_text, 'all inclusive'),
        'kostenlose_stornierung': _contains_phrase(all_text, ('kostenlose stornierung', 'free cancellation', 'kostenfrei stornierbar'), ('nicht erstattbar',)),
        'umbuchbar': _contains_any(all_text, 'umbuchbar', 'flexibel umbuchen', 'rebook'),
        'jetzt_zahlen': _contains_any(all_text, 'jetzt zahlen', 'pay now', 'prepaid', 'vorauszahlung'),
        'spaeter_zahlen': _contains_any(all_text, 'später zahlen', 'spater zahlen', 'pay later', 'später bezahlen', 'spater bezahlen'),
        'nicht_erstattbar': _contains_any(all_text, 'nicht erstattbar', 'non-refundable', 'non refundable'),
        'verfuegbarkeit': 'Unverbindlich / beim Anbieter prüfen',
        'kurzbeschreibung': (details or '').strip()[:1200],
        'vergleich_notiz': '',
        'import_diagnose': '\n'.join(line for line in cond.splitlines() if line.strip())[:1800],
    }

    if 'tui.' in host and not structured['referenzpreis']:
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
    overwrite = {
        'anbieter', 'name', 'adresse', 'zimmer', 'tarif', 'anreise', 'abreise', 'naechte', 'personen',
        'zimmeranzahl', 'preis_pro_nacht', 'preis_pro_person', 'referenzpreis', 'gesamtpreis', 'waehrung', 'steuern_gebuehren', 'preisbasis',
        'preis_status', 'fruehstueck', 'halbpension', 'vollpension', 'all_inclusive',
        'kostenlose_stornierung', 'umbuchbar', 'jetzt_zahlen', 'spaeter_zahlen', 'nicht_erstattbar',
        'verfuegbarkeit', 'kurzbeschreibung', 'vergleich_notiz', 'import_diagnose'
    }
    for key, value in structured.items():
        target = f'hotel{index}.{key}'
        previous = editor._zielwert(target)
        if key in overwrite or not str(previous).strip():
            editor._ziel_setzen(target, value)


def reise_import_aktion(editor, layout):
    button = QPushButton('Angebotslinks auswerten')
    status = QLabel('Angebotslinks oder PDFs werden als strukturierte Hotelangebote ausgewertet. Preise, Reisezeit und Leistungen werden nach Möglichkeit in eigene Felder übernommen.')
    status.setWordWrap(True)
    providers = QHBoxLayout()
    provider_picker = QComboBox()
    provider_picker.setMinimumWidth(240)
    provider_picker.setMaxVisibleItems(12)
    provider_picker.addItem('Anbieter im Browser auswählen', '')
    for name, address in (
        ('Booking.com', 'https://www.booking.com/'),
        ('Expedia', 'https://www.expedia.de/'),
        ('Super.com', 'https://www.super.com/travel/'),
        ('Hotels.com', 'https://de.hotels.com/'),
        ('CHECK24 Hotels', 'https://hotel.check24.de/'),
        ('HRS', 'https://www.hrs.de/'),
        ('Agoda', 'https://www.agoda.com/'),
        ('Trip.com', 'https://de.trip.com/'),
        ('trivago', 'https://www.trivago.de/'),
        ('HolidayCheck', 'https://www.holidaycheck.de/'),
        ('Airbnb', 'https://www.airbnb.de/'),
        ('FeWo-direkt', 'https://www.fewo-direkt.de/'),
        ('TUI', 'https://www.tui.com/'),
        ('KAYAK', 'https://www.kayak.de/'),
        ('Hostelworld', 'https://www.hostelworld.com/'),
        ('lastminute.com', 'https://www.lastminute.de/'),
        ('DERTOUR', 'https://www.dertour.de/'),
        ('Accor', 'https://all.accor.com/'),
        ('Google Travel', 'https://www.google.com/travel/'),
    ):
        provider_picker.addItem(name, address)
    browse_button = QPushButton('Öffnen')
    browse_button.setToolTip('Webseite öffnen; den konkreten Angebotslink danach in die Hoteloption kopieren.')

    def open_provider():
        address = provider_picker.currentData()
        if address:
            QDesktopServices.openUrl(QUrl(address))

    browse_button.clicked.connect(open_provider)
    providers.addWidget(provider_picker)
    providers.addWidget(browse_button)
    providers.addStretch(1)
    layout.addLayout(providers)
    browser_check = QCheckBox('Bei fehlenden Tarifdaten automatisch im Hintergrundbrowser prüfen')
    browser_check.setChecked(True)
    browser_check.setToolTip(
        'Nur bei unzureichenden Direktdaten JavaScript-Inhalte mit Playwright/Chromium laden. '
        'Kein automatisches Login, keine CAPTCHA-Umgehung und keine Preisgarantie. '
        'Chromium wird beim ersten Bedarf automatisch für diesen Benutzer eingerichtet.')
    layout.addWidget(browser_check)
    pdf_button = QPushButton('PDF-Angebot importieren …')
    pdf_button.setToolTip('Vom Browser als PDF gespeicherte Hotelangebote offline auswerten. '
                          'Bei mehreren Hotels oder Tarifen erfolgt eine Auswahl.')
    actions = QHBoxLayout()
    actions.addWidget(button)
    actions.addWidget(pdf_button)
    actions.addStretch(1)
    layout.addLayout(actions)
    layout.addWidget(status)
    timer = QTimer(editor)
    timer.setInterval(150)
    state = {}

    def start():
        state['quelle'] = 'link'
        from services.reiseplanung import hotel_optionen
        links = {i: editor._zielwert(f'hotel{i}.link').strip() for i in editor._hotel_panel.ids
                 if editor._zielwert(f'hotel{i}.link').strip()}
        if not links:
            status.setText('Bitte mindestens einen Hotel-Link eingeben.')
            return
        state['links'] = links
        state['art'] = editor._aktive_formular_cfg().get('word_layout')
        fotos = {i: editor._zielwert(f'hotel{i}.foto_url').strip() for i in links}
        state['foto_urls'] = fotos
        state['browser_pruefung'] = browser_check.isChecked()
        state['fotos_antes'] = {i: editor._zielwert(f'hotel{i}.foto') for i in links}
        reisedaten = {key: editor._zielwert(key).strip() for key in ('reise.beginn', 'reise.ende')}
        if reisedaten['reise.beginn'] and reisedaten['reise.ende']:
            state['future'] = _POOL.submit(hotel_optionen, links, fotos, reisedaten, browser_pruefung=state['browser_pruefung'])
        else:
            state['future'] = _POOL.submit(hotel_optionen, links, fotos, browser_pruefung=state['browser_pruefung'])
        button.setEnabled(False)
        pdf_button.setEnabled(False)
        status.setText('Linkdaten und Webseite werden geprüft; Preise und Leistungen werden strukturiert zugeordnet …')
        timer.start()

    def start_pdf():
        path, _ = QFileDialog.getOpenFileName(editor, 'Gespeichertes Reiseangebot öffnen', '',
                                              'PDF-Dokumente (*.pdf)')
        if not path:
            return
        ids = list(editor._hotel_panel.ids)
        if not ids:
            status.setText('Keine Hoteloption im Dokument verfügbar.')
            return
        choices = [f'Option {i}: {editor._zielwert(f"hotel{i}.name").strip() or "leer"}' for i in ids]
        if len(choices) > 1:
            selected, okay = QInputDialog.getItem(editor, 'Ziel für PDF-Angebot',
                                                  'In welche Hoteloption importieren?', choices, 0, False)
            if not okay:
                return
            slot = ids[choices.index(selected)]
        else:
            slot = ids[0]
        from services.reiseangebot_pdf import pdf_angebote_laden
        state['quelle'] = 'pdf'
        state['pdf_slot'] = slot
        state['pdf_path'] = path
        state['art'] = editor._aktive_formular_cfg().get('word_layout')
        state['links'] = {slot: editor._zielwert(f'hotel{slot}.link').strip()}
        state['foto_urls'] = {slot: ''}
        state['fotos_antes'] = {slot: editor._zielwert(f'hotel{slot}.foto')}
        state['future'] = _POOL.submit(pdf_angebote_laden, path)
        button.setEnabled(False)
        pdf_button.setEnabled(False)
        status.setText('PDF wird ausgelesen; bei Bild-PDFs kann Texterkennung nötig sein …')
        timer.start()

    def check():
        future = state.get('future')
        if not future or not future.done():
            return
        timer.stop()
        button.setEnabled(True)
        pdf_button.setEnabled(True)
        if editor._aktive_formular_cfg().get('word_layout') != state['art']:
            return
        errors = []
        try:
            results = future.result()
        except Exception as exc:
            status.setText(f'Hotelangaben konnten nicht geladen werden: {exc}')
            return
        is_pdf = state.get('quelle') == 'pdf'
        if is_pdf:
            hotels = results.get('hotels', [])
            if not hotels:
                status.setText('Keine Hotelangebote im PDF gefunden.')
                return
            if len(hotels) > 1:
                labels = [f'{h["name"]} (Seite {h.get("pdf_seite", "?")})' for h in hotels]
                selected, okay = QInputDialog.getItem(editor, 'Hotel aus PDF auswählen',
                                                      'Der PDF-Ausdruck enthält mehrere Hotels. Bitte das gewünschte auswählen:',
                                                      labels, 0, False)
                if not okay:
                    status.setText('PDF-Import ohne Hotelwahl abgebrochen.')
                    return
                chosen = hotels[labels.index(selected)]
            else:
                chosen = hotels[0]
            results = {state['pdf_slot']: chosen}
            if not chosen.get('tarife'):
                status.setText('PDF-Hotel gefunden, aber kein eindeutig zuordenbarer Tarifpreis. Bitte Preis und Bedingungen manuell eintragen.')
        zeitraeume = []
        for i, values in results.items():
            if 'fehler' not in values and values.get('reisezeitraum'):
                zeitraeume.append(values['reisezeitraum'])
            if editor._zielwert(f'hotel{i}.link').strip() != state['links'][i]:
                continue
            if 'fehler' in values:
                errors.append(values['fehler'])
            tarife = values.pop('tarife', [])
            selected_tariff = None
            if len(tarife) > 1 or (is_pdf and tarife):
                from ui.reise_tarifdialog import tarif_auswaehlen
                selected = tarif_auswaehlen(editor, values.get('name') or f'Hoteloption {i}', tarife)
                if selected:
                    selected_tariff = selected
                else:
                    errors.append(f'Option {i}: Kein Tarif ausgewählt; es wurden nur allgemeine Hoteldaten übernommen.')
            if 'foto_fehler' in values:
                errors.append(f'Option {i}: {values["foto_fehler"]}')
            if 'abruf_hinweis' in values:
                errors.append(f'Option {i}: {values["abruf_hinweis"]}')
            current_photo = editor._zielwert(f'hotel{i}.foto')
            explicit_url = state['foto_urls'].get(i)
            replace_photo = bool(explicit_url and editor._zielwert(f'hotel{i}.foto_url').strip() == explicit_url
                                 and current_photo == state['fotos_antes'].get(i))
            photo_applied = False
            if values.get('foto') and (not current_photo or replace_photo):
                photo_applied = editor._ziel_setzen(f'hotel{i}.foto', values['foto'])
                if photo_applied:
                    editor._ziel_setzen(f'hotel{i}.foto_quelle', values.get('foto_quelle', ''))

            structured = _build_structured_values(values, selected_tariff, state['links'].get(i, ''))
            _apply_structured(editor, i, structured)

            for key, val in values.items():
                if key in ("fehler", "foto_fehler", "foto", "foto_quelle", "reisezeitraum", "bild_url", "abruf_hinweis", "pdf_seite", "quelle"):
                    continue
                target = f'hotel{i}.{key}'
                previous = editor._zielwert(target).strip()
                if key in ('angebot', 'bedingungen', 'details'):
                    editor._ziel_setzen(target, val)
                elif not previous:
                    editor._ziel_setzen(target, val)
        if zeitraeume:
            first = zeitraeume[0]
            if all(period == first for period in zeitraeume):
                for key in ('reise.beginn', 'reise.ende'):
                    if first.get(key) and not editor._zielwert(key).strip():
                        editor._ziel_setzen(key, first[key])
            else:
                errors.append('Angebote mit unterschiedlichen Reisedaten: Reisezeitraum bitte manuell festlegen.')
        from services.reiseplanung import reiseentwurf
        for key, value in reiseentwurf(editor._formular_werte()).items():
            if not editor._zielwert(key).strip():
                editor._ziel_setzen(key, value)
        editor._formular_geaendert()
        if is_pdf and not any(v.get('tarife') for v in results.values()):
            errors.append('Im PDF war kein eindeutig auswählbarer Gesamtpreis enthalten; Preis bitte prüfen und manuell eintragen.')
        status.setText('\n'.join(errors) if errors else
                       ('PDF-Angebot ausgelesen und strukturiert übernommen. ' if is_pdf else 'Reiseangebot strukturiert übernommen. ') +
                       'Bitte Preise, Reisedaten und Bedingungen kurz prüfen.')

    button.clicked.connect(start)
    pdf_button.clicked.connect(start_pdf)
    timer.timeout.connect(check)
    editor.finished.connect(timer.stop)
    button.destroyed.connect(timer.stop)
