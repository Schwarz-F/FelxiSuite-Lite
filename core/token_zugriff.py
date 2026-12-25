"""Profile-local token policy with independent personal/shared vault slots."""
import hashlib
import re

from core import secrets_store

KINDS = ('github_read_token', 'github_write_token', 'github_issue_token',
         'sumup_api_key', 'sumup_affiliate_key')
PERSONAL_DEFAULT = frozenset({'github_write_token', 'github_issue_token'})
MANAGE_PERMISSION = 'akt_tokens_verwalten'
ISSUE_PAT = re.compile(r'github_pat_[A-Za-z0-9_]{40,250}', re.ASCII)
_active_session = None


def set_active_session(session):
    global _active_session
    _active_session = session


def active_session():
    return _active_session


def _check_kind(kind):
    if kind not in KINDS:
        raise ValueError('Unbekannter Token-Typ')


def _identity(session):
    login = getattr(session, 'login', '')
    origin = getattr(session, 'quelle', '')
    if not isinstance(login, str) or not login.strip() or not isinstance(origin, str) or not origin:
        return None
    return hashlib.sha256(f'{origin}:{login.casefold()}'.encode()).hexdigest()


def _has(session, permission):
    allowed = getattr(session, 'darf', None)
    return bool(callable(allowed) and allowed(permission))


def _assert_manage(kind, session):
    _check_kind(kind)
    if not _identity(session) or not _has(session, MANAGE_PERMISSION):
        raise PermissionError('Berechtigung „Zugangsdaten verwalten“ fehlt.')
    if kind == 'github_write_token' and not _has(session, 'akt_github_release'):
        raise PermissionError('Release-Berechtigung fehlt.')


def scope(kind):
    _check_kind(kind)
    value = secrets_store.get_secret('token_scope_' + kind)
    if value in {'shared', 'personal'}:
        return value
    return 'personal' if kind in PERSONAL_DEFAULT else 'shared'


def set_scope(kind, value, session):
    _assert_manage(kind, session)
    if value not in {'personal', 'shared'}:
        raise ValueError('Unbekannter Geltungsbereich')
    secrets_store.set_secret('token_scope_' + kind, value)


def credential_key(kind, session):
    """The active slot only; never fall back to the other slot."""
    _check_kind(kind)
    ident = _identity(session)
    if kind == 'github_write_token' and (not ident or not _has(session, 'akt_github_release')):
        return None
    if kind == 'github_issue_token' and not ident:
        return None
    if scope(kind) == 'shared':
        return 'token_shared_' + kind if kind in PERSONAL_DEFAULT else kind
    if not ident:
        return None
    if kind in PERSONAL_DEFAULT:
        return ('github_write_' if kind == 'github_write_token' else 'github_issue_') + ident
    return f'token_personal_{kind}_{ident}'


def get_token(kind, session=None):
    key = credential_key(kind, session)
    return secrets_store.get_secret(key) if key else ''


def set_token(kind, value, session):
    _assert_manage(kind, session)
    value = value.strip()
    if kind == 'github_issue_token' and value and not ISSUE_PAT.fullmatch(value):
        raise ValueError('Bitte einen separaten Fine-grained Personal Access Token (github_pat_…) eingeben.')
    secrets_store.set_secret(credential_key(kind, session), value)
