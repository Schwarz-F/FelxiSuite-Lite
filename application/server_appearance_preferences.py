"""Rein optische Themes für den authentifizierten Server-Arbeitsplatz.

Nur QSettings und validierte Farbtokens; weder Geschäftsprofile noch lokale
SQLite-Ablage oder Zugangsdaten sind Teil dieses Providers.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from PySide6.QtCore import QSettings
from core.theme import (DEFAULT_THEME, GRADIENTS, OPACITIES, TOKENS, VORLAGEN,
                        css_zu_qss_verlauf, ist_farbe, normalisiere, theme_vorlage)


class ServerAppearancePreferences:
    VERSION = 1
    MAX_BYTES = 192_000
    MAX_THEMES = 40

    def __init__(self, *, store=None):
        self.store = store if store is not None else QSettings('Sortware', 'FelxiSuite-ServerArbeitsplatz')
        self.clear()

    def clear(self):
        self._key = None
        self._session = None
        self._revision = 0
        self._themes = {}
        self._name = ''
        self._preset = 'standard'
        self._glass = ('aus','ausgewogen')
        self.scope_token = object()

    def bind_scope(self, session, origin):
        self.clear()
        if session is None or getattr(session, 'expired', False):
            return False
        try:
            from services.server_client import server_url
            base = urlsplit(server_url(origin))
            origin_key = (base.scheme, base.hostname.casefold(), base.port or (443 if base.scheme == 'https' else 80))
            user, tenant, company = (UUID(v) for v in (session.user['id'], session.tenant_id, session.company_id))
            if not all(v.int for v in (user, tenant, company)):
                return False
            scope = (str(tenant), str(company))
            if sum((m.get('tenant_id'), m.get('company_id')) == scope for m in session.memberships) != 1:
                return False
        except (ValueError, KeyError, TypeError, AttributeError):
            return False
        digest = sha256(json.dumps([origin_key, str(user), *scope], separators=(',',':')).encode()).hexdigest()
        self._key = 'scope/' + digest + '/appearance-v1'
        self._session = session
        self._revision, self._themes, self._name, self._preset, self._glass = self._read()
        return True

    @property
    def active(self):
        return self._key is not None and not getattr(self._session, 'expired', False)

    @staticmethod
    def _checked_name(name):
        if (not isinstance(name,str) or not name.strip() or len(name)>128
                or any(ord(c)<32 or ord(c)==127 for c in name)):
            raise ValueError('Ungültiger Theme-Name.')
        return name.strip()

    @classmethod
    def _checked_theme(cls, theme):
        if not isinstance(theme,dict):
            raise ValueError('Ungültige Theme-Datei.')
        name = cls._checked_name(theme.get('name'))
        for key,label,_,_ in TOKENS:
            if key in theme and not ist_farbe(theme[key]):
                raise ValueError('Ungültige Farbe: '+label)
        for key,label,_ in GRADIENTS:
            v=theme.get(key,'')
            if not isinstance(v,str) or len(v)>768 or (v.strip() and not css_zu_qss_verlauf(v)):
                raise ValueError('Ungültiger Verlauf: '+label)
        for key,label,_,_ in OPACITIES:
            if key in theme and (type(theme[key]) is not int or not 0<=theme[key]<=100):
                raise ValueError('Ungültige Deckkraft: '+label)
        # Only known presentation attributes can cross the persistence boundary.
        t=normalisiere({k:v for k,v in theme.items() if k in DEFAULT_THEME})
        t['name']=name
        t['version']=DEFAULT_THEME['version']
        return t

    def _read(self):
        empty = (0, {}, '', 'standard', ('aus','ausgewogen'))
        if self._key is None:
            return empty
        self.store.sync()
        try:
            raw=self.store.value(self._key, '', type=str)
            if not raw or len(raw.encode('utf-8'))>self.MAX_BYTES:
                return empty
            val=json.loads(raw)
            if (not isinstance(val,dict) or val.get('version')!=self.VERSION
                    or type(val.get('revision')) is not int or val['revision']<1):
                return empty
            saved=val.get('themes')
            if not isinstance(saved,list) or len(saved)>self.MAX_THEMES:
                return empty
            themes={}
            for item in saved:
                t=self._checked_theme(item)
                if t['name'] in themes:
                    return empty
                themes[t['name']]=t
            name=val.get('active_theme')
            preset=val.get('preset')
            glass = val.get('windows_glass', {})
            if not isinstance(glass,dict):glass={}
            effect,stage=glass.get('mode'),glass.get('stage')
            glass=(effect if effect in ('aus','aero','acrylic') else 'aus',stage if stage in ('dezent','ausgewogen','deutlich') else 'ausgewogen')
            return val['revision'], themes, name if isinstance(name,str) and name in themes else '', preset if isinstance(preset,str) and preset in VORLAGEN else 'standard', glass
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
            return empty

    def load(self):
        if not self.active:
            return {'theme_aktiv':'', 'theme_vorlage':'standard'}
        return {'theme_aktiv':self._name, 'theme_vorlage':self._preset,
                'fensterglas_modus':self._glass[0], 'fensterglas_inhalt':self._glass[1]}

    def list_themes(self):
        return [(name, deepcopy(t)) for name,t in sorted(self._themes.items())] if self.active else []

    def load_theme(self,name):
        return deepcopy(self._themes.get(name)) if self.active else None

    def active_theme(self):
        s=self.load()
        if s['theme_aktiv']:
            return self.load_theme(s['theme_aktiv'])
        return theme_vorlage(s['theme_vorlage']) if s['theme_vorlage']!='standard' else None

    def _commit(self,themes,name,preset,glass=None):
        if not self.active:
            raise PermissionError('Kein angemeldeter Server-Arbeitsplatz.')
        revision,*_=self._read()
        if revision!=self._revision:
            raise RuntimeError('Darstellung wurde in einem anderen Fenster geändert. Bitte neu öffnen.')
        glass=self._glass if glass is None else glass
        payload=json.dumps(dict(version=self.VERSION, revision=revision+1,
                                themes=list(themes.values()),active_theme=name,preset=preset,windows_glass=dict(mode=glass[0],stage=glass[1])),
                           ensure_ascii=False,separators=(',',':'))
        if len(payload.encode('utf-8'))>self.MAX_BYTES:
            raise ValueError('Theme-Speicher ist zu groß.')
        self.store.setValue(self._key,payload)
        self.store.sync()
        if self.store.status()!=QSettings.NoError:
            raise RuntimeError('Arbeitsplatz-Einstellungen konnten nicht gespeichert werden.')
        self._revision=revision+1
        self._themes=deepcopy(themes)
        self._name,self._preset=name,preset
        self._glass=glass

    def persist_glass(self,modus,stufe):
        if not self.active:raise PermissionError('Kein angemeldeter Server-Arbeitsplatz.')
        if modus not in ('aus','aero','acrylic') or stufe not in ('dezent','ausgewogen','deutlich'):
            raise ValueError('Unbekannter Fenstereffekt.')
        if (modus,stufe)!=self._glass:
            self._commit(self._themes,self._name,self._preset,(modus,stufe))

    def save_theme(self, theme):
        t=self._checked_theme(theme)
        themes=dict(self._themes)
        if len(themes)>=self.MAX_THEMES and t['name'] not in themes:
            raise ValueError('Zu viele eigene Themes.')
        themes[t['name']]=t
        self._commit(themes,self._name,self._preset)
        return t['name']

    def persist_selection(self,name,preset):
        if not self.active:
            raise PermissionError('Kein angemeldeter Server-Arbeitsplatz.')
        if name and name not in self._themes:
            raise ValueError('Theme nicht vorhanden.')
        if preset not in VORLAGEN:
            raise ValueError('Unbekannte Theme-Vorlage.')
        if (name,preset)!=(self._name,self._preset):
            self._commit(self._themes,name,preset)

    def delete_theme(self,name):
        if not self.active:
            raise PermissionError('Kein angemeldeter Server-Arbeitsplatz.')
        if name not in self._themes:
            return False
        themes=dict(self._themes);del themes[name]
        active=name==self._name
        self._commit(themes,'' if active else self._name,'standard' if active else self._preset)
        return True

    def import_theme(self,path,*,overwrite=True):
        with open(Path(path),'rb') as f:
            raw=f.read(32_769)
        if len(raw)>32_768:
            raise ValueError('Theme-Datei ist zu groß.')
        t=self._checked_theme(json.loads(raw.decode('utf-8')))
        if not overwrite and t['name'] in self._themes:
            raise FileExistsError(t['name'])
        self.save_theme(t)
        return t['name'],t
