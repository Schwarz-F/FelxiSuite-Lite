"""Native, scoped shortcuts for the unbooked central cart only."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence,QShortcut
from core.cash_shortcut_profiles import checked_config
from services.server_cash_shortcut_profiles import CashShortcutProfilesClient,allowed

SUPPORTED=frozenset(("suche","menge_plus","menge_minus","entfernen","leeren","rabatt"))

class ServerShortcutDispatch:
    """Never bind operational buttons, never redirect their key meanings."""
    def __init__(self,kasse):
        self.kasse=kasse;self.registry=None;self._serial=0
        self._shortcuts={};self.revision=None;self.profile=None
    def _drop(self):
        self._serial+=1
        for sc in self._shortcuts.values():
            sc.setEnabled(False);sc.deleteLater()
        self._shortcuts.clear();self.revision=None;self.profile=None
    def clear(self):
        self._drop();self.registry=None
    def bind(self,client,session):
        self.clear()
        if self.kasse.active() and allowed(client,session):
            self.registry=CashShortcutProfilesClient(client,session)
    def _matches(self,registry,serial):
        k=self.kasse
        return bool(registry is not None and self.registry is registry and self._serial==serial
                    and k.app.session is registry.session and k.active()
                    and allowed(registry.client,registry.session))
    def reload(self):
        # Remove stale bindings before requesting a fresh active config. Failed
        # or old server does not fall back to local nor previous scope data.
        self._drop();registry=self.registry;serial=self._serial;k=self.kasse
        if not self._matches(registry,serial) or not k._context():return
        def done(row):
            if not self._matches(registry,serial) or not k._context():return
            try:
                data=checked_config(row["data"])
                seqs={}
                # Fail closed even for unsupported inputs with unrepresentable
                # native sequences; don't let parser aliases collide.
                for action,key in data["profiles"][data["active"]].items():
                    if not key:continue
                    seq=QKeySequence.fromString(key,QKeySequence.PortableText)
                    if seq.isEmpty() or seq.toString(QKeySequence.PortableText)!=key:raise ValueError
                    seqs[action]=seq
                if len({s.toString(QKeySequence.PortableText) for s in seqs.values()})!=len(seqs):raise ValueError
            except (TypeError,KeyError,ValueError):
                k.lbl_kasse.setToolTip("Zentrale Kassen-Shortcuts ungültig; keine Tastenkürzel aktiv.")
                return
            self.revision=row["revision"];self.profile=data["active"]
            # Global navigation/fenstermodus must keep its own shortcut.
            # Only the Kasse-specific supported subset attaches to this widget.
            from ui.tastatur import seite_fuer
            preferences=getattr(k.app,"_shortcut_preferences",None)
            conflicts={"F11","F12","Esc"}
            if preferences is not None:
                conflicts.update(v for key,v in preferences.load().items() if v and seite_fuer(key) is None)
            blocked=[]
            for action,seq in seqs.items():
                if action not in SUPPORTED:continue
                key=seq.toString(QKeySequence.PortableText)
                if any(key==item or key.startswith(item+", ") or item.startswith(key+", ") for item in conflicts):
                    blocked.append(key);continue
                sc=QShortcut(seq,k);sc.setContext(Qt.WidgetWithChildrenShortcut)
                sc.activated.connect(lambda action=action:self._dispatch(action,registry,serial))
                self._shortcuts[action]=sc
            k.lbl_kasse.setToolTip("Aktives zentrales Shortcut-Profil: "+self.profile+
                ". Zahlungen, Sammelgruppen und Belege sind in der Kassenvorbereitung nicht freigegeben."+
                (" Nicht gebundene globale/reservierte Tastenkürzel: "+", ".join(sorted(blocked)) if blocked else ""))
        def failed(_error):
            if self._matches(registry,serial) and k._context():
                k.lbl_kasse.setToolTip("Zentrale Kassen-Shortcuts nicht verfügbar; keine Tastenkürzel aktiv.")
        k.app._submit(registry.read,done,on_error=failed,foreground=False)
    def _dispatch(self,action,registry,serial):
        k=self.kasse
        # Existing Kasse guards check context, modal/worker and stale cart.
        if (action not in self._shortcuts or not self._matches(registry,serial)
                or not k._context()):return
        if action=="suche":
            if k._can_change() and k._loaded and k.e_search.isEnabled():
                k.e_search.setFocus();k.e_search.selectAll()
        elif action=="menge_plus" and k._can_edit():k._change_qty(1)
        elif action=="menge_minus" and k._can_edit():k._change_qty(-1)
        elif action=="entfernen" and k._can_change():k._remove()
        elif action=="leeren" and k._can_change():k._clear()
        elif action=="rabatt" and k._can_edit():k._rabatt()
