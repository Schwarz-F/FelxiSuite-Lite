"""Rein optische Arbeitsplatz-Präferenzen für das originale Server-Ribbon.

Kein Zugriff auf profiles, settings.json, SQLite oder Zugangsdaten. Die
Registrierung des authentifizierten Controllers ist alleinige Autorität für
Befehle, deren Rückrufe und Zustands-/Berechtigungsprüfung.
"""
from copy import deepcopy
from hashlib import sha256
import json
from uuid import UUID
from PySide6.QtCore import QSettings
from ui.ribbon import ICONS, SEP_KEY, ist_sep, _auftraege_standardgruppen


class ServerRibbonPreferences:
    VERSION = 1
    MAX_BYTES = 192_000
    REQUIRED = frozenset({'kunden.retry'})

    def __init__(self, base_config=None, *, store=None):
        self.store = store if store is not None else QSettings('Sortware', 'FelxiSuite-ServerArbeitsplatz')
        self._base = deepcopy(base_config or {})
        self.clear()

    def clear(self):
        self._key = None
        self._session = None
        self._revision = 0
        self._data = {}

    def set_defaults(self, base_config):
        self._base = deepcopy(base_config)

    def bind_scope(self, session, origin):
        self.clear()
        if session is None or getattr(session, 'expired', False):
            return False
        try:
            scope = (str(UUID(session.tenant_id)), str(UUID(session.company_id)))
            user = str(UUID(session.user['id']))
            if sum((m.get('tenant_id'), m.get('company_id')) == scope for m in session.memberships) != 1:
                return False
        except (ValueError, KeyError, TypeError, AttributeError):
            return False
        # base_url is normalized and verified by ServerClient. Only a digest
        # is stored as the key; no account details or authentication material.
        digest = sha256(json.dumps([str(origin), user, *scope], separators=(',',':')).encode()).hexdigest()
        self._key = 'scope/' + digest + '/ribbon-v1'
        self._session = session
        self._revision, self._data = self._read()
        return True

    @property
    def active(self):
        return self._key is not None and not getattr(self._session, 'expired', False)

    def _read(self):
        if self._key is None:
            return 0, {}
        self.store.sync()
        raw = self.store.value(self._key, '', type=str)
        if not raw or len(raw.encode('utf-8')) > self.MAX_BYTES:
            return 0, {}
        try:
            val = json.loads(raw)
            if type(val) is not dict or val.get('version') != self.VERSION or type(val.get('revision')) is not int or val['revision'] < 1:
                return 0, {}
            return val['revision'], val['settings'] if type(val.get('settings')) is dict else {}
        except (TypeError, ValueError):
            return 0, {}

    @staticmethod
    def _string(value, default, limit):
        if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(c)<32 for c in value):
            return default
        return value.strip()

    @staticmethod
    def _options(data):
        return dict(ribbon_automatik=data.get('ribbon_automatik') if type(data.get('ribbon_automatik')) is bool else True,
                    ribbon_darstellung=data.get('ribbon_darstellung') if data.get('ribbon_darstellung') in ('symbole','beschriftet','klassisch') else 'symbole',
                    ribbon_hoehe=data.get('ribbon_hoehe') if data.get('ribbon_hoehe') in ('normal','kompakt') else 'normal')

    def default_config(self):
        return deepcopy(self._base)

    def catalog_for_page(self, page):
        return {e['key']:e['label'] for e in self._base.get(page, []) if not ist_sep(e)}

    def _layout(self, page, entries, known):
        base = self._base[page]
        if not isinstance(entries,list):
            return deepcopy(base)
        registry = {e['key']:e for e in base if not ist_sep(e)}
        ordered, seen = [], set()
        for entry in entries[:min(len(registry)*2+8, 300)]:
            if not isinstance(entry,dict):
                continue
            if entry.get('key') == SEP_KEY:
                if ordered and not ist_sep(ordered[-1]):
                    ordered.append({'key': SEP_KEY})
                continue
            key=entry.get('key')
            if not isinstance(key,str) or key not in registry or key in seen:
                continue
            seen.add(key)
            trusted=deepcopy(registry[key])
            trusted['label']=self._string(entry.get('label'),trusted.get('label',key),120)
            trusted['group']=self._string(entry.get('group'),trusted.get('group','Aktionen'),80)
            icon=entry.get('icon')
            if isinstance(icon,str) and icon in ICONS and not icon.startswith('_'):
                trusted['icon']=icon
            if entry.get('size') in ('small','large'):
                trusted['size']=entry['size']
            if entry.get('show_text') is None or type(entry.get('show_text')) is bool:
                trusted['show_text']=entry.get('show_text')
            ordered.append(trusted)
        if ordered and ist_sep(ordered[-1]):ordered.pop()
        recognized=set(k for k in known if isinstance(k,str)) if isinstance(known,list) else set(registry)
        # New capabilities remain visible after upgrades; explicit user removal
        # of previously known actions persists. Retry remains reachable.
        ordered.extend(deepcopy(spec) for key,spec in registry.items() if key not in seen and (key not in recognized or key in self.REQUIRED))
        if page == "Aufträge":
            ordered = _auftraege_standardgruppen(ordered, base)
        return ordered

    def config(self):
        stored=self._data.get('ribbon_config')
        known=self._data.get('known_keys')
        return {page:self._layout(page,stored.get(page),known.get(page) if isinstance(known,dict) else None)
                if isinstance(stored,dict) else deepcopy(base) for page,base in self._base.items()}

    def load(self):
        data=self._options(self._data)
        pages=self._data.get('ribbon_reihenfolge')
        data['ribbon_reihenfolge']=list(dict.fromkeys(x for x in pages if isinstance(x,str) and x in self._base)) if isinstance(pages,list) else []
        data['ribbon_kommunikation_position_v2']=True
        return data

    def save(self, data):
        if not self.active:
            raise PermissionError('Kein angemeldeter Server-Arbeitsplatz.')
        before,_=self._read()
        if before!=self._revision:
            raise RuntimeError('Ribbon wurde in einem anderen Fenster geändert. Bitte neu öffnen.')
        settings=self._options(data)
        pages=data.get('ribbon_reihenfolge')
        settings['ribbon_reihenfolge']=list(dict.fromkeys(x for x in pages if isinstance(x,str) and x in self._base)) if isinstance(pages,list) else []
        raw=data.get('ribbon_config')
        known={page:list(self.catalog_for_page(page)) for page in self._base}
        allowed=('key','label','group','icon','size','show_text')
        if isinstance(raw,dict):
            settings['ribbon_config']={page:[{k:e[k] for k in allowed if k in e} for e in self._layout(page,raw.get(page),known[page])]
                                      for page in self._base}
            settings['known_keys']=known
        payload=json.dumps(dict(version=self.VERSION,revision=before+1,settings=settings),ensure_ascii=False,separators=(',',':'))
        if len(payload.encode('utf-8'))>self.MAX_BYTES:
            raise ValueError('Ribbon-Konfiguration ist zu groß.')
        self.store.setValue(self._key,payload)
        self.store.sync()
        if self.store.status()!=QSettings.NoError:
            raise RuntimeError('Arbeitsplatz-Einstellungen konnten nicht gespeichert werden.')
        self._revision=before+1
        self._data=settings
