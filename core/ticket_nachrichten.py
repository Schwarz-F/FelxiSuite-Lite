"""Reply notifications for the current user's locally registered tickets only."""
from pathlib import Path
import re
from threading import RLock
import unicodedata

import httpx

from core import fehlerbericht as reports, storage, token_zugriff

_LOCK = RLock()
_MUTATION_LOCK = RLock()
_MAX_TICKETS = 15
_PREVIEW_VERSION = 2


def _path(session):
    user = token_zugriff._identity(session)
    return Path(storage.data_dir()) / 'ticket_notifications' / (user + '.json') if user else None


def _load(path):
    value = storage.load_document(path, {})
    return value if isinstance(value, dict) else {}


def _key(number):
    if type(number) is not int or number < 1:
        raise ValueError('Ungültige Ticketnummer')
    return str(number)


def remember_ticket(session, number):
    path = _path(session)
    key = _key(number)
    if path is None:
        return
    with _LOCK:
        entries = _load(path)
        if key in entries:
            return
        entries[key] = {'seen': 0, 'comments': []}
        entries = dict(sorted(entries.items(), key=lambda item: int(item[0]), reverse=True)[:_MAX_TICKETS])
        storage.save_document(path, entries)


def mark_seen(session, number):
    path = _path(session)
    key = _key(number)
    if path is None:
        return
    with _LOCK:
        entries = _load(path)
        entry = entries.get(key)
        if not entry or not entry.get('comments'):
            return
        seen = max(c['id'] for c in entry['comments'])
        if seen > entry.get('seen', 0):
            entry['seen'] = seen
            storage.save_document(path, entries)


def dismiss_notification(session, number, through_id=None):
    """Hide the current notification for this login, not the underlying ticket."""
    path, key = _owned_ticket(session, number)
    with _LOCK:
        entries = _load(path)
        entry = entries.get(key)
        if entry is None:
            return
        own = set(entry.get('sent', ()))
        through = max((c['id'] for c in entry.get('comments', ()) if c['id'] not in own), default=0)
        if type(through_id) is int and through_id >= 0:
            through = min(through, through_id)
        through = max(through, entry.get('dismissed_through', -1))
        if entry.get('dismissed_through') == through:
            return
        entry['dismissed_through'] = through
        entry['seen'] = max(entry.get('seen', 0), through)
        storage.save_document(path, entries)


def _preview(body):
    if not isinstance(body, str):
        return ''
    # No clickable links, embedded content, markup, mentions, or bidi controls.
    text = ''.join(c if c.isspace() or not unicodedata.category(c).startswith('C') else ' '
                   for c in body[:2000])
    text = re.sub(r'https?://\S+|\S+@\S+\.\S+|(?:[A-Za-z]:[\\/]|/(?:home|Users)/)\S+',
                  '[entfernt]', text, flags=re.IGNORECASE)
    text = re.sub(r'<[^>]*>|\bgithub_pat_[A-Za-z0-9_]+|\bgh[pousr]_[A-Za-z0-9]+',
                  '[entfernt]', text)
    lines = [' '.join(line.split()) for line in text.splitlines()]
    text = re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()
    return text + ('\n\n… Weitere Zeilen auf GitHub' if len(body) > 2000 else '')


def _rows(entries):
    rows = []
    for key, entry in entries.items():
        comments = entry.get('comments') or []
        seen = entry.get('seen', 0)
        own = set(entry.get('sent', ()))
        newest_incoming = max((c['id'] for c in comments if c['id'] not in own), default=0)
        through = entry.get('dismissed_through')
        dismissed = type(through) is int and newest_incoming <= through
        rows.append({'number': int(key), 'unread': 0 if dismissed else
                     sum(c['id'] > seen and c['id'] not in own for c in comments),
                     'dismissed': dismissed, 'notification_id': newest_incoming,
                     'preview': comments[-1]['preview'] if comments else 'Noch keine Antwort',
                     'state': entry.get('state', 'unknown'),
                     '_id': comments[-1]['id'] if comments else 0})
    rows.sort(key=lambda e: (not e['unread'], -e['_id']))
    return [{k: v for k, v in row.items() if k != '_id'} for row in rows]


def _fetch(client, repo, number, entry):
    endpoint = f'{repo}/issues/{int(number)}/comments'
    headers = ({'If-None-Match': entry['etag']}
               if entry.get('etag') and entry.get('preview_version') == _PREVIEW_VERSION else {})
    response = client.get(endpoint, params={'per_page': 100}, headers=headers)
    if response.status_code != 200:
        return None
    if response.links.get('last'):
        # Use only the numeric page of the advertised URL, never request a
        # server-provided URL or carry a first-page ETag over to a different page.
        match = re.search(r'(?:\?|&)page=(\d{1,6})(?:&|$)', response.links['last']['url'])
        if match and int(match.group(1)) > 1:
            response = client.get(endpoint, params={'per_page': 100, 'page': int(match.group(1))})
            if response.status_code != 200:
                return None
        etag = ''
    else:
        etag = response.headers.get('etag', '')[:160]
    comments = response.json()
    if not isinstance(comments, list):
        return None
    clean = {c['id']: {'id': c['id'], 'preview': ''}
             for c in comments if isinstance(c, dict) and type(c.get('id')) is int and c['id'] > 0}
    ordered = sorted(clean)
    if ordered:
        latest = ordered[-1]
        clean[latest]['preview'] = next((_preview(c.get('body')) for c in comments
                                        if isinstance(c, dict) and c.get('id') == latest), '')
    return [clean[i] for i in ordered], etag


def _github_headers(token):
    return {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28'}


def _verify_private(client, repo):
    response = client.get(repo)
    if response.status_code != 200:
        raise RuntimeError(reports._github_problem(response.status_code))
    try:
        meta = response.json()
    except ValueError:
        raise RuntimeError('GitHub konnte das private Fehler-Repo nicht bestätigen.') from None
    if (not isinstance(meta, dict) or meta.get('private') is not True
            or meta.get('visibility') != 'private' or meta.get('has_issues') is not True
            or str(meta.get('full_name', '')).casefold() != reports.ISSUE_REPO.casefold()):
        raise RuntimeError('Das Ziel ist kein bestätigtes privates Repo mit aktiven Issues.')


def _parse_state(response, key):
    if response.status_code != 200:
        return 'unknown'
    try:
        data = response.json()
    except ValueError:
        return 'unknown'
    if (not isinstance(data, dict) or data.get('number') != int(key)
            or 'pull_request' in data or data.get('state') not in ('open', 'closed')):
        return 'unknown'
    return data['state']


def _fetch_state(client, endpoint, key, *, cached=None):
    known = cached or {}
    cached_state = known.get('state')
    headers = {'If-None-Match': known['state_etag']} if (cached_state in ('open', 'closed')
               and known.get('state_etag')) else {}
    response = client.get(endpoint, headers=headers)
    if response.status_code == 304 and headers:
        return cached_state, known['state_etag']
    state = _parse_state(response, key)
    return state, response.headers.get('etag', '')[:160] if state != 'unknown' else ''


def _owned_ticket(session, number):
    path = _path(session)
    key = _key(number)
    if path is None:
        raise RuntimeError('Bitte zuerst anmelden.')
    with _LOCK:
        if key not in _load(path):
            raise RuntimeError('Dieses Ticket ist nicht für diese Anmeldung registriert.')
    return path, key


def _save_state(path, key, state):
    try:
        with _LOCK:
            current = _load(path)
            if key in current:
                current[key].update({'state': state, 'state_etag': ''})
                storage.save_document(path, current)
    except (OSError, ValueError, RuntimeError):
        pass  # do not confuse confirmed GitHub state with local cache availability


def own_replies(session):
    path = _path(session)
    if path is None:
        return []
    with _LOCK:
        entries = _load(path)
    if not entries:
        return []
    token = reports.ticket_token(session)
    if not reports._PAT.fullmatch(token):
        return []
    repo = '/repos/' + reports.ISSUE_REPO
    states, updates = {}, {}
    try:
        with httpx.Client(base_url='https://api.github.com', headers=_github_headers(token),
                          timeout=5, follow_redirects=False, trust_env=False) as client:
            try:
                _verify_private(client, repo)
            except RuntimeError:
                return []
            for number, entry in entries.items():
                states[number] = _fetch_state(client, f'{repo}/issues/{int(number)}', number, cached=entry)
                result = _fetch(client, repo, number, entry)
                if result is not None:
                    updates[number] = result
    except (httpx.RequestError, ValueError, KeyError, TypeError):
        pass
    with _LOCK:
        current = _load(path)
        changed = False
        # Another action might have changed state_etag while this background
        # read was pending. Do not overwrite that newer explicit state.
        for number, entry in current.items():
            previous = entries.get(number)
            if previous is None:
                continue
            if (entry.get('state'), entry.get('state_etag')) == (
                    previous.get('state'), previous.get('state_etag')):
                state, etag = states.get(number, ('unknown', ''))
                if (entry.get('state'), entry.get('state_etag')) != (state, etag):
                    entry.update({'state': state, 'state_etag': etag})
                    changed = True
            if number in updates:
                comments, etag = updates[number]
                if (entry.get('comments'), entry.get('etag'), entry.get('preview_version')) != (
                        comments, etag, _PREVIEW_VERSION):
                    entry.update({'comments': comments, 'etag': etag, 'preview_version': _PREVIEW_VERSION})
                    changed = True
        if changed:
            storage.save_document(path, current)
        return _rows(current)


def reply_to_own_ticket(session, number, text):
    """Send only to a ticket this local login previously created and chose."""
    path, key = _owned_ticket(session, number)
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise RuntimeError('Die Antwort muss zwischen 1 und 2.000 Zeichen enthalten.')
    safe = reports._redact(text)
    if safe != text.strip():
        raise RuntimeError('Die Antwort enthält möglicherweise sensible Angaben. '
                           'Bitte Links, Pfade oder Zugangsdaten vor dem Senden entfernen.')
    token = reports.ticket_token(session)
    if not reports._PAT.fullmatch(token):
        raise RuntimeError('Bitte den persönlichen Fehler-Token unter Zugangsdaten prüfen.')
    repo = '/repos/' + reports.ISSUE_REPO
    ambiguous = ('GitHub hat die Antwort nicht bestätigt. Bitte erst im Ticket prüfen, '
                 'ob sie angekommen ist, bevor du sie noch einmal sendest.')
    with _MUTATION_LOCK, httpx.Client(
            base_url='https://api.github.com', headers=_github_headers(token), timeout=16,
            follow_redirects=False, trust_env=False) as client:
        try:
            _verify_private(client, repo)
            state, _etag = _fetch_state(client, f'{repo}/issues/{key}', key)
        except httpx.RequestError:
            raise RuntimeError('GitHub ist nicht erreichbar. Es wurde keine Antwort gesendet.') from None
        if state == 'closed':
            _save_state(path, key, 'closed')
            raise RuntimeError('Dieses Ticket ist geschlossen. Antworten sind nicht mehr möglich.')
        if state != 'open':
            raise RuntimeError('Der Ticketstatus konnte nicht bestätigt werden. Es wurde keine Antwort gesendet.')
        try:
            response = client.post(f'{repo}/issues/{key}/comments',
                                   json={'body': reports.comment_markdown(safe)})
        except httpx.RequestError:
            raise reports.IssueStatusUnknown(ambiguous) from None
        if response.status_code >= 500:
            raise reports.IssueStatusUnknown(ambiguous)
        if response.status_code != 201:
            raise RuntimeError(reports._github_problem(response.status_code))
        try:
            comment_id = response.json()['id']
        except (ValueError, KeyError, TypeError):
            raise reports.IssueStatusUnknown(ambiguous) from None
        if type(comment_id) is not int or comment_id < 1:
            raise reports.IssueStatusUnknown(ambiguous)
    # A local storage failure must not make a confirmed POST look unsent.
    try:
        with _LOCK:
            current = _load(path)
            entry = current.get(key)
            if entry is not None:
                entry['sent'] = [*entry.get('sent', []), comment_id][-50:]
                entry.pop('etag', None)
                storage.save_document(path, current)
    except (OSError, ValueError, RuntimeError):
        pass
    return comment_id


def close_own_ticket(session, number):
    """Close only the explicitly selected ticket created by this login."""
    path, key = _owned_ticket(session, number)
    token = reports.ticket_token(session)
    if not reports._PAT.fullmatch(token):
        raise RuntimeError('Bitte den persönlichen Fehler-Token unter Zugangsdaten prüfen.')
    repo = '/repos/' + reports.ISSUE_REPO
    endpoint = f'{repo}/issues/{key}'
    ambiguous = ('GitHub hat das Schließen nicht bestätigt. Bitte erst aktualisieren '
                 'oder im Ticket nachsehen, bevor du es erneut versuchst.')
    with _MUTATION_LOCK:
        with httpx.Client(base_url='https://api.github.com', headers=_github_headers(token),
                          timeout=16, follow_redirects=False, trust_env=False) as client:
            try:
                _verify_private(client, repo)
                current, _etag = _fetch_state(client, endpoint, key)
            except httpx.RequestError:
                raise RuntimeError('GitHub ist nicht erreichbar. Es wurde nichts geändert.') from None
            if current == 'closed':
                _save_state(path, key, 'closed')
                return 'closed'
            if current != 'open':
                raise RuntimeError('Der Ticketstatus konnte nicht bestätigt werden. Es wurde nichts geändert.')
            try:
                response = client.patch(endpoint, json={'state': 'closed', 'state_reason': 'completed'})
            except httpx.RequestError:
                raise reports.IssueStatusUnknown(ambiguous) from None
            if response.status_code >= 500:
                raise reports.IssueStatusUnknown(ambiguous)
            if response.status_code != 200:
                raise RuntimeError(reports._github_problem(response.status_code))
            if _parse_state(response, key) != 'closed':
                raise reports.IssueStatusUnknown(ambiguous)
            _save_state(path, key, 'closed')
            return 'closed'
