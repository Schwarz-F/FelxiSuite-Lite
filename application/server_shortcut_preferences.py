"""Authenticated cosmetic shortcut bindings. No local profile/DB access."""
from hashlib import sha256
import json
from urllib.parse import urlsplit
from uuid import UUID
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QKeySequence

NAV=frozenset({*(f'tab.{n}' for n in range(1,10)), 'tab.naechster','tab.vorheriger',
               'tab.blatt.naechster','tab.blatt.vorheriger','suche','seite.aktualisieren',
               'einstellungen','app.logout','hilfe.uebersicht','ansicht.wechseln'})
COMMANDS=frozenset({'auftraege.neue_bestellung','auftraege.neues_dokument','auftraege.drucken',
                     'auftraege.pdf_export','auftraege.email','kunden.neu','kunden.speichern',
                     'artikel.neu','artikel.speichern'})
SUPPORTED=NAV|COMMANDS


class ServerShortcutPreferences:
    def __init__(self, *, store=None):
        from ui.tastatur import DEFAULT_TASTATUR
        self.defaults={key:seq for key,seq in DEFAULT_TASTATUR.items() if key in SUPPORTED}
        self.store=store if store is not None else QSettings('Sortware','FelxiSuite-ServerArbeitsplatz')
        self.clear()

    def clear(self):
        self._session=None;self._key=None;self._revision=0;self._values={}
        self.scope_token=object()

    @property
    def active(self):return self._key is not None and not self._session.expired

    def bind_scope(self,session,origin):
        self.clear()
        if session is None or session.expired:return False
        try:
            from services.server_client import server_url
            base=urlsplit(server_url(origin))
            origin_key=(base.scheme,base.hostname.casefold(),base.port or (443 if base.scheme=='https' else 80))
            user,tenant,company=(UUID(v) for v in (session.user['id'],session.tenant_id,session.company_id))
            if not all(v.int for v in (user,tenant,company)):return False
            scope=(str(tenant),str(company))
            if sum((m.get('tenant_id'),m.get('company_id'))==scope for m in session.memberships)!=1:return False
        except (ValueError,TypeError,KeyError,AttributeError):return False
        self._key='scope/'+sha256(json.dumps([origin_key,str(user),*scope],separators=(',',':')).encode()).hexdigest()+'/shortcuts-v1'
        self._session=session
        self._revision,self._values=self._read()
        return True

    def _checked(self,values):
        from ui.tastatur import seite_fuer
        if not isinstance(values,dict) or not set(values)<=SUPPORTED:raise ValueError('Unbekannte Tastenkombination.')
        normalized={}
        for key,text in values.items():
            if not isinstance(text,str) or len(text)>80:raise ValueError('Ungültige Tastenkombination.')
            if not text:normalized[key]='';continue
            seq=QKeySequence.fromString(text,QKeySequence.PortableText)
            if seq.count()!=1 or seq[0].key() in (Qt.Key_unknown,Qt.Key_F11,Qt.Key_F12,Qt.Key_Escape,Qt.Key_Return,Qt.Key_Enter):
                raise ValueError('Taste reserviert oder nicht unterstützt (F11/F12, Escape, Eingabetaste).')
            # Keep ordinary typing, deletion and caret movement functional in
            # editable fields; function keys and explicit modifiers are safe.
            mods=seq[0].keyboardModifiers()
            if not (mods & (Qt.ControlModifier|Qt.AltModifier|Qt.MetaModifier)) and not (Qt.Key_F1<=seq[0].key()<=Qt.Key_F10):
                if seq.toString(QKeySequence.PortableText)!='Shift+/':raise ValueError('Bitte eine Funktions- oder modifizierte Taste wählen.')
            canonical=seq.toString(QKeySequence.PortableText)
            if not canonical:raise ValueError('Ungültige Tastenkombination.')
            normalized[key]=canonical
        merged=dict(self.defaults);merged.update(normalized)
        seen={}
        for key,seq in merged.items():
            if not seq:continue
            scopes=seen.setdefault(seq,[]);scope=seite_fuer(key)
            if any(previous is None or scope is None or previous==scope for previous in scopes):
                raise ValueError(f'Tastenkombination {seq} ist mehrfach vergeben.')
            scopes.append(scope)
        return normalized

    def _read(self):
        self.store.sync()
        try:
            raw=self.store.value(self._key,'',type=str)
            if not raw or len(raw)>16384:return 0,{}
            val=json.loads(raw)
            if val.get('version')!=1 or type(val['revision']) is not int or val['revision']<1:return 0,{}
            values=val['values']
            # In earlier 0.3.3 keyboard scopes the Sidebar action was not
            # yet registered. Preserve any explicit old Ctrl+Shift+V choice
            # and leave the newly introduced default unbound on collision.
            if isinstance(values,dict) and 'ansicht.wechseln' not in values and any(v=='Ctrl+Shift+V' for v in values.values()):
                values=dict(values,**{'ansicht.wechseln':''})
            return val['revision'],self._checked(values)
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):return 0,{}

    def load(self):
        if not self.active:return {}
        return {**self.defaults,**self._values}

    def _commit(self,values):
        if not self.active:raise PermissionError('Kein angemeldeter Server-Arbeitsplatz.')
        values=self._checked(values)
        rev,_=self._read()
        if rev!=self._revision:raise RuntimeError('Tastatur wurde in einem anderen Fenster geändert. Bitte neu öffnen.')
        if values==self._values:return
        self.store.setValue(self._key,json.dumps(dict(version=1,revision=rev+1,values=values),separators=(',',':')))
        self.store.sync()
        if self.store.status()!=QSettings.NoError:raise RuntimeError('Arbeitsplatz-Tastatur konnte nicht gespeichert werden.')
        self._revision=rev+1;self._values=values

    def save(self,values):self._commit({**self._values,**values})
    def reset(self):self._commit({})
