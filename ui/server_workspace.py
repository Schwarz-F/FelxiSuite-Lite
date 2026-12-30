
"""Native, bewusst begrenzte Sortware-Arbeitsumgebung für Serverbetrieb."""
from __future__ import annotations

from uuid import uuid4
from datetime import datetime, date

from PySide6.QtCore import QSize, QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QPlainTextEdit,
    QPushButton, QStackedWidget, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QMessageBox)
from services.server_client import ServerClient, ServerError
from ui.sizing import app_icon, fit_to_screen
from ui.kit import fmt_eur
from ui.login_dialog import LOGIN_QSS, MUTED, login_brand, _PwFeld, set_health_status
from ui.shell import ICONS, svg_icon

# Only implemented shared master-data fields; all other returned fields are
# preserved on full replacement. No payments, inventory or local applications.
FIELDS = {
    "customers": (("kundennr","Kundennummer"),("name","Name"),("name2","Namenszusatz"),
                  ("strasse","Straße"),("plz","PLZ"),("ort","Ort"),("land","Land"),
                  ("ansprechpartner","Ansprechpartner"),("email","E-Mail"),("telefon","Telefon")),
    "products": (("artikelnr","Artikelnummer"),("name","Name"),("ean","EAN"),("warengruppe","Warengruppe"),
                 ("einheit","Einheit"),("mwst","MwSt. (%)"),("ek_preis","Einkaufspreis"),("vk_preis","Verkaufspreis (brutto)"),
                 ("beschreibung","Beschreibung")),
    "suppliers": (("lieferantennr","Lieferantennummer"),("name","Name"),("ansprechpartner","Ansprechpartner"),
                  ("strasse","Straße"),("plz","PLZ"),("ort","Ort"),("land","Land"),
                  ("email","E-Mail"),("telefon","Telefon"),("web","Website")),
}
NAMES={"customers":"Kunden","products":"Artikel","suppliers":"Lieferanten","order-drafts":"Auftragsentwürfe"}
NUMERIC={"mwst","ek_preis","vk_preis"}


def button(text, *, secondary=False):
    b=QPushButton(text)
    if secondary: b.setProperty("class","secondary")
    return b


class _Signals(QObject):
    done=Signal(int,object,object)


class _Task(QRunnable):
    def __init__(self, number, fn):
        super().__init__()
        self.number=number; self.fn=fn; self.signals=_Signals()

    def run(self):
        try:
            result=self.fn()
        except ServerError as exc:
            self.signals.done.emit(self.number,None,exc)
        except Exception:
            self.signals.done.emit(self.number,None,ServerError("Serveranfrage konnte nicht verarbeitet werden.",uncertain=True))
        else:
            self.signals.done.emit(self.number,result,None)
        finally:
            self.fn=None


class _RecordDialog(QDialog):
    def __init__(self,resource,data,parent):
        super().__init__(parent)
        self.setWindowTitle(NAMES[resource]+" · Stammdaten")
        self.data=dict(data)
        form=QFormLayout(self); self.fields={}
        for key,label in FIELDS[resource]:
            edit=QLineEdit("" if data.get(key) is None else str(data.get(key)))
            edit.setAccessibleName(label)
            if key == FIELDS[resource][0][0] and key in data:
                edit.setReadOnly(True)
                edit.setToolTip("Die Geschäftsnummer ist im Server-Pilot nach Anlage unveränderlich.")
            form.addRow(label,edit); self.fields[key]=edit
        self.error=QLabel(""); self.error.setWordWrap(True); form.addRow(self.error)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Speichern")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)
        fit_to_screen(self,480,520,min_w=350,min_h=320)

    def accept(self):
        number,name=list(self.fields)[:2]
        if not self.fields[number].text().strip() or not self.fields[name].text().strip():
            self.error.setText("Nummer und Name sind erforderlich."); return
        result=dict(self.data)
        for key,edit in self.fields.items():
            raw=edit.text().strip()
            if key in NUMERIC:
                if raw:
                    try:
                        import math
                        amount=float(raw.replace(",","."))
                        if not math.isfinite(amount) or amount<0: raise ValueError
                    except ValueError:
                        self.error.setText("Bitte einen gültigen, nichtnegativen Betrag eingeben.");return
                    result[key]=amount
                else:
                    result.pop(key,None)
            else:
                if raw or key in result:
                    result[key]=raw
        self.data=result
        super().accept()


# Auch der historische Pilot verwendet den originalen DokumentEditor.
# Kompatibilitätsname für bisherige automatisierte GUI-Regressionen.
def _OrderDraftDialog(*args, **kwargs):
    # The login/scope boundary must not import the local document stack until
    # an authenticated user actually opens the existing native editor.
    from ui.dokument_editor import DokumentEditor
    return DokumentEditor(*args, **kwargs)


class ServerWorkspace(QMainWindow):
    """No local DB, local rights, auto mail or finance services are loaded."""
    from ui.server_shell_switch import server_switch_shell,server_toggle_shell
    from ui.server_general_ui import (server_general_available_modules,server_general_module_visible,
                                       server_general_apply_visibility,server_general_reset_view)
    def __init__(self,url,*,client=None,local_restart=None,shared_ui=False,shared_write_preview=False):
        super().__init__()
        self.client=client or ServerClient(url)
        self.local_restart=local_restart
        self._shared_ui=bool(shared_ui)
        self._ansicht_modus="ribbon"  # original page layout must not assume Sidebar fallback
        self._shared_write_preview=bool(shared_write_preview)
        self._shared_page=None;self._customer_source=None;self._customer_ticket=None;self._shared_saved_number=None;self._shared_confirmation_receipt=None
        self._shared_sources={};self._shared_tickets={};self._shared_pages={};self._shared_binding=False
        self.tabs=None
        self.session=None
        self._generation=0; self._next_job=0; self._jobs={}; self._busy=False
        self._rows=[]; self._resource=None; self._pending_write=None
        self._event_job=None;self._event_cursors={};self._pending_refresh=set()
        self._modal_depth=0;self._last_sync=None;self._sync_offline=False
        self._sender_accounts_dialog=None;self._archive_mail_dialog=None;self._draft_editor=None;self._draft_preview_dialog=None;self._order_confirm_dialog=None;self._attachment_dialog=None;self._inventory_dialog=None;self._inventory_pending=None
        self._inventory_reconcile_required=False
        self._login_view=None;self._health_job=None;self._last_health=None;self._closing=False
        self.setWindowTitle("FelxiSuite Lite · Serverbetrieb (Pilot)")
        self.setWindowIcon(app_icon())
        from ui.server_window_glass import ServerGlassRoot, ServerWindowGlass, supported as glass_supported
        self.server_glass_supported=bool(self._shared_ui and glass_supported())
        root=ServerGlassRoot(self) if self.server_glass_supported else QWidget()
        self.setCentralWidget(root); layout=QVBoxLayout(root)
        self.fensterglas=ServerWindowGlass(self) if self.server_glass_supported else None
        self._vollbild_vorher_maximiert=False
        from PySide6.QtGui import QShortcut,QKeySequence
        self._vollbild_shortcut=QShortcut(QKeySequence('F11'),self)
        self._vollbild_shortcut.activated.connect(self._vollbild_umschalten)
        layout.setContentsMargins(0,0,0,0)
        self.stack=QStackedWidget(); layout.addWidget(self.stack,1)
        self.login_page=QWidget(); self.login_page.setObjectName("serverLoginPage")
        self.login_page.setStyleSheet(LOGIN_QSS+" QWidget#serverLoginPage { background: #1e1e1e; } QPushButton#loginPrimary:disabled {background: #3a3a3a; color: #8a8a8a;}")
        box=QVBoxLayout(self.login_page);box.setContentsMargins(16,16,16,8)
        card=QFrame();card.setObjectName("loginCard");box.addWidget(card,1)
        lay=QVBoxLayout(card);lay.setContentsMargins(28,22,28,18);lay.setSpacing(6)
        lay.addLayout(login_brand(self,app_icon()));lay.addSpacing(14)
        # Verbindung wird unabhängig von der Anmeldung geprüft; keine Zugangsdaten.
        self.health_status=QLabel();set_health_status(self.health_status,pending=True)
        self.health_status.setObjectName("fieldLabel")
        self.health_status.setAccessibleName("Server-Erreichbarkeit");self.health_status.setToolTip(self.client.base_url)
        self.health_status.setWordWrap(True)
        self.test=QPushButton("Prüfen");self.test.setObjectName("loginSecondary")
        self.test.clicked.connect(self._test)
        health_row=QHBoxLayout();health_row.addWidget(self.health_status,1);health_row.addWidget(self.test)
        lay.addLayout(health_row)
        self.health_detail=QLabel("Letzte erfolgreiche Prüfung: noch nicht bestätigt");self.health_detail.setToolTip(self.client.base_url);self.health_detail.setObjectName("loginSubtitle")
        self.health_detail.setTextFormat(Qt.PlainText);self.health_detail.setWordWrap(True)
        lay.addWidget(self.health_detail)
        self.login_sync=QLabel("Abgleich: nicht angemeldet")
        self.login_sync.setAccessibleName("Abgleich vor Anmeldung");self.login_sync.setObjectName("loginSubtitle")
        self.login_sync.setWordWrap(True);lay.addWidget(self.login_sync);lay.addSpacing(8)
        for label in ("Benutzername","Passwort"):
            lbl=QLabel(label);lbl.setObjectName("fieldLabel");lay.addWidget(lbl)
            edit=QLineEdit() if label=="Benutzername" else _PwFeld()
            edit.setAccessibleName("Server-"+label);edit.setMinimumHeight(40);lbl.setBuddy(edit);lay.addWidget(edit)
            if label=="Benutzername":
                self.username=edit;lay.addSpacing(8)
            else:
                self.password=edit;edit.setEchoMode(QLineEdit.Password)
        self.username.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self._login)
        self.status=QLabel(""); self.status.setObjectName("loginSubtitle")
        self.status.setWordWrap(True);lay.addWidget(self.status)
        lay.addSpacing(6)
        self.login=QPushButton("Anmelden");self.login.setObjectName("loginPrimary");self.login.setMinimumHeight(44)
        self.login.setCursor(Qt.PointingHandCursor);self.login.clicked.connect(self._login);lay.addWidget(self.login)
        footer_row=QHBoxLayout();footer_row.setContentsMargins(0,4,0,0)
        self.local=QPushButton("Datenquelle");self.local.setObjectName("loginSecondary")
        self.local.setIcon(svg_icon(ICONS["Einstellungen"],MUTED,18));self.local.setIconSize(QSize(18,18))
        self.local.setToolTip("Lokalen Modus öffnen");self.local.clicked.connect(self._local_mode);footer_row.addWidget(self.local)
        footer_row.addStretch(1)
        end=QPushButton("Beenden");end.setObjectName("loginSecondary");end.clicked.connect(self.close);footer_row.addWidget(end)
        lay.addLayout(footer_row)
        footer=QLabel(f"© {date.today().year} FelxiSuite Lite");footer.setObjectName("loginFooter");footer.setAlignment(Qt.AlignCenter);box.addWidget(footer)
        self._login_status_layout=lay
        self.stack.addWidget(self.login_page)
        from ui.server_workspace_style import ServerCommandBand, workspace_band, style_workspace_table
        self.workspace_page=page=QWidget();body=QVBoxLayout(page)
        self._workspace_layout=body
        body.setContentsMargins(0,0,0,0);body.setSpacing(0)
        top,row=workspace_band(page)
        heading=QLabel("FelxiSuite Lite");heading.setObjectName("ribbonBrandName")
        row.addWidget(heading);row.addWidget(QLabel("Serverbetrieb"));row.addStretch()
        self.workspace_local=button("Lokalen Modus öffnen",secondary=True)
        self.workspace_local.clicked.connect(self._local_mode);row.addWidget(self.workspace_local)
        self.lock=button("Sperren",secondary=True);self.lock.clicked.connect(lambda:self._clear("Gesperrt. Erneut anmelden."))
        self.logout=button("Abmelden",secondary=True);self.logout.clicked.connect(lambda:self._clear("Abgemeldet."))
        row.addWidget(self.lock);row.addWidget(self.logout);body.addWidget(top)
        commands=ServerCommandBand(page);self.command_band=commands;body.addWidget(commands)
        self.create=commands.add_command("Neu","plus");self.create.clicked.connect(self._create)
        self.edit=commands.add_command("Bearbeiten","edit");self.edit.clicked.connect(self._edit)
        self.reload=commands.add_command("Aktualisieren","refresh");self.reload.clicked.connect(self._load_rows)
        self.attachments=commands.add_command("Anlagen …","paperclip")
        self.attachments.clicked.connect(self._open_attachments);self.attachments.hide()
        self.inventory=commands.add_command("Lagerpilot …","box_in")
        self.inventory.clicked.connect(self._open_inventory);self.inventory.hide()
        self.retry=commands.add_command("Offene Änderung erneut übertragen","undo")
        self.retry.clicked.connect(self._retry_write);self.retry.hide()
        filter_frame,controls=workspace_band(page,name="",margins=(6,6,6,6))
        controls.addWidget(QLabel("Unternehmen"))
        self.company=QComboBox();self.company.setAccessibleName("Server-Unternehmen")
        self.company.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);self.company.setMinimumContentsLength(12)
        self.company.activated.connect(lambda _:self._select_company());controls.addWidget(self.company,1)
        controls.addWidget(QLabel("Bereich"))
        self.resource=QComboBox();self.resource.setAccessibleName("Stammdatenbereich")
        self.resource.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);self.resource.setMinimumContentsLength(12)
        self.resource.activated.connect(lambda _:self._switch_resource());controls.addWidget(self.resource,1)
        self.search=QLineEdit();self.search.setPlaceholderText("Nummer oder Name suchen");self.search.setAccessibleName("Stammdatensuche")
        self.search.textChanged.connect(self._show_rows);controls.addWidget(self.search,2)
        body.addWidget(filter_frame)
        self.info=QLabel("Server-Pilot für gemeinsame Stammdaten und, falls freigegeben, Auftragsentwürfe. Ausgestellte Dokumente, Kasse und Mail sind nicht verfügbar.")
        self.info.setWordWrap(True);self.info.setContentsMargins(6,3,6,3);body.addWidget(self.info)
        self.endpoint=QLabel(self.client.base_url);self.endpoint.setTextFormat(Qt.PlainText);self.endpoint.setContentsMargins(6,3,6,3)
        self.endpoint.setWordWrap(True)
        self.table=QTableWidget(0,4);self.table.setHorizontalHeaderLabels(["Nummer","Name","Ort / Artikelgruppe","Revision"])
        self.table.setSelectionMode(QTableWidget.SingleSelection);self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        style_workspace_table(self.table)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3,QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_controls);self.table.doubleClicked.connect(lambda _:self._edit())
        body.addWidget(self.table,1);body.addWidget(self.endpoint);self.stack.addWidget(page)
        self.sync_status=QLabel("Live-Abgleich: nicht angemeldet")
        self.sync_status.setAccessibleName("Status Server-Liveabgleich")
        self.sync_status.setWordWrap(True);self.sync_status.setContentsMargins(6,3,6,3);body.addWidget(self.sync_status)
        if self._shared_ui:
            # This diagnostic-only layout remains available to integration
            # tests; normal startup uses the existing application shell.
            for i in range(body.count()):
                w=body.itemAt(i).widget()
                if w is not None and w is not self.sync_status:w.hide()
            # Match the ordinary BelegApp status bar. Server live sync is a
            # status item, not an extra panel in the workspace.
            from PySide6.QtWidgets import QStatusBar
            body.removeWidget(self.sync_status)
            self.sync_status.setContentsMargins(0,0,6,0)
            self.sync_status.setWordWrap(False)
            self.setStatusBar(QStatusBar(self))
            self.statusBar().addPermanentWidget(self.sync_status)
            self.statusBar().hide()
        self.timer=QTimer(self);self.timer.timeout.connect(self._check_expiry);self.timer.start(500)
        self.poll_timer=QTimer(self);self.poll_timer.setInterval(2000)
        self.poll_timer.timeout.connect(self._poll_events)
        self.health_timer=QTimer(self);self.health_timer.setInterval(15000)
        self.health_timer.timeout.connect(self._health_tick)
        self._update_controls()
        self.username.setFocus()
        QTimer.singleShot(0,self._test)

    def _set_view(self,authenticated):
        if self._login_view == (not authenticated):return
        self._login_view=not authenticated
        if not authenticated and self.fensterglas is not None:self.fensterglas.deactivate()
        if not authenticated and self.isFullScreen():self.showNormal()
        if authenticated or self._closing:
            self.health_timer.stop()
        else:
            self.health_timer.start()
        self.setMinimumSize(0,0)
        self.login_page.setSizePolicy(QSizePolicy.Ignored if authenticated else QSizePolicy.Preferred,QSizePolicy.Ignored if authenticated else QSizePolicy.Preferred)
        self.workspace_page.setSizePolicy(QSizePolicy.Preferred if authenticated else QSizePolicy.Ignored,QSizePolicy.Preferred if authenticated else QSizePolicy.Ignored)
        self.stack.setCurrentIndex(1 if authenticated else 0)
        self.status.setObjectName("" if authenticated else "loginSubtitle")
        if authenticated:
            if self._shared_ui:
                self.status.setWordWrap(False)
                self.statusBar().addWidget(self.status,1)
                self.statusBar().show()
                self.setWindowTitle("FelxiSuite Lite")
            else:
                self._workspace_layout.insertWidget(self._workspace_layout.count()-1,self.status)
                self.setWindowTitle("FelxiSuite Lite - Serverbetrieb (Pilot)")
            self.status.show()
            fit_to_screen(self,1080,690,min_w=650,min_h=430)
        else:
            from core.github_updates import VERSION
            if self._shared_ui:
                self.statusBar().removeWidget(self.status)
                self.statusBar().hide()
                self.status.setWordWrap(True)
            self._login_status_layout.insertWidget(self._login_status_layout.indexOf(self.login)-1,self.status);self.status.show()
            self.setWindowTitle(f"Anmeldung - FelxiSuite Lite {VERSION}")
            self.login_page.layout().activate()
            fit_to_screen(self,480,self.login_page.sizeHint().height()+8,min_w=400,min_h=360)
            self.username.setFocus()
        if authenticated:self._apply_scoped_glass()

    def _apply_scoped_glass(self):
        if self.fensterglas is not None:
            self.fensterglas.activate_scope(getattr(self,'_appearance_preferences',None))
            if hasattr(self,'darstellung'):self.darstellung._fenstereffekt_status()

    def paintEvent(self,event):
        super().paintEvent(event)
        if getattr(self,'fensterglas',None) is not None:self.fensterglas.draw()

    def _ist_topbar_drag_flaeche(self,gx,gy):
        from ui.server_window_glass import drag_area
        return drag_area(self,gx,gy)

    def _vollbild_umschalten(self):
        if self._login_view:return
        g=self.fensterglas
        if g is not None and g.arbeitsflaeche_verfuegbar():g.arbeitsflaeche_umschalten();return
        if self.isFullScreen():
            self.showMaximized() if self._vollbild_vorher_maximiert else self.showNormal()
        else:
            self._vollbild_vorher_maximiert=self.isMaximized();self.showFullScreen()

    def _submit(self,fn,on_result,*,foreground=True,on_error=None):
        self._next_job+=1; num=self._next_job
        worker=_Task(num,fn)
        self._jobs[num]=(worker,self._generation,on_result,foreground,on_error)
        worker.signals.done.connect(self._complete,Qt.QueuedConnection)
        if foreground:self._busy=True;self._update_controls()
        QThreadPool.globalInstance().start(worker)
        return num

    @Slot(int,object,object)
    def _complete(self,num,result,error):
        record=self._jobs.pop(num,None)
        if record is None:return
        _,generation,callback,foreground,on_error=record
        if generation!=self._generation:
            # Successful old login/scope response may have minted a new token.
            from services.server_client import ServerSession
            if isinstance(result,ServerSession):
                self._submit(lambda:self.client.logout(result),lambda _:None,foreground=False)
            return
        if foreground:self._busy=False
        if error is not None:
            if (foreground or on_error is not None) and isinstance(error,ServerError) and error.status in (401,403) and self.session:
                self._clear("Sitzung oder Freigabe nicht mehr gültig. Bitte erneut anmelden.")
            elif on_error is not None:
                on_error(error)
            elif foreground:
                if self._pending_write and self._pending_write.get("in_flight"):
                    self._pending_write["in_flight"]=False
                    if error.uncertain:
                        self.status.setText("Änderung nicht bestätigt. Nur dieselbe Änderung kann erneut übertragen werden; keine neue Anlage starten.")
                    else:
                        self._pending_write=None
                        self.status.setText(str(error))
                else:
                    self.status.setText(str(error))
        else:
            try: callback(result)
            except Exception:
                self.status.setText("Serverantwort konnte nicht verarbeitet werden.")
        self._update_controls()
        # Success of a foreground request may release a deferred event refresh.
        # Failures do not instantly retry a failing list in a tight loop.
        if error is None:
            self._drain_live_refresh()

    def _update_controls(self):
        authenticated=self.session is not None and not self.session.expired
        available=authenticated and not self._busy and self._resource is not None and self.session.allowed(self._resource,"read")
        writable=available and self.session.allowed(self._resource,"write") and self._pending_write is None
        self._set_view(authenticated)
        self.login.setEnabled(not self._busy and not authenticated)
        self.test.setEnabled(not self._busy and not authenticated and self._health_job is None)
        self.username.setEnabled(not self._busy and not authenticated)
        self.password.setEnabled(not self._busy and not authenticated)
        self.lock.setEnabled(authenticated or self._busy)
        self.logout.setEnabled(authenticated or self._busy)
        self.company.setEnabled(authenticated and not self._busy and self._pending_write is None and self._inventory_pending is None and self._modal_depth==0)
        self.resource.setEnabled(authenticated and not self._busy and bool(self.session.company_id) and self._pending_write is None)
        self.retry.setVisible(authenticated and self._pending_write is not None)
        self.retry.setEnabled(authenticated and not self._busy and self._pending_write is not None)
        self.search.setEnabled(bool(available));self.reload.setEnabled(bool(available))
        self.create.setEnabled(bool(writable));self.edit.setEnabled(bool(writable and self.table.currentRow()>=0))
        attachment_visible=authenticated and self._resource=="order-drafts" and self.client.attachments_allowed(self.session,"read")
        self.attachments.setVisible(bool(attachment_visible))
        self.attachments.setEnabled(bool(attachment_visible and available and self.table.currentRow()>=0
                                         and self._pending_write is None and self._attachment_dialog is None))
        inventory_visible=authenticated and self.client.inventory_allowed(self.session,"read")
        self.inventory.setVisible(bool(inventory_visible))
        self.inventory.setEnabled(bool(inventory_visible and not self._busy and self._pending_write is None
                                       and self._modal_depth==0 and self._inventory_dialog is None))
        self.local.setEnabled(self.local_restart is not None)
        self.workspace_local.setEnabled(self.local_restart is not None)
        if self._shared_ui and self.tabs is not None:
            self.tabs.company_pick.setEnabled(not self._busy and not self._modal_depth and authenticated and self._pending_write is None)
            for kind,page in self._shared_pages.items():
                usable=bool(authenticated and kind in self._shared_tickets and not self._busy and self._pending_write is None)
                page.setEnabled(usable)
                if kind=="order-drafts":self.beleg_dokumente_tab.setEnabled(usable)
                detail=getattr(page,"detail_host",None) if kind in ("customers","company-profile") else (getattr(page,"panel",None) if kind=="products" else getattr(page,"detail",None) if kind=="suppliers" else None)
                if detail is not None:detail.setEnabled(usable)
            if getattr(self,"wws_tab",None) is not None:
                inventory_usable=bool(authenticated and "inventory" in self._shared_tickets and not self._busy and self._pending_write is None)
                detail=getattr(self.wws_tab,"lagerort_edit_mode",None)
                if detail is not None:detail.host.setEnabled(inventory_usable)
                self.wws_tab.t_bestand.setEnabled(inventory_usable);self.wws_tab.t_locs.setEnabled(inventory_usable)
            self.tabs.zustand_aktualisieren()

    def _health_tick(self):
        if self.isVisible() and self._login_view and not self._closing:
            self._test()

    def _test(self):
        if self._closing or self._busy or self.session or self._health_job is not None:return
        set_health_status(self.health_status,pending=True)
        def succeeded(_):
            self._health_job=None;self._last_health=datetime.now()
            if self.session:return
            set_health_status(self.health_status)
            self._health_hint()
        def failed(error):
            self._health_job=None
            if self.session:return
            set_health_status(self.health_status,error)
            self._health_hint()
        self._health_job=self._submit(self.client.health,succeeded,foreground=False,on_error=failed)
        self._update_controls()

    def _health_hint(self):
        stamp=self._last_health.strftime("%H:%M:%S") if self._last_health else "noch nicht bestätigt"
        self.health_detail.setText(f"Letzte erfolgreiche Prüfung: {stamp}")

    def _login(self):
        if self._busy or self.session:return
        username=self.username.text().strip(); password=self.password.text()
        self.password.clear()
        if not username or not password:
            self.status.setText("Bitte Benutzername und Passwort eingeben.");return
        self.status.setText("Anmeldung läuft …")
        self._submit(lambda:self.client.login(username,password),self._authenticated)

    def _authenticated(self,session):
        self.session=session
        self._last_health=datetime.now();set_health_status(self.health_status);self._health_hint()
        self.password.clear();self.company.blockSignals(True);self.company.clear()
        self.company.addItem("Unternehmen auswählen",None)
        index=0
        for member in session.memberships:
            scope=(member["tenant_id"],member["company_id"])
            self.company.addItem(f'{member.get("tenant_name","Mandant")} · {member.get("company_name","Unternehmen")}',scope)
            if scope==(session.tenant_id,session.company_id):index=self.company.count()-1
        self.company.setCurrentIndex(index);self.company.blockSignals(False)
        self._setup_resources()
        self._start_live_scope()

    def _reset_rows(self):
        if self._shared_ui:self._clear_shared_rows()
        self._rows=[];self.search.clear();self.table.clearContents();self.table.setRowCount(0)

    def _setup_resources(self):
        self._reset_rows();self.resource.blockSignals(True);self.resource.clear()
        for key,title in NAMES.items():
            if key == "order-drafts" and "order_drafts" not in self.client.features:continue
            if self.session.allowed(key,"read"):self.resource.addItem(title,key)
        self.resource.blockSignals(False)
        self._resource=self.resource.currentData()
        self.status.setText("Unternehmen auswählen." if not self.session.company_id else
                            "Keine freigegebenen Stammdatenbereiche." if not self._resource else "Stammdaten werden geladen …")
        if self._shared_ui:self._build_shared()
        if self._resource:self._load_rows()

    def _build_shared(self):
        from ui.workspace_shell import create_workspace_shell
        from application.customer_data_source import ServerCustomerDataSource
        from application.product_data_source import ServerProductDataSource
        from application.supplier_data_source import ServerSupplierDataSource
        from application.order_draft_data_source import ServerOrderDraftDataSource
        from application.inventory_data_source import ServerInventoryDataSource
        from application.inventory_journal_data_source import ServerInventoryJournalDataSource
        from application.inventory_reports_data_source import ServerInventoryReportsDataSource
        from services.server_inventory_reports import allowed as inventory_reports_allowed
        from services.server_inventory_journal import allowed as inventory_journal_allowed
        from application.company_data_source import ServerCompanyDataSource
        from application.server_user_data_source import ServerUserDataSource
        from application.server_dashboard_data_source import ServerDashboardDataSource
        from tabs.dashboard_tab import DashboardTab
        from tabs.firma_tab import FirmaTab
        from tabs.benutzer_panel import BenutzerRechtePanel
        from tabs.kunden_tab import KundenTab
        from tabs.artikelverwaltung_tab import ArtikelverwaltungTab
        from tabs.uebersicht_tab import UebersichtTab
        from warenwirtschaft import WarenwirtschaftTab
        from ui.ribbon import A
        self._shared_binding=True
        try:
            self._shared_sources={"customers":ServerCustomerDataSource(supplier_references="supplier_references" in self.client.features),"products":ServerProductDataSource(),
                                  "suppliers":ServerSupplierDataSource(reference_edit="supplier_reference_edit" in self.client.features),"order-drafts":ServerOrderDraftDataSource(),"inventory":ServerInventoryDataSource(),"inventory-journal":ServerInventoryJournalDataSource(),"inventory-reports":ServerInventoryReportsDataSource(),"company-profile":ServerCompanyDataSource(supplier_references="supplier_references" in self.client.features),"company-users":ServerUserDataSource(),"dashboard-summary":ServerDashboardDataSource()}
            self._shared_tickets={}
            for kind,source in self._shared_sources.items():
                if kind=="inventory-reports":
                    if inventory_reports_allowed(self.client,self.session):self._shared_tickets[kind]=source.begin(self.session)
                    continue
                if kind=="inventory-journal":
                    if inventory_journal_allowed(self.client,self.session):self._shared_tickets[kind]=source.begin(self.session)
                    continue
                if kind=="inventory":
                    if self.client.inventory_allowed(self.session,"read") and self.session.allowed("products","read"):
                        self._shared_tickets[kind]=source.begin(self.session)
                    continue
                needed={"order-drafts":"order_drafts","company-profile":"company_profile_revision","company-users":"company_users_read","dashboard-summary":"dashboard_summary"}.get(kind)
                if needed and needed not in self.client.features:continue
                if self.session.allowed(kind,"read"):
                    self._shared_tickets[kind]=source.begin(self.session)
            self._customer_source=self._shared_sources["customers"]
            self._customer_ticket=self._shared_tickets.get("customers")
            if "dashboard-summary" in self._shared_tickets:
                self._shared_sources["dashboard-summary"].enable_recent(self.session,self.client)
                self._shared_sources["dashboard-summary"].enable_stock_warnings(self.session,self.client)
            if not self._shared_write_preview or "resource_revision" not in self.client.features:
                self._customer_source.read_only=True
            if not self._shared_write_preview or "resource_revision" not in self.client.features:
                self._shared_sources["products"].read_only=True
            if (self._shared_write_preview and "resource_revision" in self.client.features
                    and self.session.allowed("suppliers","write")):
                self._shared_sources["suppliers"].enable_writes()
            if self._shared_write_preview and "company-profile" in self._shared_tickets and self.session.allowed("company-profile","write"):
                self._shared_sources["company-profile"].enable_writes()
            if (self._shared_write_preview and "resource_revision" in self.client.features
                    and {"order-drafts","customers","products"}<=set(self._shared_tickets)
                    and self.session.allowed("order-drafts","write")):
                self._shared_sources["order-drafts"].enable_writes(self.session)
            if "order-drafts" in self._shared_tickets and self.client.internal_order_read_allowed(self.session):
                self._shared_sources["order-drafts"].enable_confirmed_read(self.session)
                if self.client.followup_allowed(self.session):
                    self._shared_sources["order-drafts"].enable_followup_read(self.session)
                    if "invoice_drafts" in self.client.features:self._shared_sources["order-drafts"].enable_invoice_read(self.session)
                    if self.client.standalone_invoice_allowed(self.session):self._shared_sources["order-drafts"].enable_standalone_invoice_read(self.session)
                from services.server_confirmation_archive import allowed as archive_allowed
                if archive_allowed(self.client,self.session):self._shared_sources["order-drafts"].enable_archive_read(self.session)
                from services.server_invoice_issuance_rehearsal import allowed as rehearsal_allowed
                if rehearsal_allowed(self.client,self.session):self._shared_sources["order-drafts"].enable_rehearsal_read(self.session)
            from services.server_contract_drafts import allowed as contract_allowed
            if "order-drafts" in self._shared_tickets and contract_allowed(self.client,self.session):
                self._shared_sources["order-drafts"].enable_contract_read(self.session)
            from services.server_travel_drafts import allowed as travel_allowed
            if "order-drafts" in self._shared_tickets and travel_allowed(self.client,self.session):
                self._shared_sources["order-drafts"].enable_travel_read(self.session)
                from services.server_travel_clarifications import allowed as clarification_allowed
                if clarification_allowed(self.client,self.session,shared=True):
                    self._shared_sources["order-drafts"].enable_clarification_read(self.session)
            from services.server_travel_contract_drafts import allowed as travel_contract_allowed
            if "order-drafts" in self._shared_tickets and travel_contract_allowed(self.client,self.session):
                self._shared_sources["order-drafts"].enable_travel_contract_read(self.session)
            from services.server_travel_contract_invoices import allowed as travel_contract_invoice_allowed
            if "order-drafts" in self._shared_tickets and travel_contract_invoice_allowed(self.client,self.session):
                self._shared_sources["order-drafts"].enable_travel_contract_invoice_read(self.session)
            from services.server_creditor_invoice_drafts import allowed as creditor_allowed
            if "order-drafts" in self._shared_tickets and creditor_allowed(self.client,self.session):
                self._shared_sources["order-drafts"].enable_creditor_read(self.session)
            if self.tabs is None:
                self.tabs=create_workspace_shell("ribbon", presentation_preferences=(True,"symbole"), persist_presentation=False)
                # Fence local profile/ticket paths before attaching the shell.
                self.tabs.ticket_bell.server_notifications(None)
                self._workspace_layout.insertWidget(0,self.tabs,1)
                self.tabs.act_profil.setEnabled(False);self.tabs.act_passwort.setEnabled(False)
                self.tabs.menu_tickets.menuAction().setVisible(False)
                self.tabs.menu_tickets.setEnabled(False)
                self.tabs.act_support_ticket.setEnabled(False)
                self.tabs.act_einstellungen.setEnabled(False)
                self.tabs.logout_requested.connect(lambda:self._clear("Abgemeldet."),Qt.QueuedConnection)
                self.tabs.sperren_requested.connect(lambda:self._clear("Gesperrt. Erneut anmelden."),Qt.QueuedConnection)
                self.tabs.company_pick.currentIndexChanged.connect(self._shared_company_changed)
                self._shared_page=KundenTab(self,data_source=self._customer_source)
                self.uebersicht_tab=UebersichtTab(self,data_source=self._shared_sources["order-drafts"],verankern=False)
                self.beleg_dokumente_tab=UebersichtTab(self,bereich="dokumente",data_source=self._shared_sources["order-drafts"],verankern=False)
                self.artikelverwaltung_tab=ArtikelverwaltungTab(self,data_source=self._shared_sources["products"])
                self.wws_tab=WarenwirtschaftTab(self,artikel=self.artikelverwaltung_tab,server_supplier_source=self._shared_sources["suppliers"],server_inventory_source=self._shared_sources["inventory"],server_journal_source=self._shared_sources["inventory-journal"],server_reports_source=self._shared_sources["inventory-reports"])
                self.dashboard_tab=DashboardTab(self,data_source=self._shared_sources["dashboard-summary"])
                self.firma_tab=FirmaTab(self,data_source=self._shared_sources["company-profile"])
                self.benutzer_panel=BenutzerRechtePanel(self,data_source=self._shared_sources["company-users"])
                self.benutzer_panel.tree=self.benutzer_panel.user_tree
                from tabs.dokumente_tab import DokumenteTab
                from services.server_design_workspace import ServerDocumentDesignProvider
                self.dokumente_tab=DokumenteTab(self,data_source=ServerDocumentDesignProvider(self))
                self.design_panel=self.dokumente_tab
                from ui.server_administration_panel import ServerAdministrationPanel
                self.administration_panel=ServerAdministrationPanel(self)
                from ui.kommunikation_tab import KommunikationTab
                from services.server_mail_workspace import ServerMailProvider
                self.kommunikation_tab=KommunikationTab(self,data_source=ServerMailProvider(self))
                self.mail_history_panel=self.kommunikation_tab # compatibility alias, not a second UI
                from application.server_ribbon_preferences import ServerRibbonPreferences
                from ui.ribbon_editor import RibbonEditorPanel
                self._ribbon_preferences=ServerRibbonPreferences()
                self.ribbon_editor=RibbonEditorPanel(self,owner=None,preference_provider=self._ribbon_preferences)
                from application.server_appearance_preferences import ServerAppearancePreferences
                from ui.darstellung_panel import DarstellungPanel
                self._appearance_preferences=ServerAppearancePreferences()
                self.darstellung=DarstellungPanel(self,preference_provider=self._appearance_preferences)
                from application.server_shortcut_preferences import ServerShortcutPreferences
                from ui.server_tastatur import ServerTastaturManager
                from ui.tastatur import TastaturPanel
                self._shortcut_preferences=ServerShortcutPreferences()
                self.tastatur_manager=ServerTastaturManager(self,self._shortcut_preferences)
                self.tastatur=TastaturPanel(self,preference_provider=self._shortcut_preferences)
                from application.server_general_preferences import ServerGeneralPreferences
                from ui.allgemein_panel import AllgemeinPanel
                self._general_preferences=ServerGeneralPreferences()
                self.allgemein=AllgemeinPanel(self,preference_provider=self._general_preferences)
                from ui.zahlungsbedingungen_panel import ZahlungsbedingungenPanel
                self.payment_terms_panel=ZahlungsbedingungenPanel(self,server_mode=True)
                from ui.stammdaten_daten_panel import StammdatenDatenPanel
                from ui.server_customer_property_designer import ServerCustomerPropertyDesigner
                self._property_designer=ServerCustomerPropertyDesigner(self)
                self.daten_panel=StammdatenDatenPanel(self,data_provider=self._property_designer)
                self._shared_settings_host=QWidget()
                self._shared_pages={"customers":self._shared_page,"products":self.artikelverwaltung_tab,
                                    "suppliers":self.wws_tab.panel_lieferanten,"order-drafts":self.uebersicht_tab,
                                    "company-profile":self.firma_tab,"company-users":self.benutzer_panel,"dashboard-summary":self.dashboard_tab}
                self.tabs.addTab(self.dashboard_tab,"Dashboard")
                self.tabs.addTab(self.uebersicht_tab,"Aufträge")
                docs_idx=self.tabs.addTab(self.beleg_dokumente_tab,"Dokumente")
                self.tabs.setTabVisible(docs_idx,False)
                self.tabs.addTab(self._shared_page,"Kunden")
                from pos.server_kasse_prepare import ServerKasseTab
                self.kasse_tab=ServerKasseTab(self)
                kasse_idx=self.tabs.addTab(self.kasse_tab,"Kasse")
                self.tabs.setTabVisible(kasse_idx,False)
                from pos.verwaltung import KassenverwaltungTab
                self.kassenverwaltung_tab=KassenverwaltungTab(self,server_mode=True)
                kv_idx=self.tabs.addTab(self.kassenverwaltung_tab,"Kassenverwaltung")
                from ui.workspace_subpages import collect_subpages
                self.tabs.defineSubPages(kv_idx,collect_subpages(self.kassenverwaltung_tab.sub),start=0)
                self.tabs.setTabVisible(kv_idx,False)
                self.kassenverwaltung_tab.profile_panel.zustand_geaendert.connect(self._ribbon_buttons_aktualisieren)
                self.kassenverwaltung_tab._server_shortcuts.zustand_geaendert.connect(self._ribbon_buttons_aktualisieren)
                idx=self.tabs.addTab(self.wws_tab,"Warenwirtschaft")
                from ui.workspace_subpages import collect_subpages,settings_subpages
                self.tabs.defineSubPages(idx,collect_subpages(self.wws_tab.sub),start=0)
                mail_history_idx=self.tabs.addTab(self.mail_history_panel,"Kommunikation")
                self.tabs.setTabVisible(mail_history_idx,False)
                from personal import PersonalTab
                self.personal_tab=PersonalTab(self,server_master=True)
                personal_idx=self.tabs.addTab(self.personal_tab,"Personal")
                self.tabs.defineSubPages(personal_idx,collect_subpages(self.personal_tab.sub),start=0)
                self.tabs.setTabVisible(personal_idx,False)
                design_idx=self.tabs.addTab(self.dokumente_tab,"Dokumente & Vorlagen")
                self.tabs.setTabVisible(design_idx,False)
                settings_idx=self.tabs.addTab(self._shared_settings_host,"Einstellungen")
                from ui.sizing import wrap_in_scroll
                self.tabs.defineSubPages(settings_idx,settings_subpages([
                    (self.allgemein,"Allgemein"),
                    (self.firma_tab,"Firma & Logo"),
                    (wrap_in_scroll(self.payment_terms_panel),"Zahlungsbedingungen"),
                    (self.daten_panel,"Daten"),
                    (wrap_in_scroll(self.benutzer_panel),"Benutzer & Rechte"),
                    (self.darstellung,"Darstellung"),
                    (wrap_in_scroll(self.ribbon_editor),"Ribbon"),
                    (self.tastatur,"Tastatur")]),start=0)
                admin_idx=self.tabs.addTab(self.administration_panel,"Administration")
                self.tabs.setTabVisible(admin_idx,False)
                self._server_ribbon_base_order=[self.tabs.tabText(i) for i in range(self.tabs.count())]
                configs={"Kunden":[A("Neuer Kunde","plus","kunden.neu",enabled_key="kunden.neu_aktiv"),
                    A("Archivieren / Wiederherstellen","archive","kunden.archivieren",enabled_key="kunden.archive_aktiv"),
                    A("Kontaktieren","mail","kunden.kontaktieren",enabled_key="kunden.kontaktierbar"),
                    A("Erneut übertragen","undo","kunden.retry",sichtbar_key="kunden.retry_aktiv")]}
                for name in ("Aufträge","Warenwirtschaft","Artikel","Lieferanten","Bestand","Lagerorte"):
                    configs[name]=[A("Aktualisieren","refresh","shared.refresh",enabled_key="shared.refresh_aktiv")]
                configs["WWS-Reports"]=[A("Anzeigen","play","wws.report_anzeigen",enabled_key="reports.custom_read"),A("Neuer Report","plus","wws.report_neu",enabled_key="reports.custom_create"),A("Report bearbeiten","edit","wws.report_bearbeiten",enabled_key="reports.custom_edit"),A("Report entfernen","trash","wws.report_loeschen",enabled_key="reports.custom_edit"),A("Erneut senden","undo","wws.report_retry",sichtbar_key="reports.custom_retry",enabled_key="reports.custom_retry"),A("Aktualisieren","clock","wws.reports_refresh",size="small",enabled_key="reports.can_refresh"),
                    A("Lagerjournal","history","wws.journal_oeffnen",sichtbar_key="journal.available"),
                    A("Lagerorte","pin","wws.ort_oeffnen",size="small",enabled_key="journal.can_sites")]
                configs["Lagerjournal"]=[A("Aktualisieren","clock","wws.journal_refresh",enabled_key="journal.can_refresh"),
                    A("Filter zurücksetzen","filter","wws.journal_filter",size="small",enabled_key="journal.can_refresh"),
                    A("Lagerorte","pin","wws.ort_oeffnen",enabled_key="journal.can_sites")]
                configs["Mitarbeiter"]=[A("Neu","plus","personal.neu",enabled_key="personal.server_create"),A("Bearbeiten","edit","personal.ma_bearbeiten",enabled_key="personal.server_selected"),A("Speichern","save","personal.speichern",enabled_key="personal.server_save"),A("Deaktivieren","x_circle","personal.toggle_aktiv",enabled_key="personal.server_toggle"),A("Aktualisieren","refresh","personal.refresh",enabled_key="personal.server_refresh")]
                configs["Lagerorte"].extend([A("Lagerjournal","history","wws.journal_oeffnen",sichtbar_key="journal.available"),
                    A("Details speichern","save","wws.ort_details",size="small",enabled_key="site.can_save"),
                    A("Erneut übertragen","undo","kunden.retry",sichtbar_key="kunden.retry_aktiv")])
                configs["Bestand"].append(A("Lagerjournal","history","wws.journal_oeffnen",sichtbar_key="journal.available"))
                configs["Bestand"].insert(0,A("Umlagerung","swap","wws.transfer",enabled_key="inventory.transfer_ready",sichtbar_key="inventory.transfer_visible"))
                configs["Bestand"].insert(1,A("Inventur","inventur","wws.inventur",enabled_key="inventory.count_ready",sichtbar_key="inventory.count_visible"))
                for name in ("Warenwirtschaft","Bestand","Lagerorte"):
                    configs[name].extend([A("Bestellung","cart","wws.bestellung",enabled_key="purchase.write"),A("Bestellübersicht","list","wws.bestell_uebersicht",enabled_key="purchase.read")])
                configs["Aufträge"]=[A("Neuer Auftrag","cart","auftraege.neue_bestellung",enabled_key="order.neu_aktiv"),
                    A("Neues Dokument","plus","auftraege.neues_dokument",enabled_key="order.followup_aktiv",sichtbar_key="order.followup_visible"),
                    A("Bearbeiten","edit","auftraege.bearbeiten",enabled_key="order.edit_aktiv"),
                    A("Workflow","play","auftraege.workflow",enabled_key="auftraege.workflow_aktiv",sichtbar_key="order.workflow_visible"),
                    A("Vorschau","eye","auftraege.vorschau",enabled_key="order.preview_aktiv"),
                    A("Drucken","print","auftraege.drucken",enabled_key="order.archive_output_aktiv",sichtbar_key="order.archive_output_visible"),
                    A("PDF exportieren","file_text","auftraege.pdf_export",enabled_key="order.archive_output_aktiv",sichtbar_key="order.archive_output_visible"),
                    A("E-Mail","send","auftraege.email",enabled_key="order.archive_mail_aktiv",sichtbar_key="order.archive_mail_visible"),
                    A("Ausgabe prüfen","check","auftraege.ausgabe_pruefen",enabled_key="order.preflight_aktiv",sichtbar_key="order.preflight_visible"),
                    A("Anlagen","paperclip","auftraege.anlagen",enabled_key="order.attachments_aktiv"),
                    A("Intern bestätigen","check","auftraege.intern_bestaetigen",enabled_key="order.confirm_aktiv",sichtbar_key="order.confirm_visible")]+configs["Aufträge"]+[
                    A("Erneut übertragen","undo","kunden.retry",sichtbar_key="kunden.retry_aktiv")]
                from ui.server_invoice_settlement_rehearsal import can_open as can_test_settlement,selected as test_settlement_selected,run as run_test_settlement
                for key,label,icon,size in (("bezahlt","Testausgleich","check","large"),("teilzahlung","Testteilzahlung","euro","small"),("offen","Testrücknahme","clock","large")):
                    spec=A(label,icon,"auftraege."+key,size=size,enabled_key="order.settlement_aktiv",sichtbar_key="order.settlement_visible")
                    if "invoice_settlement_rehearsal" in self.client.features:spec["server_test_label"]=label
                    configs["Aufträge"].append(spec)
                for name in ("Einstellungen","Firma & Logo","Benutzer & Rechte"):
                    configs[name]=[A("Aktualisieren","refresh","shared.refresh",enabled_key="shared.refresh_aktiv")]
                # The original AerionMailTab owns the standard inline Mail ribbon.
                configs["Dashboard"]=[]
                configs["Kommunikation"]=[]
                configs["Ribbon"]=[]
                configs["Darstellung"]=[]
                configs["Tastatur"]=[]
                configs["Allgemein"]=[]
                configs["Daten"]=[A(label,icon,"daten."+key,enabled_key="daten.can_"+key)
                    for key,label,icon in (("feld_neu","Neue Eigenschaft","plus"),("feld_duplizieren","Duplizieren","edit"),
                    ("feld_entfernen","Entfernen","trash"),("feld_hoch","Nach oben","up"),("feld_runter","Nach unten","down"),
                    ("feld_uebernehmen","Übernehmen","check"),("speichern","Speichern","save"),("zuruecksetzen","Zurücksetzen","undo"))]
                configs["Administration"]=[A("Aktualisieren","refresh","administration.refresh",enabled_key="administration.refresh_aktiv"),A("Speichern","save","administration.save",enabled_key="administration.save_aktiv")]
                configs["Dokumente & Vorlagen"]=[
                    A("Bearbeiten","edit","dokumente.bearbeiten",enabled_key="dokumente.auswahl"),
                    A("Designvorlagen","sliders","dokumente.design",enabled_key="dokumente.server_aktiv"),
                    A("Ausgabetypen bearbeiten","file_text","dokumente.ausgabetypen",enabled_key="dokumente.server_aktiv"),
                    A("Aktualisieren","refresh","dokumente.aktualisieren",enabled_key="dokumente.server_aktiv")]
                configs["Firma & Logo"]=[A("Speichern","save","company.save",enabled_key="company.save_aktiv"),
                    A("Mailkonten","mail","company.sender_accounts",enabled_key="company.sender_accounts_aktiv",sichtbar_key="company.sender_accounts_visible")]+configs["Firma & Logo"]+[
                    A("Erneut übertragen","undo","kunden.retry",sichtbar_key="kunden.retry_aktiv")]
                configs["Artikel"]=[A("Neu","plus","products.neu",enabled_key="products.neu_aktiv"),
                    A("Speichern","save","products.save",enabled_key="products.save_aktiv")]+configs["Artikel"]+[
                    A("Erneut übertragen","undo","kunden.retry",sichtbar_key="kunden.retry_aktiv")]
                # Supplier save belongs in the original detail footer, not a
                # second ribbon command. The standard Bearbeiten opens it.
                configs["Lieferanten"]=[A("Neu","plus","suppliers.neu",enabled_key="suppliers.neu_aktiv"),
                    A("Bearbeiten","edit","lieferant.bearbeiten",enabled_key="lieferant.gewaehlt"),
                    A("Kontaktieren","mail","lieferant.kontaktieren",enabled_key="lieferant.kontaktierbar"),
                    A("Freigabe aufheben","trash","supplier.reference.revoke",enabled_key="supplier.reference.revokable",sichtbar_key="supplier.reference.visible")]+configs["Lieferanten"]+[
                    A("Erneut übertragen","undo","kunden.retry",sichtbar_key="kunden.retry_aktiv")]
                from wws.server_transfer_binding import can_open as transfer_can_open
                from services.server_inventory_transfer import allowed as transfer_allowed
                from wws.server_count_preview_binding import can_open as count_can_open
                from services.server_inventory_count_preview import allowed as count_allowed
                actions={"wws.transfer":self.wws_tab._umlagerung_dialog,
                    "inventory.transfer_ready":lambda:transfer_can_open(self.wws_tab),
                    "inventory.transfer_visible":lambda:self._shared_write_preview and transfer_allowed(self.client,self.session),
                    "wws.inventur":self.wws_tab._inventur_dialog,
                    "inventory.count_ready":lambda:count_can_open(self.wws_tab),
                    "inventory.count_visible":lambda:count_allowed(self.client,self.session),
                    "wws.report_anzeigen":self.wws_tab._rep_ausfuehren,"reports.custom_read":self.wws_tab._server_custom_reports.can_read,
                    "wws.report_neu":self.wws_tab._rep_neu,"reports.custom_create":self.wws_tab._server_custom_reports.can_create,
                    "wws.report_bearbeiten":self.wws_tab._rep_bearbeiten,"wws.report_loeschen":self.wws_tab._rep_loeschen,"reports.custom_edit":self.wws_tab._server_custom_reports.can_edit,
                    "wws.report_retry":self.wws_tab._server_custom_reports.retry,"reports.custom_retry":self.wws_tab._server_custom_reports.can_retry,
                    "wws.reports_refresh":self.request_inventory_reports_refresh,
                    "reports.can_refresh":lambda:self._resource=="inventory-reports" and "inventory-reports" in self._shared_tickets and not self._busy,
                    "wws.journal_refresh":self.request_inventory_journal_refresh,
                    "wws.journal_filter":self.wws_tab._journal_filter_reset,
                    "wws.journal_oeffnen":self.wws_tab._journal_tab_oeffnen,
                    "wws.ort_oeffnen":self.wws_tab._ort_tab_oeffnen,
                    "wws.ort_details":self.wws_tab._loc_save_details,
                    "personal.neu":self.personal_tab._ma_neu,
                    "personal.ma_bearbeiten":self.personal_tab._ma_bearbeiten,
                    "personal.speichern":self.personal_tab._ma_inline_speichern,
                    "personal.toggle_aktiv":self.personal_tab._toggle_aktiv,
                    "personal.refresh":self.personal_tab.refresh,
                    "personal.server_create":self.personal_tab._personal_binding.can_create,
                    "personal.server_selected":lambda:self.personal_tab._personal_binding.active() and self.personal_tab._personal_binding.selected is not None,
                    "personal.server_save":self.personal_tab._personal_binding.can_save,
                    "personal.server_toggle":lambda:self.personal_tab._personal_binding.can_create() and self.personal_tab._personal_binding.selected is not None,
                    "personal.server_refresh":lambda:self.personal_tab._personal_binding.active() and not self.personal_tab._personal_binding.pending and not self.personal_tab._personal_binding.loading,
                    "wws.bestellung":self.wws_tab._bestellung_dialog,
                    "wws.bestell_uebersicht":self.wws_tab._bestell_uebersicht_dialog,
                    "purchase.write":lambda:self._purchase_allowed(True),
                    "purchase.read":lambda:self._purchase_allowed(False),
                    "site.can_save":self._shared_site_can_save,
                    "journal.available":lambda:"inventory-journal" in self._shared_tickets,
                    "journal.can_refresh":lambda:self._resource=="inventory-journal" and "inventory-journal" in self._shared_tickets and not self._busy,
                    "journal.can_sites":lambda:"inventory" in self._shared_tickets and not self._busy,
                    "kunden.neu":lambda:self._shared_page.neu() if self._shared_can_create() else None,
                    "kunden.neu_aktiv":self._shared_can_create,
                    "kunden.kontaktieren":self._shared_page.kontaktieren,
                    "kunden.kontaktierbar":self._shared_page.kontaktierbar,
                    "lieferant.kontaktieren":self.wws_tab.panel_lieferanten.kontaktieren,
                    "lieferant.kontaktierbar":self.wws_tab.panel_lieferanten.kontaktierbar,
                    "kunden.archivieren":self._shared_page.archivieren_umschalten,
                    "kunden.archive_aktiv":self._shared_can_archive_customer,
                    "products.neu":lambda:self.artikelverwaltung_tab.neuer_artikel() if self._shared_can_create_resource("products") else None,
                    "products.neu_aktiv":lambda:self._shared_can_create_resource("products"),
                    "products.save":lambda:self.artikelverwaltung_tab.save_artikel() if self._shared_can_save_resource("products") else None,
                    "products.save_aktiv":lambda:self._shared_can_save_resource("products"),
                    "suppliers.neu":lambda:self.wws_tab.panel_lieferanten._neu() if self._shared_can_create_resource("suppliers") else None,
                    "suppliers.neu_aktiv":lambda:self._shared_can_create_resource("suppliers"),
                    "lieferant.bearbeiten":lambda:self.wws_tab.panel_lieferanten._bearbeiten() if self._shared_can_write_resource("suppliers") else None,
                    "lieferant.gewaehlt":lambda:self._shared_can_write_resource("suppliers") and bool(self.wws_tab.panel_lieferanten.tree.selectedItems()),
                    "supplier.reference.revoke":self.wws_tab.panel_lieferanten._loeschen,
                    "supplier.reference.visible":self.wws_tab.panel_lieferanten.can_revoke_reference,
                    "supplier.reference.revokable":lambda:self._shared_can_write_resource("suppliers") and self.wws_tab.panel_lieferanten.can_revoke_reference(),
                    "dokumente.design":self.dokumente_tab._design_oeffnen,
                    "dokumente.ausgabetypen":self.dokumente_tab._ausgabetypen_oeffnen,
                    "dokumente.bearbeiten":self.dokumente_tab._bearbeiten_aktuell,
                    "dokumente.auswahl":self.dokumente_tab.can_edit,
                    "dokumente.aktualisieren":self.dokumente_tab.refresh,
                    "dokumente.server_aktiv":lambda:self.dokumente_tab._active() and not self._busy,
                    "administration.refresh":self.administration_panel.refresh,"administration.refresh_aktiv":self.administration_panel.can_refresh,
                    "administration.save":self.administration_panel.save,"administration.save_aktiv":self.administration_panel.can_save,
                    "company.save":lambda:self.firma_tab.save_current_as_profile() if self._shared_can_save_resource("company-profile") else None,
                    "company.save_aktiv":lambda:self._shared_can_save_resource("company-profile"),
                    "company.sender_accounts":self._shared_open_sender_accounts,
                    "company.sender_accounts_aktiv":self._shared_can_sender_accounts,
                    "company.sender_accounts_visible":self._shared_sender_accounts_available,
                    "auftraege.neue_bestellung":self._shared_create_order,"order.neu_aktiv":lambda:self._shared_can_order() or self._shared_can_contract() or self._shared_can_travel(),
                    "auftraege.workflow":self._shared_execute_travel_workflow,"auftraege.workflow_aktiv":self._shared_can_travel_workflow,"order.workflow_visible":self._shared_travel_workflow_available,
                    "auftraege.bearbeiten":self._shared_edit_selected_order,"order.edit_aktiv":lambda:self._shared_can_edit_order() or self._shared_can_edit_followup() or self._shared_can_edit_standalone_invoice() or self._shared_can_edit_contract() or self._shared_can_edit_travel() or self._shared_can_edit_creditor() or self._shared_can_edit_travel_contract_invoice(),
                    "auftraege.neues_dokument":self._shared_create_document,"order.followup_aktiv":self._shared_can_new_document,
                    "order.followup_visible":lambda:self.client.followup_allowed(self.session) or self.client.standalone_invoice_allowed(self.session) or self._shared_creditor_available(),
                    "auftraege.vorschau":self._shared_preview_order,"order.preview_aktiv":self._shared_can_preview_order,
                    "auftraege.drucken":lambda:self._shared_archive_output(print_pdf=True),
                    "auftraege.pdf_export":self._shared_archive_output,
                    "auftraege.email":self._shared_archive_mail,
                    "order.archive_mail_aktiv":self._shared_can_archive_mail,
                    "order.archive_mail_visible":self._shared_archive_mail_available,
                    "order.archive_output_aktiv":self._shared_can_archive_output,
                    "order.archive_output_visible":self._shared_archive_output_available,
                    "auftraege.ausgabe_pruefen":self._shared_preflight,"order.preflight_aktiv":self._shared_can_preflight,
                    "order.preflight_visible":lambda:self.client.followup_preflight_allowed(self.session) or self.client.invoice_preflight_allowed(self.session),
                    "auftraege.anlagen":self._shared_open_attachments,"order.attachments_aktiv":self._shared_can_attachments,
                    "auftraege.bezahlt":lambda:run_test_settlement(self,"full"),
                    "auftraege.teilzahlung":lambda:run_test_settlement(self,"partial"),
                    "auftraege.offen":lambda:run_test_settlement(self,"reverse"),
                    "order.settlement_aktiv":lambda:can_test_settlement(self),
                    "order.settlement_visible":lambda:test_settlement_selected(self) is not None,
                    "auftraege.intern_bestaetigen":self._shared_confirm_order,"order.confirm_aktiv":self._shared_can_confirm_order,
                    "order.confirm_visible":lambda:self._shared_write_preview and self.client.internal_order_confirm_allowed(self.session),
                    "shared.refresh":self._shared_refresh,"shared.refresh_aktiv":lambda:not self._busy and self._resource in self._shared_tickets and self._pending_write is None,
                    "kunden.retry":self._retry_write,"kunden.retry_aktiv":lambda:self._pending_write is not None and not self._busy}
                from ui.server_ribbon_binding import bind_standard_ribbon
                for spec in configs["Daten"]:
                    key=spec["key"].removeprefix("daten.")
                    actions[spec["key"]]=lambda key=key:self.daten_panel.ribbon_aktion(key)
                    actions[spec["enabled_key"]]=lambda key=key:self.daten_panel.server_action_allowed(key)
                from pos.server_cash_float_ui import ribbon_bindings
                kv_page,kv_specs,kv_actions=ribbon_bindings(self.kassenverwaltung_tab.profile_panel)
                configs[kv_page]=kv_specs;actions.update(kv_actions)
                from pos.server_cash_shortcut_ui import ribbon_bindings as shortcut_bindings
                shortcut_page,shortcut_specs,shortcut_actions=shortcut_bindings(self.kassenverwaltung_tab._server_shortcuts)
                configs[shortcut_page]=shortcut_specs;actions.update(shortcut_actions)
                configs,actions=bind_standard_ribbon(configs,actions)
                for spec in configs[kv_page]:
                    if spec["key"]=="kv.profil_refresh":spec.pop("hidden",None)
                for spec in configs[shortcut_page]:
                    if spec["key"]=="kv.shortcuts_refresh":spec.pop("hidden",None)
                configs["Dokumente"]=[dict(spec) for spec in configs["Aufträge"]]
                # The inline Mail ribbon uses the same visual preferences;
                # that widget remains the sole authority for its handlers.
                from ui.ribbon import _default_config
                configs["Kommunikation: Mailclient"]=_default_config().get("Kommunikation: Mailclient",[])
                self._server_ribbon_actions=actions
                self._ribbon_preferences.set_defaults(configs)
                self._apply_ribbon_config()
                self.tabs.band_visible_changed.connect(self._sync_shared_native_commands)
                self._sync_shared_native_commands()
                self.tabs.global_search.connect(self._shared_search)
                self.tabs.before_tab_change=self._shared_before_tab
                self.tabs.before_subpage_target=self._shared_before_subpage
                self.tabs.currentChanged.connect(self._shared_main_changed)
                self.tabs.subpage_changed.connect(self._shared_sub_changed)
            else:
                self._shared_page.set_server_customer_source(self._customer_source)
                self.artikelverwaltung_tab.set_server_product_source(self._shared_sources["products"])
                self.wws_tab.panel_lieferanten.set_server_supplier_source(self._shared_sources["suppliers"])
                self.uebersicht_tab.set_server_draft_source(self._shared_sources["order-drafts"])
                self.beleg_dokumente_tab.set_server_draft_source(self._shared_sources["order-drafts"])
                self.wws_tab.set_server_inventory_source(self._shared_sources["inventory"])
                self.wws_tab.set_server_journal_source(self._shared_sources["inventory-journal"])
                self.wws_tab.set_server_reports_source(self._shared_sources["inventory-reports"])
                self.firma_tab.set_server_company_source(self._shared_sources["company-profile"])
                self.benutzer_panel.set_server_user_source(self._shared_sources["company-users"])
                self.dashboard_tab.set_server_dashboard_source(self._shared_sources["dashboard-summary"])
            self._ribbon_preferences.bind_scope(self.session,self.client.base_url)
            self.ribbon_editor.reload_preferences()
            self.ribbon_editor.setEnabled(self._ribbon_preferences.active)
            self._appearance_preferences.bind_scope(self.session,self.client.base_url)
            self.darstellung.reload_preferences()
            self.darstellung.setEnabled(self._appearance_preferences.active)
            self._shortcut_preferences.bind_scope(self.session,self.client.base_url)
            self.tastatur.setEnabled(self._shortcut_preferences.active)
            self._general_preferences.bind_scope(self.session,self.client.base_url)
            self.allgemein.setEnabled(self._general_preferences.active)
            self._apply_ribbon_config()
            from services.server_document_design import allowed as design_allowed
            self.design_panel.bind(self.client,self.session)
            self.administration_panel.bind(self.client,self.session)
            self.payment_terms_panel.bind(self.client,self.session)
            self.personal_tab._personal_binding.bind(self.client,self.session)
            self.tabs.setTabVisible(self.tabs.indexOf(self.personal_tab),self.personal_tab._personal_binding.active())
            self.tabs.set_subpage_availability("Personal",["Mitarbeiter"] if self.personal_tab._personal_binding.active() else [])
            self.kasse_tab.bind(self.client,self.session)
            self.tabs.setTabVisible(self.tabs.indexOf(self.kasse_tab),self.kasse_tab.active())
            kv=self.kassenverwaltung_tab
            kv.profile_panel.bind(self.client,self.session);kv._server_shortcuts.bind(self.client,self.session)
            kv.shortcuts_panel=kv._server_shortcuts if kv._server_shortcuts.active() else None
            pages=[name for name,panel in (("Wechselgeld-Profile",kv.profile_panel),("Shortcuts",kv._server_shortcuts)) if panel.active()]
            self.tabs.setTabVisible(self.tabs.indexOf(kv),bool(pages));self.tabs.set_subpage_availability("Kassenverwaltung",pages)
            self._property_designer.bind(self.client,self.session)
            self.mail_history_panel.bind(self.client,self.session)
            self.tabs.setTabVisible(self.tabs.indexOf(self.mail_history_panel),self.mail_history_panel.active())
            self.tabs.setTabVisible(self.tabs.indexOf(self.administration_panel),self.administration_panel.active())
            designs_enabled=design_allowed(self.client,self.session)
            self.tabs.setTabVisible(self.tabs.indexOf(self.dokumente_tab),designs_enabled)
            self.tabs.set_user(self.session.user.get("display_name") or self.session.user.get("username") or "", "Server")
            pick=self.tabs.company_pick;pick.blockSignals(True);pick.clear()
            pick.addItem("Unternehmen auswählen",None)
            for member in self.session.memberships:
                scope=(member["tenant_id"],member["company_id"])
                pick.addItem(member.get("company_name") or "Unternehmen",scope)
                if scope==(self.session.tenant_id,self.session.company_id):pick.setCurrentIndex(pick.count()-1)
            pick.blockSignals(False)
            self._shared_page._firmen_filter_fuellen()
            self._shared_page.refresh()
            # Hide only unavailable resource views; a signed scope is required
            # before any request. Preserve the same reusable native widget tree.
            self.tabs.setTabVisible(self.tabs.indexOf(self.dashboard_tab),"dashboard-summary" in self._shared_tickets)
            self.tabs.setTabVisible(self.tabs.indexOf(self.uebersicht_tab),"order-drafts" in self._shared_tickets)
            self.tabs.setTabVisible(self.tabs.indexOf(self.wws_tab),bool(set(self._shared_tickets)&{"products","suppliers","inventory"}))
            self.tabs.set_subpage_availability("Warenwirtschaft",[title for title,kind in (("Artikel","products"),("Lieferanten","suppliers"),("Bestand","inventory"),("Lagerorte","inventory"),("WWS-Reports","inventory-reports"),("Lagerjournal","inventory-journal")) if kind in self._shared_tickets])
            settings_allowed=bool(set(self._shared_tickets)&{"company-profile","company-users"}) or self._ribbon_preferences.active or self._appearance_preferences.active or self.payment_terms_panel.active() or self._general_preferences.active or self._property_designer.active()
            self.tabs.setTabVisible(self.tabs.indexOf(self._shared_settings_host),settings_allowed)
            settings_pages=[title for title,kind in (("Firma & Logo","company-profile"),("Benutzer & Rechte","company-users")) if kind in self._shared_tickets]
            if self.payment_terms_panel.active():settings_pages.append("Zahlungsbedingungen")
            if self._property_designer.active():settings_pages.append("Daten")
            if self._ribbon_preferences.active:settings_pages.append("Ribbon")
            if self._appearance_preferences.active:settings_pages.append("Darstellung")
            if self._shortcut_preferences.active:settings_pages.append("Tastatur")
            if self._general_preferences.active:settings_pages.append("Allgemein")
            self.tabs.set_subpage_availability("Einstellungen",settings_pages)
            self.tabs.act_einstellungen.setEnabled(settings_allowed)
            self.tabs.setTabVisible(self.tabs.indexOf(self._shared_page),"customers" in self._shared_tickets or not self._shared_tickets)
            self.server_general_apply_visibility();self.allgemein.refresh_preferences()
            # Same start page as BelegApp; only if the selected company
            # actually authorizes the central dashboard data.
            if "dashboard-summary" in self._shared_tickets:
                self._resource="dashboard-summary"
                self.tabs.setCurrentWidget(self.dashboard_tab)
            elif self._resource=="order-drafts" and self.server_general_module_visible("Aufträge"):
                self.tabs.setCurrentWidget(self.server_order_documents_page())
            elif self._resource in ("products","suppliers") and self.server_general_module_visible("Warenwirtschaft"):
                self.tabs.unterseite_oeffnen("Warenwirtschaft","Artikel" if self._resource=="products" else "Lieferanten")
            elif "customers" in self._shared_tickets or not self._shared_tickets:
                self._resource="customers" if "customers" in self._shared_tickets else None
                self.tabs.setCurrentWidget(self._shared_page)
            else:
                self._resource=None
                self.tabs.setCurrentWidget(self._shared_settings_host)
                if self._general_preferences.active:self.tabs.unterseite_oeffnen("Einstellungen","Allgemein")
            if self._general_preferences.active and self._general_preferences.mode!=self._ansicht_modus:
                if not self.server_switch_shell(self._general_preferences.mode):
                    self.status.setText("Gespeicherte Ansicht konnte nicht übernommen werden.")
            self.tabs.show()
            self.tastatur_manager.apply();self.tastatur.refresh()
            self._apply_scoped_glass()
        finally:self._shared_binding=False

    def _register_search_dialog(self,dialog,tree):
        self._global_search_modal=(dialog,tree)

    def _shared_search(self,text):
        query=str(text or "").strip()
        if not query:return
        if not self.session or not self.session.company_id or not self._shared_navigation_allowed():return
        if len(query)>200:
            self.status.setText("Bitte einen Suchbegriff mit höchstens 200 Zeichen eingeben.");return
        session=self.session;generation=self._generation
        from application.server_global_search import search
        def valid():
            return (session is self.session and generation==self._generation and not session.expired and not self._closing)
        def received(snapshot):
            if not valid():return
            from ui.globale_suche import GlobaleSucheMixin
            self._modal_depth+=1;self._update_controls()
            try:
                choice=GlobaleSucheMixin._globale_suche(self,query,server_snapshot=snapshot,
                                                       register=self._register_search_dialog)
            finally:
                self._global_search_modal=None;self._modal_depth-=1;self._update_controls()
            if choice and valid():
                mode,payload=choice
                if any(hit[4]==payload for hit in snapshot.hits):
                    self._shared_search_result(mode,payload,session,generation)
            elif valid():
                self.status.setText("Globale Suche geschlossen.")
                self._drain_live_refresh()
        self.status.setText("Globale Suche läuft …")
        self._submit(lambda:search(self.client,session,query),received)

    def _shared_search_result(self,mode,payload,session,generation):
        def valid():
            return (session is self.session and generation==self._generation and not session.expired and not self._closing)
        kind=payload.get("kind")
        if not valid() or kind not in ("customers","products","order-drafts") or not session.allowed(kind,"read"):return
        if mode=="preview" and kind in ("customers","products"):
            from application.server_global_search import master_preview
            def received(record):
                if not valid():return
                from ui.globale_suche import GlobaleSucheMixin
                fn=GlobaleSucheMixin._kunde_vorschau if kind=="customers" else GlobaleSucheMixin._artikel_vorschau
                self._modal_depth+=1;self._update_controls()
                try:fn(self,record,server_projection=True,register=self._register_search_dialog)
                finally:self._global_search_modal=None;self._modal_depth-=1;self._update_controls()
                if valid():self._drain_live_refresh()
            self._submit(lambda:master_preview(self.client,session,payload),received)
            return
        if mode=="preview" and kind=="order-drafts":
            selected=payload.get("order")
            if not selected or (selected["id"],selected["revision"])!=(payload["id"],payload["revision"]):return
            from services.server_contract_drafts import preview_allowed as contract_preview_allowed
            from services.server_travel_drafts import preview_allowed as travel_preview_allowed
            from services.server_creditor_invoice_drafts import preview_allowed as creditor_preview_allowed
            allowed={"draft":self.client.draft_preview_allowed,
                     "confirmed_internal":self.client.confirmed_preview_allowed,
                     "followup_draft":self.client.followup_preview_allowed,"invoice_draft":self.client.standalone_invoice_allowed,
                     "contract_draft":lambda session:contract_preview_allowed(self.client,session),"travel_draft":lambda session:travel_preview_allowed(self.client,session),"creditor_invoice_draft":lambda session:creditor_preview_allowed(self.client,session)}
            if not allowed.get(selected["status"],lambda _:False)(session):
                self.status.setText("Zentrale Belegvorschau nicht freigegeben.");return
            self._request_server_order_preview(selected,valid)
            return
        if mode!="navigate" or not self._shared_navigation_allowed():return
        def select():
            if not valid() or self._resource!=kind:return
            source=self._shared_sources.get(kind)
            if source is None:return
            ident,rev,nr=payload["id"],payload["revision"],payload["number"]
            page=self._active_order_view() if kind=="order-drafts" else self._shared_pages[kind]
            if kind=="customers":
                record=next((k for k in source.customers() if k["id"]==ident and k["kundennr"]==nr),None)
                if record is not None and source.revision(nr)==rev:
                    page.e_search.clear()
                    page.archiv_filter.setCurrentIndex(page.archiv_filter.findData("archiv" if record.get("archiviert") else "aktiv"))
                    page.refresh()
                    for i in range(page.tree.topLevelItemCount()):
                        item=page.tree.topLevelItem(i)
                        if item.text(0)==nr:
                            page.tree.setCurrentItem(item);page.load_selected();return
            elif kind=="products":
                if source.identity(nr)==(ident,rev) and page.select_server_product(nr):return
            else:
                if self._select_server_order_record(ident,rev):return
            self.status.setText("Der Treffer wurde geändert oder ist nicht mehr verfügbar. Bitte erneut suchen.")
        if kind=="order-drafts" and not self.server_general_module_visible("Aufträge"):return
        if self._resource==kind:
            if kind=="order-drafts":self.tabs.setCurrentWidget(self._server_order_target(payload.get("order")))
            self._load_rows(after=select);return
        self._search_navigation_after=(kind,select)
        try:
            if kind=="customers":self.tabs.setCurrentWidget(self._shared_page)
            elif kind=="products":self.tabs.unterseite_oeffnen("Warenwirtschaft","Artikel")
            else:self.tabs.setCurrentWidget(self._server_order_target(payload.get("order")))
        finally:self._search_navigation_after=None

    def _shared_navigation_allowed(self):
        if self._shared_binding:return True
        if self._busy or self._modal_depth or self._pending_write is not None or self._shared_saved_number is not None:return False
        if self._shared_dirty():
            self.status.setText("Ungespeicherte Änderung zuerst speichern oder verwerfen.");return False
        return True

    def server_order_view_split(self):
        prefs=getattr(self,"_general_preferences",None)
        return bool(prefs is not None and prefs.bound_to(self.session) and prefs.separate_orders
                    and "order-drafts" in self._shared_tickets)

    def server_order_documents_page(self):
        return self.beleg_dokumente_tab if self.server_order_view_split() else self.uebersicht_tab

    def _server_order_target(self,record=None):
        source=self._shared_sources.get("order-drafts")
        if (self.server_order_view_split() and source is not None and isinstance(record,dict) and record.get("kind")=="Rechnung"
                and ((source.allow_invoice and record.get("status")=="followup_draft")
                     or (source.allow_standalone_invoice and record.get("status")=="invoice_draft") or (source.allow_creditor and record.get("status")=="creditor_invoice_draft") or (source.allow_travel_contract_invoices and record.get("status")=="travel_contract_invoice_draft"))):
            return self.uebersicht_tab
        return self.server_order_documents_page()

    def _select_server_order_record(self,ident,revision=None):
        source=self._shared_sources.get("order-drafts")
        if not source or not source.loaded or self._resource!="order-drafts" or not self.server_general_module_visible("Aufträge"):return False
        record=source.row(ident) or source.confirmed_row(ident) or source.followup_row(ident) or source.invoice_row(ident) or source.contract_row(ident) or source.travel_row(ident) or source.creditor_row(ident) or source.travel_contract_row(ident) or source.travel_contract_invoice_row(ident)
        if not record or (revision is not None and record["revision"]!=revision):return False
        target=self._server_order_target(record)
        if self.tabs.currentWidget() is not target:
            # This is an internally confirmed/loaded result, not a bypass for
            # a user navigation during an outstanding write or modal dialog.
            previous=self._shared_binding;self._shared_binding=True
            try:self.tabs.setCurrentWidget(target)
            finally:self._shared_binding=previous
        if self.tabs.currentWidget() is not target:return False
        target.e_search.clear();target.select_server_draft(ident)
        selected=target.server_draft_selection() or target.server_confirmed_selection() or target.server_followup_selection() or target.server_invoice_selection() or target.server_contract_selection() or target.server_travel_selection() or target.server_creditor_selection() or target.server_travel_contract_selection() or target.server_travel_contract_invoice_selection()
        return bool(selected and selected["id"]==ident and selected["revision"]==record["revision"])

    def _active_order_view(self):
        return self.beleg_dokumente_tab if self.tabs.currentWidget() is self.beleg_dokumente_tab else self.uebersicht_tab

    def server_apply_order_views(self):
        split=self.server_order_view_split();docs=self.beleg_dokumente_tab
        self.tabs.setTabLabel(self.tabs.indexOf(self.uebersicht_tab),"Finanzen" if split else "Aufträge")
        if not split and self.tabs.currentWidget() is docs:self.tabs.setCurrentWidget(self.uebersicht_tab)
        self.tabs.setTabVisible(self.tabs.indexOf(docs),split and self.server_general_module_visible("Aufträge"))
        self.uebersicht_tab.refresh();docs.refresh()

    def _shared_before_tab(self,old,new):
        if not self._shared_navigation_allowed():return False
        title=self.tabs.tabText(new)
        if not self._shared_binding and not self.server_general_module_visible(title):
            self.status.setText("Modul ist für diesen Arbeitsplatz ausgeblendet oder nicht freigegeben.");return False
        if title=="Einstellungen":return self._shared_binding or self._ribbon_preferences.active or self._appearance_preferences.active or self.payment_terms_panel.active() or self._general_preferences.active or self._property_designer.active() or bool(set(self._shared_tickets)&{"company-profile","company-users"})
        if title=="Administration":return self._shared_binding or self.administration_panel.active()
        if title=="Kasse":return self._shared_binding or self.kasse_tab.active()
        if title=="Kassenverwaltung":return self._shared_binding or self.kassenverwaltung_tab.profile_panel.active() or self.kassenverwaltung_tab._server_shortcuts.active()
        if title=="Personal":return self._shared_binding or self.personal_tab._personal_binding.active()
        if title=="Kommunikation":return self._shared_binding or self.mail_history_panel.active()
        if title=="Dokumente & Vorlagen":return self._shared_binding or self.dokumente_tab._active()
        kind={"Kunden":"customers","Aufträge":"order-drafts","Finanzen":"order-drafts","Dokumente":"order-drafts","Dashboard":"dashboard-summary"}.get(title)
        return self._shared_binding or (kind in self._shared_tickets if kind else bool(set(self._shared_tickets)&{"products","suppliers","inventory"}))

    def _shared_before_subpage(self,title):
        if title=="Wechselgeld-Profile":return self._shared_navigation_allowed() and self.kassenverwaltung_tab.profile_panel.active()
        if title=="Shortcuts":return self._shared_navigation_allowed() and self.kassenverwaltung_tab._server_shortcuts.active()
        if title=="Mitarbeiter":return self._shared_navigation_allowed() and self.personal_tab._personal_binding.active()
        if title=="Allgemein":return self._shared_navigation_allowed() and self._general_preferences.bound_to(self.session)
        if title=="Zahlungsbedingungen":return self._shared_navigation_allowed() and self.payment_terms_panel.active()
        if title=="Daten":return self._shared_navigation_allowed() and self._property_designer.active()
        if title=="Ribbon":return self._shared_navigation_allowed() and self._ribbon_preferences.active
        if title=="Darstellung":return self._shared_navigation_allowed() and self._appearance_preferences.active
        if title=="Tastatur":return self._shared_navigation_allowed() and self._shortcut_preferences.active
        return self._shared_navigation_allowed() and (self._shared_binding or {"Artikel":"products","Lieferanten":"suppliers","Bestand":"inventory","Lagerorte":"inventory","WWS-Reports":"inventory-reports","Lagerjournal":"inventory-journal","Firma & Logo":"company-profile","Benutzer & Rechte":"company-users"}.get(title) in self._shared_tickets)

    def _shared_main_changed(self,index):
        self._sync_shared_native_commands()
        title=self.tabs.tabText(index)
        if title=="Personal":
            if not self._shared_binding and self.personal_tab._personal_binding.active():
                self._resource=None;self._rows=[];self.personal_tab._personal_binding.reload()
            return
        if title=="Kasse":
            if not self._shared_binding and self.kasse_tab.active():
                self._resource=None;self._rows=[];self.kasse_tab.activate()
            return
        if title=="Kassenverwaltung":
            if not self._shared_binding and (self.kassenverwaltung_tab.profile_panel.active() or self.kassenverwaltung_tab._server_shortcuts.active()):
                self._resource=None;self._rows=[];self.kassenverwaltung_tab.refresh()
            return
        if title=="Kommunikation":
            if not self._shared_binding and self.mail_history_panel.active():
                self._resource=None;self._rows=[];self.mail_history_panel.activate()
            return
        if title=="Dokumente & Vorlagen":
            if not self._shared_binding and self.dokumente_tab._active():
                self._resource=None;self._rows=[];self.dokumente_tab.refresh()
            return
        if title=="Administration":
            if not self._shared_binding and self.administration_panel.active():
                self._resource=None;self._rows=[];self.administration_panel.refresh()
            return
        kind={"Kunden":"customers","Aufträge":"order-drafts","Finanzen":"order-drafts","Dokumente":"order-drafts","Dashboard":"dashboard-summary"}.get(title)
        if kind=="order-drafts" and not self._shared_binding:
            self._active_order_view().refresh()
        if kind:self._shared_switch(kind)

    def _shared_sub_changed(self,module,title):
        self._sync_shared_native_commands()
        if module=="Kassenverwaltung" and title=="Shortcuts":
            if not self._shared_binding and self.kassenverwaltung_tab._server_shortcuts.active():
                self._resource=None;self._rows=[];self.kassenverwaltung_tab._server_shortcuts.refresh()
            return
        if module=="Kassenverwaltung" and title=="Wechselgeld-Profile":
            if not self._shared_binding and self.kassenverwaltung_tab.profile_panel.active():
                self._resource=None;self._rows=[];self.kassenverwaltung_tab.refresh()
            return
        if module=="Einstellungen" and title=="Allgemein":
            if not self._shared_binding and self._general_preferences.bound_to(self.session):
                self._resource=None;self._rows=[];self.allgemein.refresh_preferences()
            return
        if module=="Einstellungen" and title=="Zahlungsbedingungen":
            if not self._shared_binding and self.payment_terms_panel.active():
                self._resource=None;self._rows=[];self.payment_terms_panel.refresh()
            return
        if module=="Einstellungen" and title=="Daten":
            if not self._shared_binding and self._property_designer.active():
                self._resource=None;self._rows=[];self._property_designer.refresh()
            return
        if module=="Einstellungen" and title=="Ribbon":
            if not self._shared_binding and self._ribbon_preferences.active:
                self._resource=None;self._rows=[];self.ribbon_editor.reload_preferences()
            return
        if module=="Einstellungen" and title=="Darstellung":
            if not self._shared_binding and self._appearance_preferences.active:
                self._resource=None;self._rows=[]
            return
        if module=="Einstellungen" and title=="Tastatur":
            if not self._shared_binding and self._shortcut_preferences.active:
                self._resource=None;self._rows=[];self.tastatur.refresh()
            return
        if module=="Warenwirtschaft":self._shared_switch({"Artikel":"products","Lieferanten":"suppliers","Bestand":"inventory","Lagerorte":"inventory","WWS-Reports":"inventory-reports","Lagerjournal":"inventory-journal"}.get(title))
        elif module=="Einstellungen":self._shared_switch({"Firma & Logo":"company-profile","Benutzer & Rechte":"company-users"}.get(title))

    def request_dashboard_refresh(self):
        if self.session and self._resource=="dashboard-summary" and not self._busy:
            self._load_rows()

    def dashboard_document_preview(self,selected):
        source=self._shared_sources.get("dashboard-summary")
        if (self._resource!="dashboard-summary" or not self.session or self.session.expired or self._busy or self._modal_depth
                or source is None or not source.authorized or not source.loaded or selected not in (source.recent_orders() or [])):
            return
        session=self.session;generation=self._generation
        self._shared_search_result("preview",{"kind":"order-drafts","id":selected["id"],"revision":selected["revision"],"order":selected},session,generation)

    def _dashboard_action_ready(self):
        source=self._shared_sources.get("dashboard-summary")
        return bool(self.session and not self.session.expired and self._resource=="dashboard-summary"
                    and self.tabs is not None and self.tabs.currentWidget() is getattr(self,"dashboard_tab",None)
                    and source is not None and source.authorized and source.loaded
                    and not self._busy and not self._modal_depth and self._pending_write is None
                    and self._shared_saved_number is None)

    def dashboard_invoice_create_available(self):
        source=self._shared_sources.get("order-drafts")
        return bool(self._dashboard_action_ready() and self._shared_write_preview
                    and source is not None and not source.read_only and source.allow_standalone_invoice
                    and {"customers","products","order-drafts"}<=set(self._shared_tickets)
                    and self.server_general_module_visible("Auftr\u00e4ge")
                    and self.client.standalone_invoice_allowed(self.session,write=True))

    def dashboard_create_invoice(self):
        if not self.dashboard_invoice_create_available() or not self._shared_navigation_allowed():return
        session=self.session;generation=self._generation;target=self.uebersicht_tab
        def open_invoice():
            if (session is self.session and generation==self._generation and not session.expired
                    and self.tabs.currentWidget() is target and self._shared_can_standalone_invoice()):
                # This is the ordinary standalone invoice editor, never a follow-up
                # of the order currently selected in the other tab.
                self._shared_standalone_invoice_dialog(None,edit=True)
        self._search_navigation_after=("order-drafts",open_invoice)
        try:self.tabs.setCurrentWidget(target)
        finally:self._search_navigation_after=None

    def dashboard_cash_available(self):
        cash=getattr(self,"kasse_tab",None)
        return bool(self._dashboard_action_ready() and cash is not None and cash.active()
                    and self.server_general_module_visible("Kasse"))

    def dashboard_go_cash(self):
        if self.dashboard_cash_available() and self._shared_navigation_allowed():
            self.tabs.setCurrentWidget(self.kasse_tab)

    def dashboard_customer_create_available(self):
        source=self._shared_sources.get("customers")
        return bool(self.session and not self.session.expired and self._resource=="dashboard-summary"
                    and "customers" in self._shared_tickets and source is not None
                    and not source.read_only and self.session.allowed("customers","write")
                    and "customer_auto_number" in self.client.features and not self._busy
                    and not self._modal_depth and self._pending_write is None)

    def dashboard_create_customer(self):
        if not self.dashboard_customer_create_available() or not self._shared_navigation_allowed():return
        session=self.session;generation=self._generation
        def open_customer():
            if (session is self.session and generation==self._generation and self._shared_can_create()
                    and self.tabs.currentWidget() is self._shared_page):
                self._shared_page.neu()
        # The ordinary tab-change path performs the authoritative read. Open
        # the editor only after its successful response, never on a failed or
        # replaced company/scope.
        self._dashboard_customer_after=open_customer
        try:self.tabs.setCurrentWidget(self._shared_page)
        finally:self._dashboard_customer_after=None

    def _shared_switch(self,kind):
        if self._shared_binding or not kind or kind==self._resource or kind not in self._shared_tickets:return
        if not self._shared_navigation_allowed():return
        self._resource=kind;self._rows=[]
        self.resource.blockSignals(True)
        index=self.resource.findData(kind)
        if index>=0:self.resource.setCurrentIndex(index)
        self.resource.blockSignals(False)
        intent=getattr(self,"_search_navigation_after",None)
        after=(intent[1] if intent is not None and intent[0]==kind else
               getattr(self,"_dashboard_customer_after",None) if kind=="customers" else None)
        self._load_rows(after=after)

    def _apply_ribbon_config(self):
        prefs=getattr(self,"_ribbon_preferences",None)
        if prefs is None or self.tabs is None:return
        options=prefs.load()
        config=prefs.config()
        self._server_ribbon_keys={page:{entry.get("key") for entry in entries if not entry.get("hidden")}
                                  for page,entries in config.items()}
        self.tabs._presentation_preferences=(options["ribbon_automatik"],options["ribbon_darstellung"])
        if hasattr(self.tabs,"band_groesse"):self.tabs.band_groesse(options["ribbon_hoehe"])
        self.tabs.configure(config,actions=self._server_ribbon_actions)
        self._apply_ribbon_tabs()
        mail=getattr(getattr(self,"kommunikation_tab",None),"mail",None)
        if mail is not None:mail._configure_ribbon()
        self._sync_shared_native_commands()

    def server_save_ribbon_presentation(self,mode):
        prefs=getattr(self,"_ribbon_preferences",None)
        if prefs is None or not prefs.active:return True
        options=prefs.load()
        options.update(ribbon_automatik=False,ribbon_darstellung=mode,ribbon_config=prefs.config())
        try:prefs.save(options)
        except (ValueError,RuntimeError,PermissionError) as exc:
            self.status.setText(str(exc));return False
        sync=getattr(self.ribbon_editor,"sync_presentation",None)
        if callable(sync):sync()
        return True

    def _apply_ribbon_tabs(self):
        prefs=getattr(self,"_ribbon_preferences",None)
        if prefs is None or self.tabs is None:return
        known=self._server_ribbon_base_order
        ordered=[page for page in prefs.load()["ribbon_reihenfolge"] if page in known]
        order=ordered+[page for page in known if page not in ordered]
        # A previous custom order predates the new native Dokumente page.
        # Insert it next to Auftraege unless explicitly placed by the user.
        if "Dokumente" not in ordered and "Dokumente" in order and "Aufträge" in order:
            order.remove("Dokumente");order.insert(order.index("Aufträge")+1,"Dokumente")
        self.tabs._apply_tab_order(order)

    def server_ribbon_covers(self,page,key):
        return bool(self._ribbon_aktions_versteckt() and
                    key in getattr(self,"_server_ribbon_keys",{}).get(page,set())
                    and callable(getattr(self,"_server_ribbon_actions",{}).get(key)))

    def _ribbon_aktions_versteckt(self):
        return bool(self.tabs is not None and getattr(self.tabs,"_band_sichtbar",False))

    def _sync_shared_native_commands(self,*_):
        kasse=getattr(self,"kasse_tab",None)
        if kasse is not None:kasse._update_controls()
        kv=getattr(self,"kassenverwaltung_tab",None)
        if kv is not None:kv.profile_panel.sync_native_actions();kv._server_shortcuts.sync_native_actions()
        art=getattr(self,"artikelverwaltung_tab",None)
        if art is not None:art._sync_server_native_actions()
        wws=getattr(self,"wws_tab",None)
        if wws is not None:
            wws.sync_server_journal_actions()
            wws.sync_server_reports_actions()
            wws.sync_server_transfer_actions()
            wws.sync_server_count_actions()

    def _ribbon_buttons_aktualisieren(self):
        if self._shared_ui and self.tabs is not None:
            self.tabs.zustand_aktualisieren()
            self._sync_shared_native_commands()

    def _purchase_allowed(self,write):
        from wws.server_purchase_binding import available
        return available(self.wws_tab,write)

    def _shared_site_can_save(self):
        from wws.server_site_details_binding import can_save
        return can_save(self.wws_tab)

    def _shared_edit_mode(self):
        if self._resource=="inventory" and self.wws_tab._page_lagerorte.isVisible():return self.wws_tab.lagerort_edit_mode
        page=self._shared_pages.get(self._resource)
        if page is None:return None
        return getattr(page,"detail_edit_mode",None) or getattr(page,"edit_mode",None)

    def _shared_dirty(self):
        personal=getattr(self,"personal_tab",None)
        if personal is not None and personal._personal_binding.active() and personal._personal_binding.blocking():return True
        admin=getattr(self,"administration_panel",None)
        if admin is not None and admin.active() and admin.blocking():return True
        terms=getattr(self,"payment_terms_panel",None)
        if terms is not None and terms.active() and terms.blocking():return True
        kv=getattr(self,"kassenverwaltung_tab",None)
        if kv is not None and ((kv.profile_panel.active() and kv.profile_panel.blocking()) or (kv._server_shortcuts.active() and kv._server_shortcuts.blocking())):return True
        properties=getattr(self,"_property_designer",None)
        if properties is not None and properties.blocking():return True
        mode=self._shared_edit_mode()
        return bool(mode and mode.is_dirty())

    def _shared_can_write_resource(self,kind):
        source=self._shared_sources.get(kind)
        return bool(self._resource==kind and self.session and self.session.allowed(kind,"write")
                    and source is not None and not source.read_only and not self._busy
                    and self._pending_write is None and self._shared_saved_number is None)

    def _shared_can_save_resource(self,kind):
        if not self._shared_can_write_resource(kind):return False
        page=self._shared_pages.get(kind);mode=self._shared_edit_mode()
        name=getattr(page,"e_name",None) if kind!="suppliers" else page.form.e_name
        return bool(mode and mode.editing and name is not None and name.text().strip())

    def _shared_can_create_resource(self,kind):
        if kind in ("company-profile","company-users") or not self._shared_can_write_resource(kind):return False
        if kind=="customers":
            return {"customer_auto_number","customer_number_reservations"}<=self.client.features
        capability={"customers":"customer_auto_number","suppliers":"supplier_auto_number"}.get(kind)
        return capability is None or capability in self.client.features

    def _shared_can_order(self):
        source=self._shared_sources.get("order-drafts")
        return bool(self.tabs.currentWidget() is self.server_order_documents_page() and self._shared_can_write_resource("order-drafts") and source.loaded and not self._modal_depth
                    and {"customers","products","order-drafts"}<=set(self._shared_tickets)
                    and not self.session.expired and self.session.allowed("customers","read") and self.session.allowed("products","read"))

    def _shared_can_edit_order(self):
        return self._shared_can_order() and self._active_order_view().server_draft_selection() is not None

    def _shared_can_travel(self):
        from ui.server_travel_draft import can_open
        return can_open(self,edit=True)

    def _shared_can_edit_travel(self):
        return self._shared_can_travel() and self._active_order_view().server_travel_selection() is not None

    def _shared_show_travel(self,*,edit=None):
        from ui.server_travel_draft import open_dialog
        selected=self._active_order_view().server_travel_selection()
        if selected is not None:open_dialog(self,selected,edit=self._shared_can_edit_travel() if edit is None else edit)

    def _shared_can_contract(self):
        from ui.server_contract_draft import can_open
        return can_open(self,edit=True)

    def _shared_can_edit_contract(self):
        return self._shared_can_contract() and self._active_order_view().server_contract_selection() is not None

    def _shared_show_contract(self,*,edit=None):
        from ui.server_contract_draft import open_dialog
        selected=self._active_order_view().server_contract_selection()
        if selected is not None:open_dialog(self,selected,edit=self._shared_can_edit_contract() if edit is None else edit)

    def _shared_show_travel_contract(self):
        from ui.server_travel_contract_draft import open_linked
        open_linked(self)

    def _shared_travel_workflow_available(self):
        from services.server_travel_contract_drafts import allowed
        # The original action is available only for this actual server slice.
        # Never dispatch the legacy local/issuing workflow on the server.
        return allowed(self.client,self.session,write=True)

    def _shared_can_travel_workflow(self):
        from ui.server_travel_contract_draft import can_create
        return can_create(self)

    def _shared_execute_travel_workflow(self):
        from ui.server_travel_contract_draft import start_link
        if self._shared_can_travel_workflow():start_link(self)

    def _shared_create_order(self):
        from ui.server_travel_contract_draft import can_create,start_link
        if can_create(self):start_link(self);return
        self._shared_create_regular_order()

    def _shared_create_regular_order(self):
        if self._shared_can_order():self._record_dialog({},str(uuid4()),None)
        elif self._shared_can_contract():
            from ui.server_contract_draft import open_dialog
            open_dialog(self)
        elif self._shared_can_travel():
            from ui.server_travel_draft import open_dialog
            open_dialog(self)

    def _shared_edit_order(self):
        if not self._shared_can_edit_order():return
        selected=self._active_order_view().server_draft_selection()
        session=self.session
        def received(record):
            if (type(record) is not dict or record.get("id")!=selected["id"]
                    or record.get("revision")!=selected["revision"] or type(record.get("data")) is not dict):
                self.status.setText("Entwurfsstand geändert. Bitte aktualisieren.");return
            self._record_dialog(record["data"],record["id"],record["revision"])
        self._submit(lambda:self.client.get(session,"order-drafts",selected["id"]),received)

    def _shared_can_confirm_order(self):
        return bool(self._shared_can_edit_order() and self.client.internal_order_confirm_allowed(self.session)
                    and self._shared_sources["order-drafts"].allow_confirmed)

    def _shared_confirm_order(self):
        if not self._shared_can_confirm_order():return
        selected=self._active_order_view().server_draft_selection();session=self.session;generation=self._generation
        def received(profile):
            if (generation!=self._generation or session is not self.session or session.expired
                    or not self._shared_can_confirm_order() or self._active_order_view().server_draft_selection()!=selected):return
            text=(f"Firma: {profile['data']['name']}\nEmpfänger: {selected['name']}\nGespeicherte Summe: {fmt_eur(selected['gross'])}\n"
                    f"Entwurfsrevision: {selected['revision']} | Firmenprofilrevision: {profile['revision']}\n\n"
                    "Der Entwurf wird unveränderlich intern bestätigt und erhält eine interne Server-Auftragsnummer. "
                    "Keine rechtsverbindliche Ausgabe, keine Rechnung, Zahlung, Lagerbuchung, TSE-Signatur oder E-Mail.\n\n"
                    "Der Vorgang kann in diesem Pilot nicht rückgängig gemacht werden. Jetzt intern bestätigen?")
            dialog=QMessageBox(QMessageBox.Icon.Question,"Auftrag intern bestätigen",text,QMessageBox.Yes|QMessageBox.No,self)
            dialog.setTextFormat(Qt.PlainText);dialog.setDefaultButton(QMessageBox.No)
            self._order_confirm_dialog=dialog;self._modal_depth+=1;self._update_controls()
            try:accepted=dialog.exec()==QMessageBox.Yes
            finally:
                self._order_confirm_dialog=None;self._modal_depth-=1
                dialog.setText("");dialog.deleteLater()
            if not accepted or generation!=self._generation or session is not self.session or session.expired or not self._shared_can_confirm_order():
                self._update_controls();self._drain_live_refresh();return
            try:
                self._pending_write=self._shared_sources["order-drafts"].prepare_confirmation(selected["id"],selected["revision"],profile["revision"],session)
            except (ValueError,PermissionError) as exc:
                self.status.setText(str(exc));self._update_controls();return
            self._send_pending()
        self._submit(lambda:self.client.confirmation_profile(session),received)

    def _shared_show_confirmed_order(self):
        selected=self._active_order_view().server_confirmed_selection() if self._resource=="order-drafts" else None
        if (selected is None or self._busy or self._modal_depth or self._pending_write is not None
                or not self.client.internal_order_read_allowed(self.session)):return
        session=self.session;generation=self._generation
        def received(record):
            if (generation!=self._generation or session is not self.session or session.expired or self._resource!="order-drafts"
                    or self._active_order_view().server_confirmed_selection()!=selected):return
            from application.order_draft_data_source import ServerConfirmedOrderContext
            try:
                context=ServerConfirmedOrderContext(session,selected,record)
                dialog=_OrderDraftDialog(self,"Bestellung",parent=self,data_context="server",server_confirmed=context)
            except (ValueError,PermissionError):
                self.status.setText("Interner Auftragsstand nicht eindeutig bestätigt.");return
            self._draft_editor=dialog;self._modal_depth+=1;self._update_controls()
            try:dialog.exec()
            finally:
                self._draft_editor=None;self._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
            if generation==self._generation and session is self.session:self._update_controls();self._drain_live_refresh()
        self._submit(lambda:self.client.confirmed_internal_order(session,selected["id"]),received)

    def _shared_creditor_available(self):
        from services.server_creditor_invoice_drafts import allowed
        return allowed(self.client,self.session)

    def _shared_can_creditor(self):
        from ui.server_creditor_invoice import can_open
        return can_open(self,edit=True)

    def _shared_can_edit_creditor(self):
        return self._shared_can_creditor() and self._active_order_view().server_creditor_selection() is not None

    def _shared_show_creditor(self,*,edit=None):
        from ui.server_creditor_invoice import open_dialog
        selected=self._active_order_view().server_creditor_selection()
        if selected:open_dialog(self,selected,edit=self._shared_can_edit_creditor() if edit is None else edit)

    def _shared_can_standalone_invoice(self):
        source=self._shared_sources.get("order-drafts")
        return bool(self.tabs is not None and self.tabs.currentWidget() in (self.uebersicht_tab,self.beleg_dokumente_tab)
                    and self._shared_can_write_resource("order-drafts") and source is not None and source.loaded
                    and source.allow_standalone_invoice and self._shared_write_preview and not self._modal_depth
                    and {"customers","products","order-drafts"}<=set(self._shared_tickets)
                    and self.client.standalone_invoice_allowed(self.session,write=True))

    def _shared_can_edit_standalone_invoice(self):
        return self._shared_can_standalone_invoice() and self._active_order_view().server_invoice_selection() is not None and not self._active_order_view().server_invoice_selection().get("rehearsal_number")

    def _shared_can_edit_travel_contract_invoice(self):
        from ui.server_travel_contract_invoice import can_edit
        return can_edit(self)

    def _shared_show_travel_contract_invoice(self,*,edit=False):
        from ui.server_travel_contract_invoice import open_dialog
        open_dialog(self,edit=edit)

    def _shared_can_new_document(self):
        from ui.server_travel_contract_invoice import can_create
        if self._active_order_view().server_travel_contract_selection() is not None:return can_create(self)
        if self._active_order_view().server_contract_selection() is not None or self._active_order_view().server_travel_selection() is not None or self._active_order_view().server_travel_contract_invoice_selection() is not None:return False
        return self._shared_can_followup() or self._shared_can_standalone_invoice() or self._shared_can_creditor()

    def _shared_create_document(self):
        if self._active_order_view().server_travel_contract_selection() is not None:
            from ui.server_travel_contract_invoice import open_dialog
            open_dialog(self,create=True);return
        if self._active_order_view().server_contract_selection() is not None or self._active_order_view().server_travel_selection() is not None or self._active_order_view().server_travel_contract_invoice_selection() is not None:return
        if self._shared_can_followup():self._shared_create_followup()
        elif self._shared_can_standalone_invoice():self._shared_standalone_invoice_dialog(None,edit=True)
        elif self._shared_can_creditor():
            from ui.server_creditor_invoice import open_dialog
            open_dialog(self)

    def _shared_show_standalone_invoice(self,*,edit=False):
        selected=self._active_order_view().server_invoice_selection() if self._resource=="order-drafts" else None
        if selected is not None:
            if selected.get("rehearsal_number"):
                if not edit:self._shared_preview_order()
            else:self._shared_standalone_invoice_dialog(selected,edit=edit)

    def _shared_standalone_invoice_dialog(self,selected,*,edit):
        if edit and not self._shared_can_standalone_invoice():return
        if not edit and selected is None:return
        if (self._resource!="order-drafts" or self._busy or self._modal_depth or self._pending_write is not None
                or self._shared_saved_number is not None or not self.client.standalone_invoice_allowed(self.session)):return
        session=self.session;generation=self._generation
        def current():
            return (generation==self._generation and session is self.session and not session.expired
                    and self._resource=="order-drafts" and self.tabs.currentWidget() in (self.uebersicht_tab,self.beleg_dokumente_tab)
                    and (selected is None or self._active_order_view().server_invoice_selection()==selected))
        def load():
            record=self.client.invoice_record(session,selected["id"]) if selected else None
            if not edit:return record,None,None,None
            customers,more_c=self.client.list(session,"customers");products,more_p=self.client.list(session,"products")
            if more_c or more_p:raise ServerError("Zu viele Stammdaten für den Pilotpicker; keine unvollständige Auswahl.")
            profile=self.client.company_profile(session)
            if (not isinstance(profile,dict) or profile.get("tenant_id")!=session.tenant_id or profile.get("company_id")!=session.company_id
                    or type(profile.get("revision")) is not int or profile["revision"]<1):raise ServerError("Firmenprofil nicht eingerichtet oder nicht eindeutig.")
            return record,customers,products,profile["revision"]
        def received(result):
            if not current() or (edit and not self._shared_can_standalone_invoice()):return
            from application.order_draft_data_source import ServerInvoiceEditorContext,ServerInvoiceReadContext
            record,customers,products,company_revision=result
            try:
                if selected is not None and (not isinstance(record,dict) or record.get("id")!=selected["id"] or record.get("revision")!=selected["revision"]):
                    raise ValueError("Rechnungsentwurf wurde geändert. Bitte aktualisieren.")
                if edit:
                    context=ServerInvoiceEditorContext(session,selected["id"] if selected else str(uuid4()),selected["revision"] if selected else None,
                                                       record["data"] if selected else {},customers,products,company_revision=company_revision,
                                                       allow_free_positions="invoice_free_positions" in self.client.features,allow_deposits="invoice_draft_deposits" in self.client.features)
                    context.allow_creditor_switch=selected is None and self._shared_can_creditor()
                else:context=ServerInvoiceReadContext(session,selected,record)
                dialog=_OrderDraftDialog(self,"Rechnung",parent=self,data_context="server",server_invoice=context)
            except (ValueError,TypeError,KeyError,PermissionError) as exc:self.status.setText(str(exc));return
            self._draft_editor=dialog;self._modal_depth+=1;self._update_controls()
            try:
                accepted=dialog.exec()==QDialog.Accepted;values=dict(dialog.data) if accepted else {}
            finally:
                self._draft_editor=None;self._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
            if not current():return
            if not accepted or not edit or not self._shared_can_standalone_invoice():
                self._update_controls();self._drain_live_refresh();return
            if values=={"switch_creditor":True}:
                from ui.server_creditor_invoice import open_dialog
                if self._shared_can_creditor():open_dialog(self)
                return
            try:self._pending_write=self._shared_sources["order-drafts"].prepare_invoice_save(context,values,session)
            except (ValueError,PermissionError) as exc:self.status.setText(str(exc));self._update_controls();return
            self._send_pending()
        self.status.setText("Zulässiger Rechnungsentwurf wird geladen.")
        self._submit(load,received)

    def _shared_can_followup(self):
        source=self._shared_sources.get("order-drafts")
        return bool(self._resource=="order-drafts" and source is not None and source.loaded
                    and self._shared_write_preview and self.client.followup_allowed(self.session,write=True)
                    and not self._busy and not self._modal_depth and self._pending_write is None
                    and self._shared_saved_number is None and self._active_order_view().server_confirmed_selection() is not None)

    def _shared_create_followup(self):
        if not self._shared_can_followup():return
        selected=self._active_order_view().server_confirmed_selection();session=self.session;generation=self._generation
        def received(result):
            if (generation!=self._generation or session is not self.session or session.expired or not self._shared_can_followup()
                    or self._active_order_view().server_confirmed_selection()!=selected):return
            from application.order_draft_data_source import ServerFollowupContext
            try:
                context=ServerFollowupContext(session,selected,result[0],result[1],allow_details=self.client.followup_edit_allowed(session),allow_deposits="followup_invoice_draft_deposits" in self.client.features)
                dialog=_OrderDraftDialog(self,next(iter(context.options)),parent=self,data_context="server",server_followup=context)
            except (ValueError,TypeError,KeyError,PermissionError) as exc:self.status.setText(str(exc));return
            self._draft_editor=dialog;self._modal_depth+=1;self._update_controls()
            try:
                accepted=dialog.exec()==QDialog.Accepted
                value=dict(dialog.data)
            finally:
                self._draft_editor=None;self._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
            if generation!=self._generation or session is not self.session or session.expired:return
            if not accepted or value.get("kind") not in context.options or not self._shared_can_followup() or self._active_order_view().server_confirmed_selection()!=selected:
                self._update_controls();self._drain_live_refresh();return
            self._pending_write={"resource":"followup-draft","selected":selected,"kind":value["kind"],"details":value.get("details",{}),"key":str(uuid4()),"in_flight":False,**({"deposit_proposals":value["deposit_proposals"]} if "deposit_proposals" in value else {})}
            self._send_pending()
        self._submit(lambda:(self.client.confirmed_internal_order(session,selected["id"]),self.client.followup_options(session,selected)),received)

    def _shared_can_edit_followup(self):
        source=self._shared_sources.get("order-drafts")
        return bool(self._resource=="order-drafts" and source is not None and source.loaded and self._shared_write_preview
                    and self.client.followup_edit_allowed(self.session) and not self._busy and not self._modal_depth
                    and self._pending_write is None and self._shared_saved_number is None
                    and self._active_order_view().server_followup_selection() is not None
                    and not self._active_order_view().server_followup_selection().get("archive_number") and not self._active_order_view().server_followup_selection().get("rehearsal_number"))

    def _shared_edit_selected_order(self):
        if self._shared_can_edit_travel_contract_invoice():self._shared_show_travel_contract_invoice(edit=True)
        elif self._shared_can_edit_creditor():self._shared_show_creditor(edit=True)
        elif self._shared_can_edit_travel():self._shared_show_travel(edit=True)
        elif self._shared_can_edit_contract():self._shared_show_contract(edit=True)
        elif self._shared_can_edit_standalone_invoice():self._shared_show_standalone_invoice(edit=True)
        elif self._shared_can_edit_followup():self._shared_show_followup(edit=True)
        else:self._shared_edit_order()

    def _shared_show_followup(self,*,edit=False):
        if edit and not self._shared_can_edit_followup():return
        selected=self._active_order_view().server_followup_selection() if self._resource=="order-drafts" else None
        if (selected is None or self._busy or self._modal_depth or self._pending_write is not None
                or not self.client.followup_allowed(self.session)):return
        if selected.get("archive_number") or selected.get("rehearsal_number"):
            if not edit:self._shared_preview_order()
            return
        session=self.session;generation=self._generation
        def received(record):
            if (generation!=self._generation or session is not self.session or session.expired
                or self._resource!="order-drafts" or self._active_order_view().server_followup_selection()!=selected):return
            from application.order_draft_data_source import ServerFollowupContext
            try:
                context=ServerFollowupContext(session,selected,record,allow_details="followup_draft_edit" in self.client.features,edit=edit,allow_deposits="followup_invoice_draft_deposits" in self.client.features)
                dialog=_OrderDraftDialog(self,selected["kind"],parent=self,data_context="server",server_followup=context)
            except (ValueError,TypeError,KeyError,PermissionError):self.status.setText("Folgebelegstand nicht eindeutig bestätigt.");return
            self._draft_editor=dialog;self._modal_depth+=1;self._update_controls()
            try:
                accepted=dialog.exec()==QDialog.Accepted;value=dict(dialog.data)
            finally:
                self._draft_editor=None;self._modal_depth-=1;dialog.force_close_server_draft();dialog.deleteLater()
            if generation!=self._generation or session is not self.session or session.expired:return
            if accepted and edit and self._shared_can_edit_followup() and self._active_order_view().server_followup_selection()==selected:
                self._pending_write={"resource":"followup-edit","selected":selected,"details":value["details"],"key":str(uuid4()),"in_flight":False,**({"deposit_proposals":value["deposit_proposals"]} if "deposit_proposals" in value else {})}
                self._send_pending()
            else:self._update_controls();self._drain_live_refresh()
        self._submit(lambda:self.client.followup_record(session,selected["id"]),received)

    def _shared_can_preflight(self):
        source=self._shared_sources.get("order-drafts")
        if not (self._resource=="order-drafts" and source is not None and source.loaded and not self._busy
                and not self._modal_depth and self._pending_write is None and self._shared_saved_number is None):return False
        view=self._active_order_view();invoice=view.server_invoice_selection();followup=view.server_followup_selection()
        return bool((invoice is not None and not invoice.get("rehearsal_number") and self.client.invoice_preflight_allowed(self.session))
                    or (followup is not None and not followup.get("archive_number") and not followup.get("rehearsal_number") and self.client.followup_preflight_allowed(self.session)))

    def _shared_preflight(self):
        if not self._shared_can_preflight():return
        view=self._active_order_view();standalone=view.server_invoice_selection() is not None
        selection=view.server_invoice_selection if standalone else view.server_followup_selection
        selected=selection();session=self.session;generation=self._generation
        from services.server_invoice_issuance_rehearsal import allowed as rehearsal_allowed
        if selected.get("kind")=="Rechnung" and self._shared_write_preview and self._shared_sources["order-drafts"].rehearsal_scope and rehearsal_allowed(self.client,session,write=True):
            from ui.server_invoice_issuance_rehearsal import run_rehearsal
            run_rehearsal(self,selection,selected,session,generation);return
        def received(result):
            if (generation!=self._generation or session is not self.session or session.expired
                    or self._resource!="order-drafts" or selection()!=selected):return
            from server.followup_details import LABELS,PREFLIGHT_ISSUE_LABELS
            messages=[LABELS[k] for k in result["missing_fields"]]+[PREFLIGHT_ISSUE_LABELS[k] for k in result["issues"]]
            text="Fehlende Angaben bzw. Konflikte:\n\n"+"\n".join("• "+m for m in messages) if messages else "Die geprüften Daten, Vorlagen und Nummernkreisregeln sind vollständig."
            if result["binding_revision"]:
                text+=f"\n\nVorlagenzuordnung: Revision {result['binding_revision']}"
            if result["numbering"]:
                number=result["numbering"]
                text+="\nNummernformat: "+number["prefix"]+"-"+number["period"]+"-"+"#"*number["width"]
            from services.server_confirmation_archive import allowed as archive_allowed
            can_archive=bool(result["technical_ready"] and selected["kind"]=="Bestellbestätigung" and self._shared_write_preview and archive_allowed(self.client,session,write=True))
            text+="\n\nEs wurde noch keine Nummer vergeben."
            text+=("\nBestätigung jetzt intern archivieren? Der gespeicherte Entwurf wird unveränderlich. Keine E-Mail, Lager- oder Zahlungsbuchung." if can_archive else " Die verbindliche Ausgabe ist noch nicht freigegeben.")
            self.status.setText("Zentrale Ausgabeprüfung abgeschlossen.")
            self._modal_depth+=1;self._update_controls()
            accepted=False
            try:
                if can_archive:accepted=QMessageBox.question(self,"Bestellbestätigung intern archivieren",text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
                else:QMessageBox.information(self,"Ausgabeprüfung (Server)",text)
            finally:self._modal_depth-=1
            if generation==self._generation and session is self.session:
                if accepted and self._shared_can_preflight() and selection()==selected and archive_allowed(self.client,session,write=True):
                    self._pending_write={"resource":"confirmation-archive","selected":selected,"preflight":result,"key":str(uuid4()),"in_flight":False}
                    self._send_pending();return
                self._update_controls();self._drain_live_refresh()
        self.status.setText("Zentrale Ausgabeprüfung läuft.")
        self._submit(lambda:self.client.invoice_preflight(session,selected) if standalone else self.client.followup_preflight(session,selected),received)

    def _shared_can_attachments(self):
        from services.server_creditor_originals import allowed as creditor_originals_allowed
        source=self._shared_sources.get("order-drafts")
        return bool(self._resource=="order-drafts" and source is not None and source.loaded
                    and not self._busy and not self._modal_depth and self._pending_write is None
                    and self._shared_saved_number is None
                    and ((self._active_order_view().server_creditor_selection() is not None and creditor_originals_allowed(self.client,self.session))
                         or (self._active_order_view().server_draft_selection() is not None and self.client.attachments_allowed(self.session,"read"))
                         or (self._active_order_view().server_confirmed_selection() is not None and self.client.confirmed_attachments_allowed(self.session))))

    def _shared_open_attachments(self):
        if not self._shared_can_attachments():return
        confirmed=self._active_order_view().server_confirmed_selection()
        creditor=self._active_order_view().server_creditor_selection()
        selected=creditor or confirmed or self._active_order_view().server_draft_selection()
        self._show_attachment_dialog(selected["id"],confirmed_revision=confirmed["revision"] if confirmed else None,
                                     read_only=not self._shared_write_preview,creditor_selection=creditor)

    def _shared_archive_output_available(self):
        from services.server_confirmation_archive import allowed
        return allowed(self.client,self.session)

    def _shared_can_archive_output(self):
        if not self._shared_archive_output_available() or not self._shared_can_preview_order():return False
        selected=self._active_order_view().server_followup_selection()
        return bool(selected and selected.get("kind")=="Bestellbestätigung" and selected.get("archive_number"))

    def _shared_archive_output(self,*,print_pdf=False):
        if not self._shared_can_archive_output():return
        from pathlib import Path
        from services.server_client import download_target,save_verified_attachment
        from services.server_confirmation_archive import ConfirmationArchive,ArchivedConfirmationPreview
        selected=self._active_order_view().server_followup_selection();session=self.session;generation=self._generation
        path=None;target=None
        def current():
            return (generation==self._generation and session is self.session and not session.expired
                    and self._resource=="order-drafts" and self._active_order_view().server_followup_selection()==selected
                    and self._shared_archive_output_available())
        if not print_pdf:
            from PySide6.QtWidgets import QFileDialog
            self._modal_depth+=1;self._update_controls()
            try:
                filename,_=QFileDialog.getSaveFileName(self,"Archiv-PDF exportieren",selected["archive_number"]+".pdf","PDF (*.pdf)",options=QFileDialog.DontConfirmOverwrite)
                if not filename or not current():return
                path=Path(filename)
                if path.suffix.casefold()!=".pdf":path=path.with_name(path.name+".pdf")
                target=download_target(path)
                if target is not None and QMessageBox.question(self,"PDF ersetzen?","Die gewählte Datei existiert bereits. Mit dieser Archivfassung ersetzen?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            except (OSError,ValueError,ServerError) as exc:
                self.status.setText(str(exc));return
            finally:self._modal_depth-=1;self._update_controls()
        if not current():return
        self.status.setText("Verifizierte Archivfassung wird geladen.")
        def received(preview):
            if not current() or not isinstance(preview,ArchivedConfirmationPreview):return
            if (preview.draft_id,preview.draft_revision,preview.number,preview.tenant_id,preview.company_id)!=(selected["id"],selected["revision"],selected["archive_number"],session.tenant_id,session.company_id):return
            try:
                if print_pdf:
                    from services.druck_service import DruckService
                    self._modal_depth+=1;self._update_controls()
                    try:done=DruckService(self).print_verified_archive_pdf(preview.content,guard=current)
                    finally:self._modal_depth-=1;self._update_controls()
                    if current():self.status.setText("Archiv-Druckauftrag übergeben." if done else "Drucken abgebrochen.")
                else:
                    save_verified_attachment(path,preview.content,target)
                    self.status.setText("Archiv-PDF exportiert. Keine neue Ausgabe erzeugt.")
            except (OSError,ValueError,RuntimeError) as exc:
                if current():self.status.setText(str(exc))
        self._submit(lambda:ConfirmationArchive(self.client,session).preview(selected),received)

    def _shared_sender_accounts_available(self):
        from services.server_sender_accounts import allowed
        return bool(self._shared_write_preview and allowed(self.client,self.session,write=True))

    def _shared_can_sender_accounts(self):
        return bool(self._shared_sender_accounts_available() and self._resource=="company-profile" and not self._busy
                    and not self._modal_depth and self._pending_write is None)

    def _shared_open_sender_accounts(self, *, selection=None):
        if not self._shared_can_sender_accounts():return
        from services.server_sender_accounts import SenderAccounts
        from ui.server_sender_accounts import ServerSenderAccountsDialog
        session=self.session;generation=self._generation;registry=SenderAccounts(self.client,session)
        def current():
            return (generation==self._generation and session is self.session and not session.expired and
                    self._resource=="company-profile" and self._shared_sender_accounts_available())
        def loaded(rows):
            if not current():return
            if selection is not None and not any((row["id"],row["revision"])==selection for row in rows):
                self.status.setText("Mailkonto geändert. Bitte Ansicht aktualisieren.")
                panel=getattr(self.firma_tab,"mail_panel",None)
                if panel is not None:panel.refresh()
                return
            dialog=ServerSenderAccountsDialog(self,rows,tenant_id=session.tenant_id,company_id=session.company_id);self._sender_accounts_dialog=dialog
            if selection is not None:
                index=next(i for i,row in enumerate(dialog.rows) if (row["id"],row["revision"])==selection)
                dialog.table.selectRow(index);dialog._selection()
            def save(payload):
                if not current():dialog.force_close();return
                def done(value):
                    if current():dialog.saved(value)
                    else:dialog.force_close()
                def failed(error):
                    if current():dialog.failed(str(error),uncertain=getattr(error,"uncertain",False))
                    else:dialog.force_close()
                self._submit(lambda:registry.save(payload["id"],payload["revision"],payload["data"]),done,on_error=failed)
            def probe(payload):
                if not current():dialog.force_close();return
                def done(value):
                    if current():dialog.probed(value)
                    else:dialog.force_close()
                def failed(error):
                    if current():dialog.probe_failed(str(error))
                    else:dialog.force_close()
                self._submit(lambda:registry.probe(payload["id"],payload["revision"]),done,on_error=failed)
            dialog.save_requested.connect(save);dialog.probe_requested.connect(probe)
            self._modal_depth+=1;self._update_controls()
            try:dialog.exec()
            finally:
                self._sender_accounts_dialog=None;self._modal_depth-=1;dialog.force_close();dialog.deleteLater();self._update_controls()
                if current():
                    panel=getattr(self.firma_tab,"mail_panel",None)
                    if panel is not None and panel.ctx is session:panel.refresh()
        self._submit(registry.list,loaded)

    def _shared_archive_mail_available(self):
        from services.server_confirmation_mail import allowed
        return bool(self._shared_write_preview and allowed(self.client,self.session))

    def _shared_can_archive_mail(self):
        return self._shared_archive_mail_available() and self._shared_can_archive_output()

    def _shared_archive_mail(self):
        if not self._shared_can_archive_mail():return
        from services.server_confirmation_mail import ConfirmationMailDraft
        from ui.server_archive_mail import ServerArchiveMailDialog
        selected=self._active_order_view().server_followup_selection();session=self.session;generation=self._generation
        source=ConfirmationMailDraft(self.client,session)
        def current():
            return (generation==self._generation and session is self.session and not session.expired
                    and self._resource=="order-drafts" and self._active_order_view().server_followup_selection()==selected
                    and self._shared_archive_mail_available())
        def loaded(view):
            if not current():return
            dialog=ServerArchiveMailDialog(self,view)
            self._archive_mail_dialog=dialog
            def save(data):
                if not current():dialog.force_close();return
                def done(result):
                    nonlocal view
                    if not current():dialog.force_close();return
                    view=result
                    if "delivery" in result:dialog.saved(result)
                    else:dialog.set_saving(False);dialog.accept()
                    self.status.setText("E-Mail-Entwurf zentral gespeichert. Nicht versendet.")
                def failed(error):
                    if current():
                        dialog.fail("Entwurf inzwischen geändert. Bitte erneut öffnen und vergleichen." if getattr(error,"status",None)==412 else str(error))
                    else:dialog.force_close()
                self._submit(lambda:source.save(selected,view,data["data"],data["sender"]),done,on_error=failed)
            def send():
                if not current():dialog.force_close();return
                operation=str(uuid4());prior=view
                def transmit():
                    receipt=source.send(selected,prior,operation)
                    try:new=source.load(selected)
                    except ServerError:new=None
                    return receipt,new
                def done(result):
                    nonlocal view
                    if not current():dialog.force_close();return
                    receipt,new=result
                    if new is not None:view=new;dialog.saved(new)
                    dialog.sent(receipt)
                    self.status.setText({"accepted":"SMTP-Annahme bestätigt. Keine Zustellbestätigung.",
                        "not_sent":"E-Mail nicht gesendet.","unknown":"E-Mail-Versandstatus unbekannt. Keine Wiederholung."}[receipt["state"]])
                def failed(error):
                    if current():dialog.send_failed(str(error),getattr(error,"uncertain",True))
                    else:dialog.force_close()
                self._submit(transmit,done,on_error=failed)
            dialog.save_requested.connect(save);dialog.send_requested.connect(send)
            self._modal_depth+=1;self._update_controls()
            try:dialog.exec()
            finally:
                self._archive_mail_dialog=None;self._modal_depth-=1
                dialog.force_close();dialog.deleteLater();self._update_controls()
        self.status.setText("Persönlicher Archiv-Mailentwurf wird geladen.")
        self._submit(lambda:source.load(selected),loaded)

    def _shared_can_preview_order(self):
        from services.server_contract_drafts import preview_allowed as contract_preview_allowed
        from services.server_travel_drafts import preview_allowed as travel_preview_allowed
        from services.server_creditor_invoice_drafts import preview_allowed as creditor_preview_allowed
        from services.server_travel_contract_invoices import preview_allowed as linked_invoice_preview_allowed
        source=self._shared_sources.get("order-drafts")
        return bool(self._resource=="order-drafts" and source is not None and source.loaded
                    and not self._busy and not self._modal_depth and self._pending_write is None
                    and self._shared_saved_number is None
                    and ((linked_invoice_preview_allowed(self.client,self.session) and self._active_order_view().server_travel_contract_invoice_selection() is not None)
                         or (creditor_preview_allowed(self.client,self.session) and self._active_order_view().server_creditor_selection() is not None)
                         or (travel_preview_allowed(self.client,self.session) and self._active_order_view().server_travel_selection() is not None)
                         or (contract_preview_allowed(self.client,self.session) and self._active_order_view().server_contract_selection() is not None)
                         or (self.client.standalone_invoice_allowed(self.session)
                          and self._active_order_view().server_invoice_selection() is not None)
                         or (self.client.draft_preview_allowed(self.session)
                          and self._active_order_view().server_draft_selection() is not None)
                         or (self.client.confirmed_preview_allowed(self.session)
                             and self._active_order_view().server_confirmed_selection() is not None)
                         or (self.client.followup_preview_allowed(self.session)
                             and self._active_order_view().server_followup_selection() is not None)))

    def _shared_preview_order(self):
        if not self._shared_can_preview_order():return
        confirmed=self._active_order_view().server_confirmed_selection() is not None
        followup=self._active_order_view().server_followup_selection() is not None
        invoice=self._active_order_view().server_invoice_selection() is not None
        contract=self._active_order_view().server_contract_selection() is not None
        travel=self._active_order_view().server_travel_selection() is not None
        creditor=self._active_order_view().server_creditor_selection() is not None
        linked_invoice=self._active_order_view().server_travel_contract_invoice_selection() is not None
        selection=self._active_order_view().server_travel_contract_invoice_selection if linked_invoice else self._active_order_view().server_creditor_selection if creditor else self._active_order_view().server_travel_selection if travel else self._active_order_view().server_contract_selection if contract else self._active_order_view().server_invoice_selection if invoice else self._active_order_view().server_followup_selection if followup else self._active_order_view().server_confirmed_selection if confirmed else self._active_order_view().server_draft_selection
        selected=selection()
        self._request_server_order_preview(selected,lambda:self._resource=="order-drafts" and selection()==selected)

    def _request_server_order_preview(self,selected,selection_valid):
        session=self.session;generation=self._generation
        followup=selected["status"]=="followup_draft"
        confirmed=selected["status"]=="confirmed_internal"
        archived=bool(followup and selected.get("archive_number"))
        rehearsal=bool(selected.get("rehearsal_number"))
        invoice=selected["status"]=="invoice_draft"
        contract=selected["status"]=="contract_draft"
        travel=selected["status"]=="travel_draft"
        creditor=selected["status"]=="creditor_invoice_draft"
        linked_invoice=selected["status"]=="travel_contract_invoice_draft"
        def received(preview):
            if (generation!=self._generation or session is not self.session or session.expired
                    or not selection_valid()):return
            if (preview.draft_id!=selected["id"] or preview.draft_revision!=selected["revision"]
                    or (preview.tenant_id,preview.company_id)!=(session.tenant_id,session.company_id)):return
            try:
                from ui.server_draft_preview import ServerDraftPreviewDialog
                dialog=ServerDraftPreviewDialog(self,preview)
            except (ValueError,RuntimeError,ImportError):
                self.status.setText("Native PDF-Vorschau nicht verfügbar. Kein lokaler Ausweichpfad.");return
            self._draft_preview_dialog=dialog;self._modal_depth+=1;self._update_controls()
            try:dialog.exec()
            finally:
                self._draft_preview_dialog=None;self._modal_depth-=1
                dialog.clear_preview();dialog.deleteLater()
            if generation==self._generation and session is self.session:
                self.status.setText("Archivierte Bestellbestätigung geschlossen." if archived else "Unverbindliche Vorschau geschlossen.")
                self._update_controls();self._drain_live_refresh()
        self.status.setText("Verifizierte PDF-Vorschau wird geladen.")
        if rehearsal:
            from services.server_invoice_issuance_rehearsal import InvoiceRehearsal
            self._submit(lambda:InvoiceRehearsal(self.client,session).preview(selected),received)
        elif archived:
            from services.server_confirmation_archive import ConfirmationArchive
            self._submit(lambda:ConfirmationArchive(self.client,session).preview(selected),received)
        elif contract:
            from services.server_contract_drafts import ContractDraftsClient
            self._submit(lambda:ContractDraftsClient(self.client,session).preview_selection(selected),received)
        elif travel:
            from services.server_travel_drafts import TravelDraftsClient
            self._submit(lambda:TravelDraftsClient(self.client,session).preview_selection(selected),received)
        elif linked_invoice:
            from services.server_travel_contract_invoices import TravelContractInvoicesClient
            self._submit(lambda:TravelContractInvoicesClient(self.client,session).preview_selection(selected),received)
        elif creditor:
            from services.server_creditor_invoice_drafts import CreditorInvoiceDraftsClient
            self._submit(lambda:CreditorInvoiceDraftsClient(self.client,session).preview_selection(selected),received)
        else:
            self._submit(lambda:self.client.invoice_preview(session,selected) if invoice else self.client.followup_preview(session,selected) if followup else self.client.confirmed_preview(session,selected) if confirmed else
                         self.client.draft_preview(session,selected["id"],selected["revision"]),received)

    def _shared_can_save(self):return self._shared_can_save_resource("customers")
    def _shared_can_create(self):return self._shared_can_create_resource("customers")

    def _save_shared_resource(self,kind,values,original_number,revision):
        if not self._shared_can_save_resource(kind):return False
        try:
            source=self._shared_sources[kind]
            opts={} if kind=="products" else {"auto_number": ("customer_auto_number" if kind=="customers" else "supplier_auto_number") in self.client.features}
            if kind=="customers":opts["auto_number"]&="customer_number_reservations" in self.client.features
            self._pending_write=source.prepare_save(values,original_number,revision,**opts)
        except (ValueError,PermissionError) as exc:
            self.status.setText(str(exc));return False
        self._send_pending()
        # Submission is not success; only a confirmed response is committed.
        return False

    def _shared_customer_archive_selection(self):
        if (not self._shared_can_write_resource("customers") or self.session.expired
                or self._modal_depth or self._shared_dirty() or self.tabs.currentWidget() is not self._shared_page):return None
        page=self._shared_page;source=self._customer_source
        selected=page.tree.selectedItems()
        number=page._original_nr;revision=page._loaded_version
        if len(selected)!=1 or selected[0].text(0)!=number or not source.history_selection(number,revision):return None
        matches=[row for row in source.customers() if row["kundennr"]==number]
        if len(matches)!=1:return None
        return source.history_selection(number,revision),number,revision,bool(matches[0].get("archiviert")),matches[0]["name"]

    def _shared_can_archive_customer(self):return self._shared_customer_archive_selection() is not None

    def _shared_archive_customer(self):
        selected=self._shared_customer_archive_selection()
        if selected is None:return False
        session=self.session;generation=self._generation
        _,number,revision,archived,name=selected
        verb="wiederherstellen" if archived else "archivieren"
        self._modal_depth+=1;self._update_controls()
        try:approved=QMessageBox.question(self,"Kundenstatus",f"Kunden '{name}' {verb}? Kundennummer und bisherige Vorgänge bleiben erhalten.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
        finally:self._modal_depth-=1;self._update_controls()
        if not approved or self.session is not session or self._generation!=generation or self._shared_customer_archive_selection()!=selected:return False
        try:self._pending_write=self._customer_source.prepare_archive(number,revision,not archived)
        except (ValueError,PermissionError) as exc:self.status.setText(str(exc));return False
        self._send_pending();return False

    def _save_shared_customer(self,values,original_number,revision):return self._save_shared_resource("customers",values,original_number,revision)
    def _save_shared_product(self,values,original_number,revision):return self._save_shared_resource("products",values,original_number,revision)
    def _save_shared_supplier(self,values,original_number,revision):return self._save_shared_resource("suppliers",values,original_number,revision)

    def _save_shared_supplier_reference(self,record,changes,*,revoke=False):
        if not self._shared_can_write_resource("suppliers") or "supplier_reference_edit" not in self.client.features:return False
        panel=self.wws_tab.panel_lieferanten
        if panel._sel_lieferant(quiet=True)!=record:return False
        try:self._pending_write=self._shared_sources["suppliers"].prepare_reference(record,changes,revoke=revoke)
        except (ValueError,PermissionError) as exc:self.status.setText(str(exc));return False
        self._send_pending();return False

    def _save_shared_company(self,values,revision):
        if not self._shared_can_save_resource("company-profile"):return False
        try:self._pending_write=self._shared_sources["company-profile"].prepare_save(values,revision)
        except (ValueError,PermissionError) as exc:self.status.setText(str(exc));return False
        self._send_pending();return False

    def request_inventory_reports_refresh(self):
        if self._resource!="inventory-reports" or "inventory-reports" not in self._shared_tickets:return
        if self._busy:
            self.wws_tab._reports_timer.start();return
        self._load_rows()

    def request_inventory_journal_refresh(self):
        if self._resource!="inventory-journal" or "inventory-journal" not in self._shared_tickets:return
        source=self._shared_sources["inventory-journal"]
        if source.request()[1] is None:return
        if self._busy:
            self.wws_tab._journal_timer.start();return
        self._load_rows()

    def _shared_refresh(self):
        if self._resource=="inventory" and self.wws_tab._page_lagerorte.isVisible() and self._shared_dirty():
            from wws.server_site_details_binding import context,load
            ctx=context(self.wws_tab)
            if ctx is None or self._busy or self._pending_write is not None:return
            self._modal_depth+=1;self._update_controls()
            try:discard=QMessageBox.question(self,"Lagerortdetails","Ungespeicherte Lagerortdetails verwerfen und aktuellen Serverstand laden?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
            finally:self._modal_depth-=1;self._update_controls()
            if discard and context(self.wws_tab)==ctx:load(self.wws_tab)
            return
        if self._shared_saved_number is None and self._shared_dirty():
            self.status.setText("Ungespeicherte Änderung zuerst speichern oder verwerfen.");return
        self._load_rows()

    def _shared_company_changed(self,index):
        if self.tabs is None:return
        selected=self.tabs.company_pick.itemData(index)
        kasse=getattr(self,"kasse_tab",None)
        if kasse is not None and kasse.has_cart() and tuple(selected or ())!=(self.session.tenant_id,self.session.company_id):
            self.status.setText("Ungebuchten Warenkorb vor Firmenwechsel leeren; keine Übertragung.")
            self.tabs.company_pick.blockSignals(True)
            for i in range(1,self.tabs.company_pick.count()):
                if tuple(self.tabs.company_pick.itemData(i) or ())==(self.session.tenant_id,self.session.company_id):self.tabs.company_pick.setCurrentIndex(i);break
            self.tabs.company_pick.blockSignals(False);return
        design=getattr(self,"design_panel",None)
        if design and design.editor is not None and not design.editor.workspace.confirm_discard():
            self.tabs.company_pick.blockSignals(True)
            for i in range(1,self.tabs.company_pick.count()):
                if tuple(self.tabs.company_pick.itemData(i) or ())==(self.session.tenant_id,self.session.company_id):
                    self.tabs.company_pick.setCurrentIndex(i);break
            self.tabs.company_pick.blockSignals(False);return
        if self._busy or self._modal_depth or self._pending_write is not None or self._shared_dirty() or self._shared_saved_number is not None:
            self.status.setText("Ungespeicherte Änderung zuerst speichern oder verwerfen; bestätigte Änderung aktualisieren.")
            self.tabs.company_pick.blockSignals(True)
            for i in range(1,self.tabs.company_pick.count()):
                if tuple(self.tabs.company_pick.itemData(i) or ())==(self.session.tenant_id,self.session.company_id):self.tabs.company_pick.setCurrentIndex(i);break
            self.tabs.company_pick.blockSignals(False);return
        if not selected:
            # Placeholder cannot clear a signed scope; mirror existing guard.
            self.tabs.company_pick.blockSignals(True)
            for i in range(1,self.tabs.company_pick.count()):
                if tuple(self.tabs.company_pick.itemData(i) or ())==(self.session.tenant_id,self.session.company_id):
                    self.tabs.company_pick.setCurrentIndex(i);break
            self.tabs.company_pick.blockSignals(False);return
        for i in range(1,self.company.count()):
            if tuple(self.company.itemData(i) or ())==tuple(selected):
                self.company.setCurrentIndex(i);self._select_company();return

    def _clear_shared_rows(self):
        if self.tabs is not None:self.tabs.search_edit.clear()
        clear_commands=getattr(self.tabs,"clear_scoped_commands",None)
        if callable(clear_commands):clear_commands()
        if getattr(self,"_general_preferences",None) is not None:
            self._general_preferences.clear();self.allgemein.refresh_preferences();self.allgemein.setEnabled(False)
        terms=getattr(self,"payment_terms_panel",None)
        if terms is not None:terms.clear_scope()
        kasse=getattr(self,"kasse_tab",None)
        if kasse is not None:
            kasse.clear_scope();self.tabs.setTabVisible(self.tabs.indexOf(kasse),False)
        kv=getattr(self,"kassenverwaltung_tab",None)
        if kv is not None:
            kv.profile_panel.clear_scope();kv._server_shortcuts.clear_scope();kv.shortcuts_panel=None;self.tabs.setTabVisible(self.tabs.indexOf(kv),False)
        personal=getattr(self,"personal_tab",None)
        if personal is not None:
            personal._personal_binding.clear();self.tabs.setTabVisible(self.tabs.indexOf(personal),False)
        properties=getattr(self,"_property_designer",None)
        if properties is not None:properties.clear()
        if getattr(self,"_shortcut_preferences",None) is not None:
            self.tastatur_manager.clear();self._shortcut_preferences.clear()
            self.tastatur.refresh();self.tastatur.setEnabled(False)
        wws=getattr(self,"wws_tab",None)
        if wws is not None and getattr(wws,"_server_journal_source",None) is not None:wws.clear_server_journal_view()
        if wws is not None and getattr(wws,"_server_reports_source",None) is not None:wws.clear_server_reports_view()
        if self.fensterglas is not None:self.fensterglas.deactivate()
        if getattr(self,"_ribbon_preferences",None) is not None:
            self._ribbon_preferences.clear()
            self.ribbon_editor.reload_preferences()
            self.ribbon_editor.setEnabled(False)
        if getattr(self,"_appearance_preferences",None) is not None:
            self._appearance_preferences.clear()
            self.darstellung.reload_preferences()
            self.darstellung.setEnabled(False)
        if getattr(self,"mail_history_panel",None) is not None:
            self.mail_history_panel.clear_scope()
            self.tabs.setTabVisible(self.tabs.indexOf(self.mail_history_panel),False)
        if getattr(self,"design_panel",None) is not None:
            self.design_panel.clear_scope()
            self.tabs.setTabVisible(self.tabs.indexOf(self.dokumente_tab),False)
        if getattr(self,"administration_panel",None) is not None:
            self.administration_panel.clear_scope()
            self.tabs.setTabVisible(self.tabs.indexOf(self.administration_panel),False)
        if not self._shared_sources:return
        for source in self._shared_sources.values():source.clear()
        self._shared_sources={};self._shared_tickets={}
        if "dashboard-summary" in self._shared_pages:self.dashboard_tab.clear_server_dashboard_view()
        if "company-profile" in self._shared_pages:self.firma_tab.clear_server_company_view()
        if "company-users" in self._shared_pages:self.benutzer_panel.clear_server_user_view()
        if "products" in self._shared_pages:self.artikelverwaltung_tab.clear_server_product_view()
        if "suppliers" in self._shared_pages:self.wws_tab.panel_lieferanten.clear_server_scope()
        if "order-drafts" in self._shared_pages:
            for view in (self.uebersicht_tab,self.beleg_dokumente_tab):
                view.e_search.clear();view.refresh();view.setEnabled(False)
            self.tabs.setTabLabel(self.tabs.indexOf(self.uebersicht_tab),"Aufträge")
            self.tabs.setTabVisible(self.tabs.indexOf(self.beleg_dokumente_tab),False)
        if getattr(self,"wws_tab",None) is not None:
            self.wws_tab.e_search.clear();self.wws_tab.loc_suche.clear();self.wws_tab.refresh_server_inventory()
        self._customer_source=None;self._customer_ticket=None;self._shared_saved_number=None;self._shared_confirmation_receipt=None
        page=self._shared_page
        if page is not None:
            page.detail_edit_mode.set_editing(False)
            page.detail_edit_mode.original.clear()
            page._source_read_only=True
            dialog=page.detail_manager.dialog
            if dialog is not None:dialog.reject()
            page._panel_zu()
            page.tree.blockSignals(True);page.tree.clear();page.tree.blockSignals(False)
            from PySide6.QtCore import QSignalBlocker
            for widget in page.findChildren(QLineEdit)+page.findChildren(QPlainTextEdit):
                with QSignalBlocker(widget):widget.clear()
            page._original_nr=None;page._original_name=None;page._loaded_version=None;page._server_form_baseline=None
            page._notiz_eintraege=[];page.notiz_historie.clear()
            page._logo_pfad="";page._mandat_datei=None;page._archivstatus=False
            page._kunden_suchtexte=None;page._kunden_such_snapshot=None
            page.datei_liste.clear();page.kontakt_liste.clear();page.vorgaenge_tabelle.clear()
            page._logo_anzeigen();page.lbl_mandat.setText("(keine Datei)")
            page._firmen_filter_fuellen();page._unternehmen_felder_fuellen()
            page.setEnabled(False)

    def _dispose_shared(self):
        self._clear_shared_rows()
        # Keep the original application shell alive through lock/logout. All
        # scoped customer state is cleared above. Recreating Qt detail forms
        # during a queued shell event risks deleted C++ widget callbacks.
        if self.tabs is not None:
            self.tabs.company_pick.blockSignals(True);self.tabs.company_pick.clear();self.tabs.company_pick.blockSignals(False)
            self.tabs.set_user("", "");self.tabs.hide()

    def _select_company(self):
        if self._busy or not self.session or self._modal_depth or self._inventory_pending is not None:return
        scope=self.company.currentData()
        if not scope:
            # The placeholder cannot clear a signed server scope. Restore the
            # actual selection in place, keeping active cursors/jobs intact.
            current=(self.session.tenant_id,self.session.company_id)
            for i in range(1,self.company.count()):
                if tuple(self.company.itemData(i) or ())==current:
                    self.company.setCurrentIndex(i)
                    break
            return
        if tuple(scope)==(self.session.tenant_id,self.session.company_id):return
        self._reset_rows();self.resource.clear();self._resource=None
        # The old bearer session is about to rotate. Discard its cursor and
        # all in-flight results before starting the new scope request.
        self._generation+=1
        self._stop_live_scope()
        session=self.session
        self.status.setText("Unternehmen wird gewechselt …")
        def select():
            try:return self.client.select(session,*scope)
            except ServerError as exc:
                # The server may have rotated the previous token. Force re-login
                # on uncertain selection rather than showing the old company.
                raise ServerError("Unternehmenswechsel nicht bestätigt. Bitte erneut anmelden.",401) from exc
        self._submit(select,self._authenticated)

    def _switch_resource(self):
        if not self.session or self._busy:return
        self._resource=self.resource.currentData();self._reset_rows()
        # Entering any other resource always fetches it afresh; no old
        # deferred indicator from a nonvisible list is needed.
        self._pending_refresh.intersection_update({self._resource})
        if self._resource:self._load_rows()

    def _load_rows(self,*,live=False,after=None):
        if not self.session or self._busy or not self._resource or self._modal_depth:return
        session,resource=self.session,self._resource
        # New events received after this request starts remain queued. This
        # avoids losing a notification that races an earlier list snapshot.
        self._pending_refresh.discard(resource)
        if not live:self.status.setText("Stammdaten werden geladen …")
        def failed(error):
            self._pending_refresh.add(resource)
            self._live_failed(error)
        if resource=="inventory-reports":
            from services.server_inventory_reports import fetch
            reports=self._shared_sources[resource]
            revision,period=reports.request()
            load=lambda:(revision,fetch(self.client,session,period))
        elif resource=="inventory-journal":
            from services.server_inventory_journal import fetch
            journal=self._shared_sources[resource]
            revision,query=journal.request()
            if query is None:return
            load=lambda:(revision,fetch(self.client,session,query))
        elif resource=="inventory":
            load=lambda:(self.client.inventory_list(session,"sites"),self.client.inventory_list(session,"balances"),self.client.list(session,"products"))
        elif resource=="dashboard-summary":
            recent=self._shared_sources[resource].recent_enabled
            stock=self._shared_sources[resource].stock_enabled
            load=lambda:self.client.dashboard_summary(session,recent=recent,stock_warnings=True) if stock else self.client.dashboard_summary(session,recent=recent)
        elif resource=="company-profile":load=lambda:self.client.company_profile(session)
        elif resource=="company-users":load=lambda:self.client.company_users(session)
        elif resource=="suppliers" and self._shared_ui and "supplier_references" in self.client.features:
            from services.server_supplier_references import fetch as references
            load=lambda:(*self.client.list(session,resource),references(self.client,session))
        elif resource=="customers" and self._shared_ui and "customer_properties" in self.client.features:
            from services.server_customer_properties import load as properties
            load=lambda:(*self.client.list(session,resource),properties(self.client,session))
        elif resource=="order-drafts" and self._shared_ui and (self._shared_sources[resource].allow_contracts or self._shared_sources[resource].allow_travel or self._shared_sources[resource].allow_creditor):
            def load():
                from services.server_contract_drafts import ContractDraftsClient
                rows,truncated=self.client.order_overview(session) if self.client.internal_order_read_allowed(session) else self.client.list(session,resource)
                from services.server_travel_drafts import TravelDraftsClient
                contracts=ContractDraftsClient(self.client,session).list() if self._shared_sources[resource].allow_contracts else []
                travel=TravelDraftsClient(self.client,session).list() if self._shared_sources[resource].allow_travel else []
                from services.server_creditor_invoice_drafts import CreditorInvoiceDraftsClient
                creditor=CreditorInvoiceDraftsClient(self.client,session).list() if self._shared_sources[resource].allow_creditor else []
                from services.server_travel_contract_drafts import TravelContractDraftsClient
                linked=TravelContractDraftsClient(self.client,session).list() if self._shared_sources[resource].allow_travel_contracts else []
                from services.server_travel_contract_invoices import TravelContractInvoicesClient
                linked_invoices=TravelContractInvoicesClient(self.client,session).list() if self._shared_sources[resource].allow_travel_contract_invoices else []
                return rows+[{k:r[k] for k in ("id","revision","data")} for r in contracts+travel+creditor+linked+linked_invoices],truncated
        elif resource=="order-drafts" and self._shared_ui and self.client.internal_order_read_allowed(session):
            load=lambda:self.client.order_overview(session)
        else:load=lambda:self.client.list(session,resource)
        if resource=="order-drafts" and self._shared_ui and self._shared_sources[resource].allow_rehearsal:
            original_load=load
            def load():
                from services.server_invoice_issuance_rehearsal import InvoiceRehearsal
                return (*original_load(),InvoiceRehearsal(self.client,session).index())
        clarification_source=self._shared_sources.get(resource) if resource=="order-drafts" and self._shared_ui else None
        clarification_enabled=bool(clarification_source and clarification_source.allow_clarifications)
        if clarification_enabled:
            if clarification_source.clear_clarification_summaries():
                self.uebersicht_tab.refresh();self.beleg_dokumente_tab.refresh()
            base_load=load
            def load():
                from services.server_travel_clarifications import SharedTravelClarifications
                base=base_load()
                plans=[{k:r[k] for k in ('id','revision')} for r in base[0] if r['data']['status']=='travel_draft']
                try:summaries=SharedTravelClarifications(self.client,session).summaries(plans)
                except (ServerError,ValueError,TypeError,KeyError):summaries=None
                return base,summaries
        def received(result):
            if clarification_enabled:
                if session is not self.session or clarification_source is not self._shared_sources.get(resource):return
                result,summaries=result
            else:summaries=None
            accepted=self._received(result,live=live,resource=resource,clarification_summaries=summaries)
            if accepted and after is not None and session is self.session and resource==self._resource:
                after()
        if resource=="inventory-reports":
            def reports_failed(error):
                current=self._shared_sources.get(resource)
                if current is reports and current.request()[0]==revision:
                    self.wws_tab._reports_unavailable("Zentrale Berichte konnten nicht geladen werden")
                elif current is reports:self.wws_tab._reports_timer.start()
                self._live_failed(error)
            self._submit(load,received,on_error=reports_failed)
        elif resource=="inventory-journal":
            def journal_failed(error):
                current=self._shared_sources.get(resource)
                if current is journal and current.request()[0]==revision:
                    self.wws_tab.t_journal.clear()
                    self.wws_tab.lbl_journal_anteile.setText("Serverjournal konnte nicht geladen werden")
                else:
                    if current is journal and current.request()[1] is not None:self.wws_tab._journal_timer.start()
                self._live_failed(error)
            self._submit(load,received,on_error=journal_failed)
        elif resource=="dashboard-summary" and stock:
            dashboard_source=self._shared_sources[resource]
            def discard_dashboard_warnings():
                if session is self.session and dashboard_source is self._shared_sources.get(resource):
                    dashboard_source.discard_stock_warnings()
                    self.dashboard_tab.refresh()
            def dashboard_received(result):
                try:received(result)
                except Exception:
                    discard_dashboard_warnings()
                    raise
            def dashboard_failed(error):
                discard_dashboard_warnings()
                if live:failed(error)
                else:self.status.setText("Dashboard konnte nicht aktualisiert werden.")
            self._submit(load,dashboard_received,on_error=dashboard_failed)
        else:
            self._submit(load,received,on_error=failed if live else None)

    def _received(self,result,*,live=False,resource=None,clarification_summaries=None):
        resource=resource or self._resource
        if resource!=self._resource:return
        if self._shared_ui:
            source=self._shared_sources.get(resource)
            if resource=="inventory-reports":
                if source is None:return
                revision,payload=result
                if not source.receive(self._shared_tickets.get(resource),revision,payload):
                    if source.authorized:self.wws_tab._reports_timer.start()
                    return
                self.wws_tab.render_server_reports();self._rows=[]
                self.status.setText("Zentrale WWS-Berichte | Lesemodus")
                return True
            if resource=="inventory-journal":
                if source is None:return
                revision,payload=result
                if not source.receive(self._shared_tickets.get(resource),revision,payload):
                    if source.authorized and source.request()[1] is not None:self.wws_tab._journal_timer.start()
                    return
                self.wws_tab.render_server_journal();self._rows=[]
                self.status.setText("Zentrales Lagerjournal | Lesemodus" + (" | Anzeige begrenzt" if source.truncated else ""))
                return True
            if source is None:return
            if resource=="order-drafts":
                if not source.receive(self._shared_tickets.get(resource),result,clarification_summaries=clarification_summaries):return
            elif not source.receive(self._shared_tickets.get(resource),result):return
            if resource=="inventory":
                self.wws_tab.refresh_server_inventory();self._rows=[]
                self.status.setText(f"{len(source.balances())} Lagerbestände, {len(source.sites())} Lagerorte | Lesemodus; manuell aktualisieren")
                return
            page=self._active_order_view() if resource=="order-drafts" else self._shared_pages.get(resource)
            if resource=="customers" and page is not None:page.refresh_server_properties()
            if resource=="order-drafts":
                for sibling in (self.uebersicht_tab,self.beleg_dokumente_tab):
                    if sibling is not page:sibling.refresh()
            if resource=="dashboard-summary":
                page.refresh();self._rows=[];self.status.setText("Zentrale Unternehmenszahlen | Lesemodus")
                if live:self._sync_label()
                return
            if resource in ("company-profile","company-users"):
                page.refresh();self._rows=[]
                if self._shared_saved_number and self._shared_saved_number[0]==resource:self._shared_saved_number=None
                self.status.setText("Firmenprofil geladen." if resource=="company-profile" else f"{len(source.users())} Benutzer | Lesemodus" + (" | Liste begrenzt" if source.truncated else ""))
                return
            if page is not None:
                saved=self._shared_saved_number
                if saved and saved[0]==resource:
                    nr=saved[1]
                    if resource=="order-drafts":self._select_server_order_record(nr)
                    elif resource=="products":page.select_server_product(nr)
                    elif resource=="suppliers":page.acknowledge_server_save(nr)
                    elif resource=="customers":
                        page.refresh()
                        for i in range(page.tree.topLevelItemCount()):
                            item=page.tree.topLevelItem(i)
                            if item.text(0)==nr:
                                page.tree.setCurrentItem(item);page.load_selected();break
                        else:
                            page._panel_zu();page.detail_edit_mode.reset(bearbeitbar=False)
                    self._shared_saved_number=None
                else:page.refresh()
        self._rows=result[0]
        if not self._shared_ui:self._show_rows()
        if live:
            self._sync_label()
            return
        if self._pending_write:
            self.status.setText("Änderung weiterhin nicht bestätigt. Nur dieselbe Änderung kann erneut übertragen werden.")
        else:
            self.status.setText(f"{len(self._rows)} Datensätze"+(" · Anzeige begrenzt, weitere Datensätze auf dem Server." if result[1] else ""))

        if self._shared_ui:
            source=self._shared_sources.get(resource)
            self.status.setText(self.status.text()+" | "+NAMES.get(resource,resource)+": gemeinsame Oberfläche ("+("Bearbeiten" if source is not None and not source.read_only else "Lesemodus")+")")
            if resource=="order-drafts" and self._shared_confirmation_receipt:
                self.status.setText((self._shared_confirmation_receipt if self._shared_confirmation_receipt.startswith(("Bestellbestätigung archiviert:","Nicht zahlbarer Ausstellungstest archiviert:")) else "Intern bestätigt: "+self._shared_confirmation_receipt)+" | Keine externe Ausstellung.")
                self._shared_confirmation_receipt=None
        return True

    def _show_rows(self):
        previous=self.table.item(self.table.currentRow(),0)
        selected_id=previous.data(Qt.UserRole) if previous is not None else None
        self.table.clearContents();self.table.setRowCount(0)
        if not self._resource:return
        draft=self._resource=="order-drafts"
        term=self.search.text().casefold(); number=FIELDS[self._resource][0][0] if not draft else None
        self.table.setHorizontalHeaderLabels(["Kundennummer","Kunde","Brutto · Entwurf","Revision"] if draft else ["Nummer","Name","Ort / Artikelgruppe","Revision"])
        self.table.setSortingEnabled(False)
        for record in self._rows:
            if not isinstance(record,dict) or not isinstance(record.get("data"),dict):continue
            data=record["data"]
            if draft:
                customer=data.get("customer_snapshot") or {};totals=data.get("totals") or {}
                text=[str(customer.get("kundennr","")),str(customer.get("name","")),fmt_eur(totals["gross"]) if "gross" in totals else "–",str(record.get("revision",""))]
            else:
                text=[str(data.get(number,"")),str(data.get("name","")),str(data.get("ort",data.get("warengruppe",""))),str(record.get("revision",""))]
            if term and term not in " ".join(text[:3]).casefold():continue
            row=self.table.rowCount();self.table.insertRow(row)
            for column,value in enumerate(text):
                cell=QTableWidgetItem(value)
                if column==0:cell.setData(Qt.UserRole,record["id"])
                self.table.setItem(row,column,cell)
        self.table.setSortingEnabled(True)
        if selected_id is not None:
            for row in range(self.table.rowCount()):
                if self.table.item(row,0).data(Qt.UserRole)==selected_id:
                    self.table.selectRow(row)
                    break
        self._update_controls()

    def _open_inventory(self):
        if not self.inventory.isEnabled():return
        from ui.server_inventory import ServerInventoryDialog
        generation=self._generation
        dialog=ServerInventoryDialog(self)
        self._inventory_dialog=dialog;self._inventory_pending=None
        self._modal_depth+=1;self._update_controls()
        try:
            dialog.refresh()
            dialog.exec()
        finally:
            unconfirmed=dialog.unconfirmed
            self._inventory_dialog=None;self._modal_depth-=1
            dialog.deleteLater()
        if generation==self._generation and self.session is not None:
            if unconfirmed:
                self.status.setText("Lagerbuchung nicht bestätigt. Lagerpilot erneut öffnen und denselben Vorgang prüfen.")
            self._update_controls();self._drain_live_refresh()

    def _open_attachments(self):
        if not self.attachments.isEnabled():return
        item=self.table.item(self.table.currentRow(),0)
        if item is None:return
        self._show_attachment_dialog(item.data(Qt.UserRole))

    def _show_attachment_dialog(self,ident,*,confirmed_revision=None,read_only=False,creditor_selection=None):
        from ui.server_attachments import ServerAttachmentsDialog
        generation=self._generation
        dialog=ServerAttachmentsDialog(self,ident,confirmed_revision=confirmed_revision,read_only=read_only,creditor_selection=creditor_selection)
        self._attachment_dialog=dialog
        self._modal_depth+=1
        self._update_controls()
        try:
            dialog.refresh()
            dialog.exec()
        finally:
            changed=dialog.changed;unconfirmed=dialog.unconfirmed
            self._attachment_dialog=None
            self._modal_depth-=1
            dialog.deleteLater()
        if generation==self._generation and self.session is not None:
            if changed or unconfirmed:
                self._pending_refresh.add("order-drafts")
            if unconfirmed:
                self.status.setText("Anlage war nicht bestätigt. Vor einer neuen Anlage zuerst Serverbestand prüfen.")
            self._update_controls()
            self._drain_live_refresh()


    def _create(self):
        if not self.create.isEnabled():return
        self._record_dialog({},str(uuid4()),None)

    def _edit(self):
        if not self.edit.isEnabled():return
        item=self.table.item(self.table.currentRow(),0)
        if not item:return
        ident=item.data(Qt.UserRole);session,resource=self.session,self._resource
        self._submit(lambda:self.client.get(session,resource,ident),
                     lambda record:self._record_dialog(record["data"],record["id"],record["revision"]))

    def _record_dialog(self,data,ident,revision):
        session,resource,generation=self.session,self._resource,self._generation
        if not session or not session.allowed(resource,"write") or session.expired:return
        if resource=="order-drafts":
            if self._shared_ui and not self._shared_can_order():return
            self.status.setText("Zulässige Kunden und Artikel werden geladen …")
            def catalogs():
                customers,more_c=self.client.list(session,"customers")
                products,more_p=self.client.list(session,"products")
                if more_c or more_p:raise ServerError("Zu viele Stammdaten für den Pilotpicker; keine unvollständige Auswahl.")
                return customers,products
            self._submit(catalogs,lambda catalog:self._draft_dialog(data,ident,revision,catalog,session,generation))
            return
        dialog=_RecordDialog(resource,data,self)
        self._modal_depth+=1
        try:
            accepted=dialog.exec()==QDialog.Accepted
            values=dict(dialog.data) if accepted else {}
        finally:
            self._modal_depth-=1
            dialog.deleteLater()
        if not accepted or generation!=self._generation or session is not self.session or session.expired:
            self._drain_live_refresh()
            return
        self._pending_write={"resource":resource,"ident":ident,"data":values,
                             "revision":revision,"key":str(uuid4()),"in_flight":False}
        self._send_pending()
    
    def _draft_dialog(self,data,ident,revision,catalog,session,generation):
        if generation!=self._generation or session is not self.session or session.expired or self._resource!="order-drafts":return
        if self._shared_ui and not self._shared_can_order():return
        from application.order_draft_data_source import ServerDraftEditorContext
        try:
            context=ServerDraftEditorContext(session,ident,revision,data,*catalog,allow_line_kind="order_line_kind" in self.client.features,allow_contract_switch=revision is None and self._shared_ui and self._shared_can_contract(),allow_travel_switch=revision is None and self._shared_ui and self._shared_can_travel())
        except (ValueError,PermissionError) as exc:
            self.status.setText(str(exc));return
        dialog=_OrderDraftDialog(self,"Bestellung",parent=self,data_context="server",server_draft=context)
        self._draft_editor=dialog
        self._modal_depth+=1
        self._update_controls()
        try:
            accepted=dialog.exec()==QDialog.Accepted and dialog.result()==QDialog.Accepted
            values=dict(dialog.data) if accepted else {}
        finally:
            self._draft_editor=None
            self._modal_depth-=1
            dialog.force_close_server_draft()
            dialog.deleteLater()
        if not accepted or generation!=self._generation or session is not self.session or session.expired:
            self._update_controls();self._drain_live_refresh();return
        if values=={"switch_travel":True}:
            from ui.server_travel_draft import open_dialog
            if self._shared_ui and self._shared_can_travel():open_dialog(self)
            return
        if values=={"switch_contract":True}:
            from ui.server_contract_draft import open_dialog
            if self._shared_ui and self._shared_can_contract():open_dialog(self)
            return
        try:
            if self._shared_ui:
                if not self._shared_can_order():raise PermissionError("Entwurf nicht mehr freigegeben.")
                source=self._shared_sources["order-drafts"]
                self._pending_write=source.prepare_save(context,values,session)
            else:self._pending_write=context.prepare_save(values)
        except (ValueError,PermissionError) as exc:
            self.status.setText(str(exc));self._update_controls();return
        self._send_pending()

    def _retry_write(self):
        if not self._pending_write or self._busy:return
        if QMessageBox.question(self,"Unbestätigte Änderung","Dieselbe Änderung mit derselben Vorgangs-ID erneut übertragen? Es wird kein neuer Datensatz angelegt.",
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            self._send_pending()

    def _send_pending(self):
        pending=self._pending_write
        session=self.session
        if not pending or not session:return
        pending["in_flight"]=True
        self.status.setText("Änderung wird an den Server übertragen …")
        if pending["resource"]=="supplier-reference":
            from services.server_supplier_references import save
            send=lambda:save(self.client,session,pending)
        elif pending["resource"]=="company-profile":
            send=lambda:self.client.put_company_profile(session,pending["data"],pending["revision"],pending["key"])
        elif pending["resource"]=="inventory-site-details":
            from services.server_inventory_site_details import save
            send=lambda:save(self.client,session,pending["ident"],pending["revision"],pending["data"],pending["key"])
        elif pending["resource"]=="creditor-invoice-draft":
            from services.server_creditor_invoice_drafts import CreditorInvoiceDraftsClient
            send=lambda:CreditorInvoiceDraftsClient(self.client,session).save(pending["ident"],pending["revision"],pending["data"],pending["key"])
        elif pending["resource"]=="travel-contract-invoice-draft":
            from services.server_travel_contract_invoices import TravelContractInvoicesClient
            send=lambda:TravelContractInvoicesClient(self.client,session).save(pending["ident"],pending["revision"],pending["data"],pending["key"],pending["source_contract_sha256"])
        elif pending["resource"]=="travel-contract-draft":
            from services.server_travel_contract_drafts import TravelContractDraftsClient
            send=lambda:TravelContractDraftsClient(self.client,session).create(pending["ident"],pending["source"],pending["key"],pending["plan_sha256"])
        elif pending["resource"]=="travel-draft":
            from services.server_travel_drafts import TravelDraftsClient
            send=lambda:TravelDraftsClient(self.client,session).save(pending["ident"],pending["revision"],pending["data"],pending["key"])
        elif pending["resource"]=="contract-draft":
            from services.server_contract_drafts import ContractDraftsClient
            send=lambda:ContractDraftsClient(self.client,session).save(pending["ident"],pending["revision"],pending["data"],pending["key"])
        elif pending["resource"]=="invoice-draft":
            send=lambda:self.client.create_invoice(session,pending["ident"],pending["data"],pending["key"]) if pending["revision"] is None else self.client.edit_invoice(session,pending["ident"],pending["revision"],pending["data"],pending["key"])
        elif pending["resource"]=="followup-draft":
            send=lambda:self.client.create_followup(session,pending["selected"],pending["kind"],pending["key"],details=pending["details"],**({"deposit_proposals":pending["deposit_proposals"]} if "deposit_proposals" in pending else {}))
        elif pending["resource"]=="followup-edit":
            send=lambda:self.client.edit_followup(session,pending["selected"],pending["details"],pending["key"],**({"deposit_proposals":pending["deposit_proposals"]} if "deposit_proposals" in pending else {}))
        elif pending["resource"]=="invoice-settlement-rehearsal":
            from services.server_invoice_settlement_rehearsal import SettlementRehearsal
            send=lambda:SettlementRehearsal(self.client,session).append(pending["selected"],pending["proof"],pending["command"],pending["key"])
        elif pending["resource"]=="invoice-rehearsal":
            from services.server_invoice_issuance_rehearsal import InvoiceRehearsal
            send=lambda:InvoiceRehearsal(self.client,session).create(pending["selected"],pending["evidence"],pending["key"])
        elif pending["resource"]=="confirmation-archive":
            from services.server_confirmation_archive import ConfirmationArchive
            send=lambda:ConfirmationArchive(self.client,session).create(pending["selected"],pending["preflight"],pending["key"])
        elif pending["resource"]=="order-confirmation":
            send=lambda:self.client.confirm_internal_order(session,pending["ident"],pending["revision"],pending["company_revision"],pending["key"])
        else:
            def send():
                result=self.client.put(session,pending["resource"],pending["ident"],pending["data"],pending["revision"],operation_key=pending["key"])
                if pending.get("customer_archive"):
                    data=result.get("data")
                    if (result.get("revision")!=pending["revision"]+1 or result.get("deleted") is not False or type(data) is not dict
                            or any(data.get(k)!=v for k,v in pending["data"].items()) or data.get("archiviert") is not pending["data"]["archiviert"]):
                        raise ServerError("Kundenstatus nicht eindeutig bestätigt.",uncertain=True)
                if pending["resource"]=="order-drafts" and (result.get("revision")!=(pending["revision"] or 0)+1
                        or not isinstance(result.get("data"),dict) or result["data"].get("status")!="draft"):
                    raise ServerError("Entwurfsänderung nicht eindeutig bestätigt.",uncertain=True)
                return result
        self._submit(send,self._write_confirmed)

    def _write_confirmed(self,result):
        pending=self._pending_write;self._pending_write=None
        if pending and pending["resource"]=="invoice-settlement-rehearsal":
            from ui.server_invoice_settlement_rehearsal import money
            self.status.setText("Nur TESTINV-Ausgleich gespeichert: "+money(result["paid_cents"])+" | Testrest: "+money(result["remaining_cents"])+" | Keine Zahlung oder Buchung.")
            return
        if pending and pending["resource"]=="supplier-reference":
            self.wws_tab.panel_lieferanten.edit_mode.reset(bearbeitbar=False)
            self._load_rows()
            return
        if pending and pending["resource"]=="inventory-site-details":
            from wws.server_site_details_binding import render,context
            ctx=context(self.wws_tab)
            if ctx is not None and ctx[2]==pending["ident"] and render(self.wws_tab,ctx,result):self.status.setText("Lagerortdetails gespeichert.")
            return
        if self._shared_ui and isinstance(result,dict) and pending:
            resource=pending["resource"]
            number=result.get("data",{}).get({"customers":"kundennr","products":"artikelnr","suppliers":"lieferantennr"}.get(resource))
            if resource=="company-profile":number=result.get("profile_name")
            if resource in ("followup-draft","followup-edit","invoice-draft","contract-draft","travel-draft","creditor-invoice-draft","travel-contract-draft","travel-contract-invoice-draft"):resource="order-drafts";number=result.get("id")
            if resource=="order-drafts":number=result.get("id")
            if resource=="order-confirmation":
                resource="order-drafts";number=result.get("id")
                self._shared_confirmation_receipt=result.get("number")
            if resource=="invoice-rehearsal":
                resource="order-drafts";number=result.get("id")
                self._shared_confirmation_receipt="Nicht zahlbarer Ausstellungstest archiviert: "+result.get("number", "")
            if resource=="confirmation-archive":
                resource="order-drafts";number=result.get("id")
                self._shared_confirmation_receipt="Bestellbestätigung archiviert: "+result.get("number", "")
            if number:self._shared_saved_number=(resource,number)
        self._load_rows()

    def _stop_live_scope(self):
        bell=getattr(self,'_travel_clarification_bell',None)
        if bell is not None:bell.stop();self._travel_clarification_bell=None
        self.poll_timer.stop()
        self._event_job=None;self._event_cursors={};self._pending_refresh.clear()
        self._last_sync=None;self._sync_offline=False
        self.sync_status.setText("Live-Abgleich: kein aktiver Unternehmenskontext")

    def _start_live_scope(self):
        self._stop_live_scope()
        if not self.session or not self.session.company_id:return
        from services.server_travel_clarifications import allowed as clarification_allowed
        order_source=self._shared_sources.get('order-drafts') if self._shared_ui else None
        if self.tabs is not None and order_source is not None and order_source.allow_clarifications and clarification_allowed(self.client,self.session,shared=True):
            from ui.server_travel_clarification_bell import SharedClarificationBell
            self._travel_clarification_bell=SharedClarificationBell(self)
            self._travel_clarification_bell.bind(self.tabs.ticket_bell)
            self.poll_timer.start()
            self._travel_clarification_bell.poll()
        feeds=self.client.event_feeds(self.session)
        if not feeds:
            self.sync_status.setText("Live-Abgleich nicht verfügbar · manuell aktualisieren")
            return
        self._event_cursors={feed:0 for feed in feeds}
        self.sync_status.setText("Live-Abgleich wird gestartet …")
        self.poll_timer.start()

    def _poll_events(self):
        bell=getattr(self,'_travel_clarification_bell',None)
        if bell is not None:bell.poll()
        session=self.session
        if not session or session.expired or not session.company_id or not self._event_cursors or self._busy or self._event_job is not None:
            return
        cursors=dict(self._event_cursors)
        self._event_job=self._submit(lambda:self.client.poll_events(session,cursors),self._live_result,
                                      foreground=False,on_error=self._live_failed)

    def _sync_label(self,*,backlog=False):
        if self._last_sync is None:
            stamp="noch kein erfolgreicher Abgleich"
        else:stamp="letzter Abgleich "+self._last_sync.strftime("%H:%M:%S")
        if self._sync_offline:
            label="Live-Abgleich offline / gestört · "+stamp+" · manuell aktualisieren möglich"
        else:
            label="Live-Abgleich aktiv · "+stamp
            if backlog:label+=" · weitere Ereignisse werden nachgeladen"
            if self._pending_refresh:label+=" · Änderungen warten auf Anzeige"
        self.sync_status.setText(label)

    def _live_failed(self,error):
        self._event_job=None
        self._sync_offline=True
        self._sync_label()

    def _live_result(self,result):
        self._event_job=None
        cursors,events,backlog=result
        self._event_cursors=cursors
        self._last_sync=datetime.now();self._sync_offline=False
        # A visible record whose revision already matches the event was
        # loaded by manual refresh or our own successful write.
        revisions={str(r.get("id")):r.get("revision",0) for r in self._rows
                   if isinstance(r,dict) and type(r.get("revision")) is int}
        for resource,ident,revision in events:
            if self._resource=="suppliers" and resource=="customers" and "supplier_references" in self.client.features:
                self._pending_refresh.add("suppliers")
            if self._resource=="dashboard-summary" and resource in ("customers","products","suppliers","order-drafts"):
                self._pending_refresh.add("dashboard-summary")
            if resource==self._resource and revisions.get(ident,0)<revision:
                self._pending_refresh.add(resource)
        self._sync_label(backlog=backlog)

    def _drain_live_refresh(self):
        if not self.session or self._busy or self._modal_depth or self._pending_write or self._event_job is not None:
            return
        if self._shared_ui and self._shared_dirty():return
        if self._resource in self._pending_refresh:
            self._load_rows(live=True)


    def _check_expiry(self):
        if self.session and self.session.expired:
            self._clear("Sitzung abgelaufen. Bitte erneut anmelden.")

    def _clear(self,message,*,remote=True):
        purchase=getattr(getattr(self,"wws_tab",None),"_server_purchase_dialog",None)
        if purchase is not None:purchase.force_close()
        old=self.session
        bulk_unconfirmed=bool(getattr(getattr(self,"wws_tab",None),"_server_bulk_pending",None))
        custom=getattr(getattr(self,"wws_tab",None),"_server_custom_reports",None)
        if custom is not None and custom.pending:message+=" Eine Report-Aenderung war nicht bestaetigt. Bitte zentralen Reportbestand pruefen."
        if bulk_unconfirmed:message+=" Eine frühere Massenaktion war nicht bestätigt. Bitte Serverbestand prüfen."
        if self._inventory_pending is not None or (self._inventory_dialog is not None and self._inventory_dialog.unconfirmed):
            self._inventory_reconcile_required=True
        if (self._pending_write or (self._attachment_dialog is not None and self._attachment_dialog.unconfirmed)
                or self._inventory_pending is not None or (self._inventory_dialog is not None and self._inventory_dialog.unconfirmed)):
            message+=" Eine frühere Änderung war nicht bestätigt; Serverbestand vor neuer Anlage prüfen."
        self._pending_write=None;self._inventory_pending=None;self.session=None;self._generation+=1;self._busy=False
        search_modal=getattr(self,"_global_search_modal",None)
        if search_modal is not None:
            dialog,tree=search_modal
            tree.clear();dialog.setWindowTitle("Globale Suche");dialog.reject()
        self._stop_live_scope()
        self._health_job=None;self.login_sync.setText("Abgleich: nicht angemeldet")
        self.username.clear();self.password.clear();self._resource=None;self._reset_rows()
        self.company.clear();self.resource.clear()
        if self._shared_ui:self._dispose_shared()
        self.status.setText(message);self._update_controls()
        if not self._closing:QTimer.singleShot(0,self._test)
        # Clear any open editing/attachment dialog on lock/expiry; they contain private data.
        if self._attachment_dialog is not None:
            self._attachment_dialog.force_close()
        if self._inventory_dialog is not None:
            self._inventory_dialog.force_close()
        if self._sender_accounts_dialog is not None:
            self._sender_accounts_dialog.force_close()
        if self._archive_mail_dialog is not None:
            self._archive_mail_dialog.force_close()
        if self._draft_editor is not None:
            self._draft_editor.force_close_server_draft()
        if self._draft_preview_dialog is not None:
            self._draft_preview_dialog.force_close()
        if self._order_confirm_dialog is not None:
            self._order_confirm_dialog.setText("");self._order_confirm_dialog.reject()
        for kind in (_RecordDialog,):
            for child in self.findChildren(kind):
                child.reject()
                child.data.clear()
                for edit in child.findChildren(QLineEdit) + child.findChildren(QPlainTextEdit):
                    edit.clear()
                for combo in child.findChildren(QComboBox):
                    combo.clear()
        if old is not None and remote:
            self._submit(lambda:self.client.logout(old),lambda _:None,foreground=False)

    def _local_mode(self):
        if self.local_restart is None:return
        if self._busy or self._modal_depth or self._pending_write is not None or self._inventory_pending is not None:
            self.status.setText("Laufende Serveränderung zuerst abschließen.");return
        if self.session and self._shared_ui and not self._shared_navigation_allowed():return
        if self.session and QMessageBox.question(self,"Betriebsart wechseln","Server-Sitzung beenden und lokale Datenquelle öffnen?",
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        try:self.local_restart()
        except (OSError,ValueError,RuntimeError):
            self.status.setText("Wechsel zur lokalen Datenquelle fehlgeschlagen.");return
        self.close()

    def closeEvent(self,event):
        if not self._closing:
            self._closing=True
            self.health_timer.stop()
            self._clear("Servermodus beendet.")
        super().closeEvent(event)

