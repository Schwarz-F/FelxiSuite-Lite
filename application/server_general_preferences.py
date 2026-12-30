"""Server workplace-only module visibility. Never modifies company settings."""
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID
import json
from PySide6.QtCore import QSettings

MODULES={'rechnungen':'Aufträge','kasse':'Kassenverwaltung','warenwirtschaft':'Warenwirtschaft',
         'kommunikation':'Kommunikation','personal':'Personal','dokumentvorlagen':'Dokumente & Vorlagen'}


class ServerGeneralPreferences:
    def __init__(self, *, store=None):
        self.store=store if store is not None else QSettings('Sortware','FelxiSuite-ServerArbeitsplatz')
        self.clear()

    def clear(self):
        self._key=None;self._session=None;self._revision=0;self._modules={};self._mode="ribbon";self._separate_orders=False;self.scope_token=object()

    @property
    def active(self):return self._key is not None and not self._session.expired

    def bound_to(self,session):return self.active and self._session is session

    def bind_scope(self,session,origin):
        self.clear()
        if session is None or session.expired:return False
        try:
            from services.server_client import server_url
            base=urlsplit(server_url(origin))
            canonical=(base.scheme,base.hostname.casefold(),base.port or (443 if base.scheme=='https' else 80))
            user,tenant,company=(UUID(v) for v in (session.user['id'],session.tenant_id,session.company_id))
            if not all(v.int for v in (user,tenant,company)):return False
            scope=(str(tenant),str(company))
            if sum((m.get('tenant_id'),m.get('company_id'))==scope for m in session.memberships)!=1:return False
        except (ValueError,TypeError,AttributeError,KeyError):return False
        self._key='scope/'+sha256(json.dumps([canonical,str(user),*scope],separators=(',',':')).encode()).hexdigest()+'/general-v1'
        self._session=session;self._revision,self._modules,self._mode,self._separate_orders=self._read();return True

    @staticmethod
    def _checked(modules):
        if not isinstance(modules,dict) or not set(modules)<=set(MODULES) or any(type(v) is not bool for v in modules.values()):
            raise ValueError('Ungültiger Arbeitsplatz-Modulfilter.')
        return dict(modules)

    def _read(self):
        self.store.sync()
        try:
            raw=self.store.value(self._key,'',type=str)
            if not raw or len(raw)>4096:return 0,{},"ribbon",False
            val=json.loads(raw)
            if not isinstance(val,dict) or val.get('version')!=1 or type(val['revision']) is not int or val['revision']<1:return 0,{},"ribbon",False
            mode=val.get("mode","ribbon")
            if mode not in ("sidebar","ribbon"):raise ValueError("Ungültiger Ansichtsmodus.")
            separate=val.get('separate_orders',False)
            if type(separate) is not bool:raise ValueError('Invalid order view')
            return val['revision'],self._checked(val['modules']),mode,separate
        except (TypeError,ValueError,KeyError,AttributeError,RecursionError):return 0,{},"ribbon",False

    def load(self):
        return {key:self._modules.get(key,True) for key in MODULES} if self.active else {}

    @property
    def mode(self):return self._mode if self.active else "ribbon"

    @property
    def separate_orders(self):return self._separate_orders if self.active else False

    def save(self,modules,*,mode=None,separate_orders=None):
        if not self.active:raise PermissionError('Kein angemeldeter Server-Arbeitsplatz.')
        values={**self._modules,**self._checked(modules)}
        rev,_,_,_=self._read()
        mode=self._mode if mode is None else mode
        if mode not in ("sidebar","ribbon"):raise ValueError("Ungültiger Ansichtsmodus.")
        if rev!=self._revision:raise RuntimeError('Arbeitsplatz-Einstellung wurde in einem anderen Fenster geändert. Bitte neu öffnen.')
        separate_orders=self._separate_orders if separate_orders is None else separate_orders
        if type(separate_orders) is not bool:raise ValueError('Invalid order view')
        if values==self._modules and mode==self._mode and separate_orders==self._separate_orders:return
        self.store.setValue(self._key,json.dumps(dict(version=1,revision=rev+1,modules=values,mode=mode,separate_orders=separate_orders),separators=(',',':')))
        self.store.sync()
        if self.store.status()!=QSettings.NoError:raise RuntimeError('Arbeitsplatz-Einstellungen konnten nicht gespeichert werden.')
        self._revision=rev+1;self._modules=values;self._mode=mode;self._separate_orders=separate_orders
