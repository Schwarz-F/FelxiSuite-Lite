"""Integrierte Mailarbeitsfläche im nativen Sortware-Stil."""
from __future__ import annotations
import base64
import html
import re
import threading
from contextlib import contextmanager
from collections import deque
from datetime import datetime, timezone
from email.utils import getaddresses
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QEvent, QUrl, QSize, QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QShortcut,QKeySequence,QDesktopServices,QFont,QTextDocument,QTextOption,QImageReader,QPalette
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QFrame,QSplitter,
    QTreeWidget,QTreeWidgetItem,QTreeWidgetItemIterator,QHeaderView,QLineEdit,QComboBox,QLabel,QPlainTextEdit,
    QListWidget,QPushButton,QDialog,QDialogButtonBox,QInputDialog,QMessageBox,QFileDialog,
    QCheckBox,QSpinBox,QMenu,QAbstractItemView,QTextBrowser,QStackedWidget,QSizePolicy)
from shiboken6 import isValid
from services import aerion_mail as mail
from services import aerion_local as local
from ui import aerion_company_view as company_view
from ui.aerion_composer import AerionComposer, run_job
from ui.sizing import fit_to_screen
from ui.shell import svg_icon,ICON_AKZENT
from ui.ribbon import ICONS
from ui.compact_commands import CompactCommandRibbon
from ui.aerion_layout import InlineFullRibbon,MailCardDelegate,FolderBadgeDelegate,CARD,BADGE,identity_color,mail_icon_button as icon_button

ROLE=Qt.ItemDataRole.UserRole
FOLDER_NAMES={"inbox":"Posteingang","sent":"Gesendet","drafts":"Entwürfe","trash":"Papierkorb",
              "spam":"Spam","archive":"Archiv","all":"Alle Nachrichten","starred":"Markiert"}
FOLDER_ICONS={"inbox":"mail","sent":"send","drafts":"edit","trash":"trash","spam":"archive","archive":"archive","starred":"star"}


class SafeMailPreview(QTextBrowser):
    """Qt darf aus Mail-HTML keine externe Ressource laden."""
    def __init__(self,parent=None):
        super().__init__(parent)
        self._images={}
        self._image_generation=0
        self.setObjectName("aerionMessageBody")
        self.setOpenLinks(False);self.setOpenExternalLinks(False)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def loadResource(self,typ,name):
        if typ==QTextDocument.ImageResource:
            return self._images.get(name.toString())
        return None

    def _reset_document(self):
        # Keep QTextBrowser's owned document alive. Replacing it during
        # nested native selection/paint callbacks can invalidate Qt cursors.
        self._images={}
        self._image_generation+=1
        doc=self.document()
        doc.clear()
        doc.setDefaultStyleSheet("")
        doc.setDocumentMargin(14)
        doc.setDefaultFont(self.font())
        opt=doc.defaultTextOption();opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(opt)

    def clear(self):
        self._reset_document()
        self.setStyleSheet("QTextBrowser#aerionMessageBody { background: transparent; border: 0; }")

    def render_mail(self,message,formatted):
        self._reset_document()
        if formatted and message.get("html"):
            markup=message["html"]
            for name,part in message.get("inline_images",{}).items():
                buf=QBuffer();buf.setData(QByteArray(part["data"]));buf.open(QIODevice.ReadOnly)
                reader=QImageReader(buf);reader.setDecideFormatFromContent(True)
                size=reader.size()
                if not size.isValid() or size.width()*size.height()>8_000_000:continue
                if bytes(reader.format()).lower() not in (b"png",b"jpeg",b"jpg",b"gif",b"webp"):continue
                maxw=max(160,min(self.viewport().width()-36,640))
                if size.width()>maxw:reader.setScaledSize(size.scaled(maxw,1800,Qt.KeepAspectRatio))
                image=reader.read()
                if not image.isNull():
                    # Native document image caches can survive clear(). Use a
                    # new private resource identifier for every displayed mail.
                    private_name=f"mail-image:{self._image_generation}:{name.rsplit(':',1)[-1]}"
                    self._images[private_name]=image
                    markup=markup.replace('src="'+name+'"','src="'+private_name+'"')
            # Nachrichten sind eine Dokumentfläche: Absenderfarben bleiben auf Weiß lesbar.
            self.setStyleSheet("QTextBrowser#aerionMessageBody { background: white; color: #1e1e1e; border: 0; }")
            self.document().setDefaultStyleSheet("body { color: #1e1e1e; font-size: 13px; font-family: Segoe UI; } p { margin-bottom: 10px; } a { color: #217346; }")
            self.setHtml("<body>"+markup+"</body>")
        else:
            self.setStyleSheet("QTextBrowser#aerionMessageBody { background: transparent; border: 0; }")
            body=message.get("body") or ""
            cursor=self.textCursor()
            from PySide6.QtGui import QTextCharFormat
            pos=0
            for match in re.finditer(r"https?://[^\s<>]+",body):
                cursor.insertText(body[pos:match.start()],QTextCharFormat())
                url=QUrl(match.group())
                style=QTextCharFormat()
                if url.isValid() and url.host() and not url.userInfo():
                    style.setAnchor(True);style.setAnchorHref(match.group())
                    style.setForeground(self.palette().color(QPalette.Link));style.setFontUnderline(True)
                cursor.insertText(match.group(),style);pos=match.end()
            cursor.insertText(body[pos:],QTextCharFormat())
        self.verticalScrollBar().setValue(0)


class AccountDialog(QDialog):
    def __init__(self,parent,account=None):
        super().__init__(parent)
        self.account=account or {}
        self.setWindowTitle("Mailkonto bearbeiten" if account else "Mailkonto anlegen")
        fit_to_screen(self,600,625,min_w=500,min_h=470)
        layout=QVBoxLayout(self);form=QFormLayout();layout.addLayout(form)
        self.preset=QComboBox()
        for title in ("Eigene Server","GMX","Gmail","Outlook / Microsoft 365","iCloud"):
            self.preset.addItem(title)
        form.addRow("Anbieter:",self.preset)
        self.fields={}
        for key,label in (("name","Anzeigename"),("address","E-Mail-Adresse"),("username","IMAP-Benutzer"),
                          ("imap_host","IMAP-Server")):
            self._field(form,key,label)
        self._server(form,"imap",993,"tls")
        for key,label in (("smtp_host","SMTP-Server"),("smtp_username","SMTP-Benutzer")):
            self._field(form,key,label)
        self._server(form,"smtp",587,"starttls")
        self.auth=QComboBox();self.auth.addItem("Passwort / App-Passwort","password")
        self.auth.addItem("Vorhandener OAuth2-Zugriffstoken (keine Erneuerung)","oauth2")
        self.auth.addItem("Google OAuth2 (eigene Desktop-App)","oauth_google")
        self.auth.addItem("Microsoft OAuth2 (eigene Desktop-App)","oauth_microsoft")
        self.auth.setCurrentIndex(max(0,self.auth.findData("oauth_"+self.account["oauth_provider"] if self.account.get("oauth_provider") else self.account.get("auth","password"))))
        form.addRow("Anmeldung:",self.auth)
        self.password=QLineEdit();self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("Leer lassen: gespeicherten Wert behalten" if account else "Im OS-Schlüsselbund speichern")
        form.addRow("Zugangsdaten:",self.password)
        self.client_id=QLineEdit(self.account.get("oauth_client_id",""))
        self.client_id.setPlaceholderText("Client-ID der eigenen registrierten Desktop-Anwendung")
        form.addRow("OAuth-Client-ID:",self.client_id)
        def auth_changed():
            mode=self.auth.currentData();browser=mode in ("oauth_google","oauth_microsoft")
            form.setRowVisible(self.client_id,browser)
            form.setRowVisible(self.password,mode!="oauth_microsoft")
            self.password.setPlaceholderText("Google-Desktop-Client-Secret" if mode=="oauth_google" else "Leer lassen: gespeicherten Wert behalten" if account else "Im OS-Schlüsselbund speichern")
        self.auth.currentIndexChanged.connect(auth_changed);auth_changed()
        self.signature=QPlainTextEdit(self.account.get("signature",""));self.signature.setFixedHeight(64)
        form.addRow("Signatur:",self.signature)
        self.copy_sent=QCheckBox("Zusätzlich eine Kopie im Ordner Gesendet ablegen")
        self.copy_sent.setChecked(bool(self.account.get("copy_sent",False)))
        self.copy_sent.setToolTip("Nur aktivieren, wenn der Provider nicht selbst eine Kopie anlegt.")
        form.addRow("",self.copy_sent)
        self.preset.currentIndexChanged.connect(self._preset)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
    def _field(self,form,key,label):
        field=QLineEdit(str(self.account.get(key,"")));self.fields[key]=field;form.addRow(label+":",field)
    def _server(self,form,direction,port,security):
        row=QHBoxLayout();portfield=QSpinBox();portfield.setRange(1,65535)
        portfield.setValue(int(self.account.get(direction+"_port",port)))
        mode=QComboBox();mode.addItem("TLS","tls");mode.addItem("STARTTLS","starttls")
        mode.setCurrentIndex(max(0,mode.findData(self.account.get(direction+"_security",security))))
        self.fields[direction+"_port"]=portfield;self.fields[direction+"_security"]=mode
        row.addWidget(portfield);row.addWidget(mode,1);form.addRow("Port / Sicherheit:",row)
    def _preset(self,i):
        values={1:("imap.gmx.net","mail.gmx.net",587,"starttls"),
                2:("imap.gmail.com","smtp.gmail.com",465,"tls"),
                3:("outlook.office365.com","smtp.office365.com",587,"starttls"),
                4:("imap.mail.me.com","smtp.mail.me.com",587,"starttls")}.get(i)
        if not values:return
        host1,host2,port,sec=values
        self.fields["imap_host"].setText(host1);self.fields["smtp_host"].setText(host2)
        self.fields["imap_port"].setValue(993);self.fields["imap_security"].setCurrentIndex(0)
        self.fields["smtp_port"].setValue(port)
        self.fields["smtp_security"].setCurrentIndex(self.fields["smtp_security"].findData(sec))
        self.copy_sent.setChecked(i in (1,4))
    def values(self):
        values={key:w.value() if isinstance(w,QSpinBox) else w.currentData() if isinstance(w,QComboBox) else w.text() for key,w in self.fields.items()}
        mode=self.auth.currentData()
        values.update(auth="oauth2" if mode.startswith("oauth_") else mode,signature=self.signature.toPlainText(),copy_sent=self.copy_sent.isChecked())
        if mode.startswith("oauth_"):values.update(oauth_provider=mode[6:],oauth_client_id=self.client_id.text())
        return values


class MailStatus(QLabel):
    """Status geht in die vorhandene Programmleiste statt in einen Sidebar-Footer."""
    def __init__(self, owner):
        super().__init__(owner)
        self.owner=owner
        self.hide()

    def setText(self, text):
        super().setText(text)
        if self.owner.isVisible():
            central=getattr(self.owner.app,"status",None) if self.owner._source is not None else None
            if central is not None:central.setText(str(text))
            else:
                bar=getattr(self.owner.app,"statusBar",lambda:None)()
                if bar:bar.showMessage(str(text),10000)
        if hasattr(self.owner,"account_btn"):
            self.owner.account_btn.setToolTip("Konten, Ordner und Mailwege"+("\n"+str(text) if text else ""))


class AerionMailTab(QWidget):
    """Ordner, Posteingang/Threads, Nachricht, Composer und Fachvorgänge."""
    def __init__(self,owner,legacy,data_source=None):
        super().__init__(owner)
        self.owner,self.app,self.legacy=owner,owner.app,legacy
        self._source=data_source;self._server_detail=None;self._server_travel_projection=None;self._server_attachment_refs=[];self._server_attachment_busy=False
        self.ctx=None;self._generation=0;self._busy=False;self._busy_right=None
        self._actual_folder=None;self._actual_folder_title="Alle Posteingänge";self._category_items={}
        self._all_firms=False;self._entries={};self._customer_ref=None;self._record_ref=None;self._fach_nummer=''
        self._folders={};self._headers=[];self._sichtbare_headers=[];self._fach_texte={};self._message=None;self._reference=None
        self._loaded=False;self._composer=None
        self._ram_messages={};self._read_active=False;self._pending_read=None;self._read_serial=0
        self._list_serial=0;self._list_active=False;self._list_stop=threading.Event();self._seen_pending=set();self._seen_confirmed=set();self._seen_queue=deque();self._seen_active=False
        self._prefetch_active=False;self._folder_loading=set()
        self._stop=threading.Event();self._offline=False;self._pages={};self._search_key=None
        self._timer=QTimer(self);self._timer.timeout.connect(self._auto_refresh)
        self._background_busy=False;self._watermarks={};self._aux_dialog=None
        self._snippets={};self._counts={};self._newest_first=True;self._initial_split=True
        self._button_snapshot=None;self._row_index={};self._ribbon_config_signature=None
        if self._source is None:
            from settings import load_ui_state
            self._full_ribbon=bool(load_ui_state().get('mail_full_ribbon',False))
        else:self._full_ribbon=True
        # Direkt unter das durchgehende Ribbon: kein dekorativer Sammelrahmen
        # und kein zusätzliches Padding um die drei Mail-Spalten.
        outer=QVBoxLayout(self);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)
        self.split=QSplitter(Qt.Horizontal);self.split.setObjectName("mailWorkspaceSplit")
        self.split.setFrameShape(QFrame.NoFrame);self.split.setContentsMargins(0,0,0,0)
        self.split.setStyleSheet("QSplitter#mailWorkspaceSplit { border: none; background: transparent; padding: 0; margin: 0; }")
        self.split.setHandleWidth(1);self.split.setChildrenCollapsible(False)
        left=QFrame();left.setObjectName("subSidebar");left.setStyleSheet("QFrame#subSidebar { border: none; }");left.setMaximumWidth(270);left.setMinimumWidth(176)
        ll=QVBoxLayout(left);ll.setContentsMargins(3,3,3,3);ll.setSpacing(3)
        top=QHBoxLayout();top.setSpacing(3)
        # The global company selector already names the active company.
        # Retain this internal state label but never duplicate it in the sidebar.
        self.company_label=QLabel("Firma",self);self.company_label.setTextFormat(Qt.PlainText);self.company_label.hide()
        self.all_firms_btn=QPushButton("Alle");self.all_firms_btn.setProperty("pill",True);self.all_firms_btn.setCheckable(True)
        self.all_firms_btn.setFixedSize(62,28);self.all_firms_btn.setIconSize(QSize(14,14))
        self.all_firms_btn.setAccessibleName("Alle Firmen anzeigen");self.all_firms_btn.setToolTip("Konten aller verfügbaren Firmen anzeigen")
        self.all_firms_btn.clicked.connect(self._toggle_all_firms);top.addWidget(self.all_firms_btn);top.addStretch()
        self.account_btn=icon_button("sliders","Konten und Mailwege",self,self._accounts_menu)
        top.addWidget(self.account_btn);ll.addLayout(top)
        self.folders=QTreeWidget();self.folders.setHeaderHidden(True);self.folders.setRootIsDecorated(True)
        self.folders.setIndentation(12);self.folders.setItemDelegate(FolderBadgeDelegate(self.folders));self.folders.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.folders.header().setSectionResizeMode(QHeaderView.Stretch)
        self.folders.currentItemChanged.connect(self._folder_changed)
        self.folders.setContextMenuPolicy(Qt.CustomContextMenu)
        self.folders.customContextMenuRequested.connect(lambda _:self._accounts_menu())
        ll.addWidget(self.folders,1)
        self.split.addWidget(left)
        right=QWidget();rl=QVBoxLayout(right);rl.setContentsMargins(0,0,0,0);rl.setSpacing(2)
        self.ribbon_host=QStackedWidget(self);self.ribbon=CompactCommandRibbon(self.ribbon_host);self.full_ribbon=InlineFullRibbon(self.ribbon_host)
        self.ribbon_host.addWidget(self.ribbon);self.ribbon_host.addWidget(self.full_ribbon)
        bar=QHBoxLayout();bar.setContentsMargins(0,0,0,0);bar.setSpacing(3);bar.addWidget(self.ribbon_host,1)
        self.ribbon_toggle=QPushButton(self);self.ribbon_toggle.setObjectName("RibbonCollapse");self.ribbon_toggle.setFixedSize(26,26);self.ribbon_toggle.clicked.connect(self._toggle_ribbon);bar.addWidget(self.ribbon_toggle,0,Qt.AlignTop);outer.addLayout(bar);outer.addWidget(self.split,1)
        self._ribbon_actions={
           "mail.neu":self._compose_new,"mail.aktualisieren":self._refresh_messages,
           "mail.antwort":lambda:self._reply(False),"mail.antwort_all":lambda:self._reply(True),
           "mail.weiterleiten":self._forward,"mail.gelesen":lambda:self._flag("seen"),
           "mail.markieren":lambda:self._flag("flagged"),"mail.archiv":lambda:self._move_type("archive"),
           "mail.spam":lambda:self._move_type("spam"),"mail.verschieben":self._move_dialog,
           "mail.papierkorb":lambda:self._move_type("trash"),"mail.zuordnen":self._link_record,
           "mail.entwurf":self._edit_draft,
           "mail.als_anhang":self._mail_als_anhang, "mail.can_attach":self._mail_can_attach,
           "mail.copy":self._copy_dialog,"mail.delete_trash":self._delete_trash,
           "mail.contacts":lambda:self._local_records("contacts"),"mail.calendar":self._calendar_dialog,
           "mail.keys":self._crypto_dialog,"mail.sync":self._sync_offline,
           "mail.can_delete":lambda:self._can("akt_mail_verwalten") and not self._offline and bool(self._selected_rows()) and all(self._type(r)=="trash" for r in self._selected_rows()),
           "mail.can_settings":lambda:self._can("akt_mail_konten"),
           "mail.can_view":lambda:self._can("akt_mail_lesen"),
           "mail.can_keys":lambda:self._can("akt_mail_konten") and bool(self._account()),
           "mail.can_sync":lambda:self._can("akt_mail_lesen") and bool(self._account()) and local.prefs(self._entry(self._account()["id"]).scope)[0],
           "mail.can_new":lambda:self._can("akt_mail_senden") and bool(self._view_accounts()),
           "mail.can_read":lambda:self._can("tab_kommunikation" if self._business() else "akt_mail_lesen") and bool(self._folder()),
           "mail.can_reply":lambda:self._can("akt_mail_senden") and self._message is not None and (not self._message.get("encrypted") or self._message.get("decrypted")),
           "mail.can_mutate":lambda:self._can("akt_mail_verwalten") and bool(self._selected_rows()) and not self._offline,
           "mail.can_seen":lambda:self._can("akt_mail_verwalten") and bool(self._selected_rows()) and not self._offline,
           "mail.can_link":lambda:self._can_assign_record() and self._row() is not None,
           "mail.can_edit":lambda:self._can("akt_mail_senden") and self._message is not None and self._is_draft(),
        }
        if self._source is not None:
            # Same standard command set, but the read-only server pilot must
            # not invoke a local implementation even on programmatic dispatch.
            for k in self._ribbon_actions:
                self._ribbon_actions[k]=lambda *a,**kw:False
            self._ribbon_actions["mail.aktualisieren"]=self._refresh_messages
            self._ribbon_actions["mail.can_read"]=lambda:self._source.active() and not self._list_active and not self._seen_active and not getattr(self,"_server_move_busy",False) and not self.app._busy and bool(self._folder())
            from ui.aerion_server_binding import can_mark, toggle_seen
            self._ribbon_actions["mail.gelesen"]=lambda:toggle_seen(self)
            self._ribbon_actions["mail.can_seen"]=lambda:can_mark(self,self._selected_rows())
            from ui.server_mail_move_binding import can_move,move
            self._ribbon_actions["mail.verschieben"]=lambda:move(self)
            self._ribbon_actions["mail.papierkorb"]=lambda:move(self,"trash")
            self._ribbon_actions["mail.can_move"]=lambda:can_move(self)
            self._ribbon_actions["mail.can_trash"]=lambda:can_move(self,"trash")
            from ui.server_mail_association_binding import can_link,assign
            self._ribbon_actions["mail.zuordnen"]=lambda:assign(self)
            self._ribbon_actions["mail.can_link"]=lambda:can_link(self)
            from ui.server_mail_public_pdf import can_attach,attach
            self._ribbon_actions["mail.als_anhang"]=lambda:attach(self)
            self._ribbon_actions["mail.can_attach"]=lambda:can_attach(self)
            from ui.server_compose_binding import can_new,can_edit,open_composer
            self._ribbon_actions["mail.neu"]=lambda:open_composer(self)
            self._ribbon_actions["mail.can_new"]=lambda:can_new(self)
            self._ribbon_actions["mail.entwurf"]=lambda:open_composer(self,edit=True)
            self._ribbon_actions["mail.can_edit"]=lambda:can_edit(self)
        spec=[("Verfassen","plus","mail.neu","mail.can_new"),("Aktualisieren","refresh","mail.aktualisieren","mail.can_read"),
              ("Antworten","undo","mail.antwort","mail.can_reply"),("Allen antworten","mail","mail.antwort_all","mail.can_reply"),
              ("Weiterleiten","send","mail.weiterleiten","mail.can_reply"),("Entwurf bearbeiten","edit","mail.entwurf","mail.can_edit"),
              ("Gelesen/Ungelesen","check","mail.gelesen","mail.can_seen"),("Markieren","star","mail.markieren","mail.can_mutate"),
              ("Archiv","archive","mail.archiv","mail.can_mutate"),("Spam","archive","mail.spam","mail.can_mutate"),
              ("Verschieben","folder","mail.verschieben","mail.can_mutate"),("Papierkorb","trash","mail.papierkorb","mail.can_mutate"),
              ("Vorgang zuordnen","link","mail.zuordnen","mail.can_link"),
              ("Als Anhang","paperclip","mail.als_anhang","mail.can_attach")]
        self._config={"Kommunikation: Mailclient":[{"label":l,"icon":i,"key":k,"enabled_key":e,"show_text":k in ("mail.neu","mail.aktualisieren")} for l,i,k,e in spec]}
        self.content_stack=QStackedWidget(right);rl.addWidget(self.content_stack,1)
        inner=QSplitter(Qt.Horizontal);inner.setHandleWidth(1);inner.setChildrenCollapsible(False);self.inner=inner;self.content_stack.addWidget(inner)
        if self.legacy is not None:
            self.legacy.setParent(self);self.legacy.hide()
            self.legacy.kunden._native_search=self._open_customer_messages
        self.content_stack.setCurrentWidget(inner)
        listing=QFrame();listing.setObjectName("subSidebar");listing.setStyleSheet("QFrame#subSidebar { border: none; }");listing.setMinimumWidth(255);listing.setMaximumWidth(610)
        ml=QVBoxLayout(listing);ml.setContentsMargins(3,3,3,3);ml.setSpacing(3)
        head=QHBoxLayout();head.setSpacing(2)
        self.folder_title=QLabel("Alle Posteingänge");self.folder_title.setTextFormat(Qt.PlainText);self.folder_title.setMinimumWidth(80);self.folder_title.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.folder_title.setProperty("class","title");head.addWidget(self.folder_title,1)
        self.count_label=QLabel("");self.count_label.setTextFormat(Qt.PlainText);head.addWidget(self.count_label)
        self.search_btn=icon_button("search","Nachrichten suchen",self,self._toggle_search);self.search_btn.setCheckable(True);head.addWidget(self.search_btn)
        self.filter_btn=icon_button("filter","Filter und Ansicht",self,self._filter_menu);head.addWidget(self.filter_btn)
        self.sort_btn=icon_button("sort_newest","Neueste zuerst – älteste zuerst anzeigen",self,self._toggle_sort);head.addWidget(self.sort_btn)
        self.sort_btn.setAccessibleName("Nach Datum sortieren: Neueste zuerst")
        ml.addLayout(head)
        self.search_panel=QWidget(listing);search=QHBoxLayout(self.search_panel);search.setContentsMargins(0,0,0,0);search.setSpacing(3)
        self.search=QLineEdit();self.search.setPlaceholderText("Nachrichten suchen");self.search.setProperty("glasSuchfeld",True)
        self.search.textEdited.connect(lambda _: setattr(self,"_fach_nummer",""))
        search_action=self._server_search if self._source is not None else self._refresh_messages
        self.search.returnPressed.connect(search_action);search.addWidget(self.search,1)
        search.addWidget(icon_button("search","Suchen",self,search_action));ml.addWidget(self.search_panel);self.search_panel.hide()
        self.filter=QComboBox(self)
        for val,label in (("all","Alle"),("unread","Ungelesen"),("flagged","Markiert"),("attachment","Mit Anhang")):self.filter.addItem(label,val)
        self.filter.currentIndexChanged.connect(self._show_headers);self.filter.hide()
        # Bestehender Kategorie-Zustand bleibt für Fachnavigation/Glocke
        # kompatibel, wird aber ausschließlich aus dem Ordnerbaum bedient.
        self.kategorie=QComboBox(self);self.kategorie.setAccessibleName("Mailkategorie")
        for val,label in (("all","Alle Kategorien"),("reise","Reise-Rückmeldungen"),
                          ("klaerung","Klärung"),("sonstige","Sonstige")):
            self.kategorie.addItem(label,val)
        self.kategorie.currentIndexChanged.connect(self._category_changed)
        self.kategorie.hide()
        self.threads=QCheckBox("Konversationen",self);self.threads.toggled.connect(self._show_headers);self.threads.hide()
        self.all_folders=QCheckBox("Alle Ordner",self);self.all_folders.hide()
        inner.addWidget(listing)
        self.messages=QTreeWidget()
        self.messages.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.messages.setContextMenuPolicy(Qt.CustomContextMenu);self.messages.customContextMenuRequested.connect(self._message_menu)
        self.messages.itemSelectionChanged.connect(self._buttons)
        self.messages.setRootIsDecorated(False);self.messages.setHeaderLabels(["Nachrichten","Betreff","Von / An","Datum","Konto"])
        self.messages.setHeaderHidden(True);self.messages.setUniformRowHeights(False);self.messages.setIndentation(12)
        self.card_delegate=MailCardDelegate(self.messages);self.card_delegate.starClicked.connect(self._star_card);self.messages.setItemDelegateForColumn(0,self.card_delegate)
        self.messages.header().setSectionResizeMode(0,QHeaderView.Stretch)
        for col in range(1,5):self.messages.setColumnHidden(col,True)
        self.messages.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.messages.installEventFilter(self);self.messages.viewport().installEventFilter(self)
        self.messages.currentItemChanged.connect(self._selection)
        self.messages.itemClicked.connect(lambda item,_:self._mark_read(item.data(0,ROLE)))
        self.messages.itemDoubleClicked.connect(lambda *_:self._edit_draft() if self._is_draft() else None)
        ml.addWidget(self.messages,1)
        bottom=QHBoxLayout();bottom.addStretch();self.more=icon_button('down','Ältere Nachrichten laden',self,self._load_more);bottom.addWidget(self.more);ml.addLayout(bottom)
        preview=QFrame();preview.setObjectName('stammdatenDetailHost');preview.setProperty('joinedPane', 'right');preview.setAttribute(Qt.WA_StyledBackground,True);preview.setMinimumWidth(250);pv=QVBoxLayout(preview);pv.setContentsMargins(3,3,3,3);pv.setSpacing(0)
        self.preview_stack=QStackedWidget(preview);pv.addWidget(self.preview_stack,1)
        empty=QWidget();el=QVBoxLayout(empty);el.addStretch(1);env=QLabel();env.setAlignment(Qt.AlignCenter);env.setPixmap(svg_icon(ICONS['mail'],ICON_AKZENT.get('sliders','#94a3b8'),52).pixmap(52,52));el.addWidget(env);msg=QLabel('Nachricht zum Lesen auswählen');msg.setAlignment(Qt.AlignCenter);el.addWidget(msg);el.addStretch(1);self.preview_stack.addWidget(empty)
        reading=QWidget();self.preview_stack.addWidget(reading);pl=QVBoxLayout(reading);pl.setContentsMargins(12,10,12,10);pl.setSpacing(8)
        self.subject=QLabel("");self.subject.setTextFormat(Qt.PlainText);self.subject.setWordWrap(True);self.subject.setProperty("class","title");font=QFont(self.subject.font());font.setPixelSize(22);font.setBold(True);self.subject.setFont(font)
        self.details=QLabel("");self.details.setTextFormat(Qt.PlainText);self.details.setWordWrap(True);self.details.setTextInteractionFlags(Qt.TextSelectableByMouse);self.details.setAlignment(Qt.AlignLeft|Qt.AlignTop)
        toolsrow=QHBoxLayout();toolsrow.setSpacing(6);toolsrow.addStretch();self.formatted=QCheckBox("HTML");self.formatted.setToolTip("Originalformatierung anzeigen, externe Bilder bleiben blockiert");self.formatted.setChecked(True);self.formatted.toggled.connect(self._display_body);toolsrow.addWidget(self.formatted);pl.addLayout(toolsrow);pl.addWidget(self.subject)
        pl.addWidget(self.details)
        self.image_notice=QLabel("Externe oder nicht unterstützte Bilder sind aus Sicherheitsgründen ausgeblendet.");self.image_notice.setWordWrap(True);self.image_notice.hide();pl.addWidget(self.image_notice)
        self.body=SafeMailPreview();self.body.setOpenLinks(False);self.body.setOpenExternalLinks(False)
        self.body.anchorClicked.connect(self._open_link);self.body.setFrameShape(QFrame.NoFrame);self.body.setObjectName("aerionMessageBody");self.body.setStyleSheet("QTextBrowser#aerionMessageBody { background: transparent; border: 0; padding: 0; }");pl.addWidget(self.body,1)
        self.attachment_panel=QWidget();al=QVBoxLayout(self.attachment_panel);al.setContentsMargins(0,0,0,0);al.setSpacing(3);row=QHBoxLayout();row.addWidget(QLabel("Anhänge"));row.addStretch()
        self.eml=icon_button("file_text","Nachricht als EML speichern",self,self._export_eml);toolsrow.addWidget(self.eml)
        self.download=icon_button("download","Anhang speichern",self,self._download);row.addWidget(self.download);al.addLayout(row)
        self.attachments=QListWidget();self.attachments.setMaximumHeight(80)
        self.attachments.currentRowChanged.connect(lambda _:self._buttons())
        al.addWidget(self.attachments);pl.addWidget(self.attachment_panel);self.attachment_panel.hide()
        self.link_panel=QWidget();linkrow=QHBoxLayout(self.link_panel);linkrow.setContentsMargins(0,0,0,0);linkrow.setSpacing(6)
        self.links=QLabel("");self.links.setTextFormat(Qt.PlainText);self.links.setWordWrap(True);linkrow.addWidget(self.links,1)
        self.link_open=icon_button("file_text","Zugeordneten Vorgang öffnen",self,self._open_linked_record);self.link_open.hide();linkrow.addWidget(self.link_open)
        pl.addWidget(self.link_panel);self.link_panel.hide()
        inner.addWidget(preview);inner.setSizes([340,900]);inner.setStretchFactor(0,0);inner.setStretchFactor(1,1);self.preview_stack.setCurrentIndex(0)
        self.status=MailStatus(self);self.status.setTextFormat(Qt.PlainText);self.status.setText("Mailkonto einrichten")
        self.split.addWidget(right);self.split.setSizes([202,1100]);self.split.setStretchFactor(0,0);self.split.setStretchFactor(1,1)
        self._configure_ribbon()
        self._shortcuts=[]
        for key,slot in (("Ctrl+Shift+M",self._compose_new),("F5",self._refresh_messages),
                         ("Ctrl+Shift+F",self._show_search)):
            shortcut=QShortcut(QKeySequence(key),self);shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot);self._shortcuts.append(shortcut)
        self._buttons()

    def _configure_ribbon(self):
        from ui.ribbon import load_ribbon_config,_default_config
        if self._source is not None:
            prefs=getattr(self.app,"_ribbon_preferences",None)
            cfg=prefs.config() if prefs is not None else _default_config()
        else:
            from settings import load_settings
            cfg=load_ribbon_config(load_settings(include_secrets=False))
        config=cfg if "Kommunikation: Mailclient" in cfg else self._config
        if self._source is not None:
            # Keep persisted local ribbon layout unchanged; use distinct guards
            # for these two actions even in older customized ribbon configs.
            config=dict(config);config["Kommunikation: Mailclient"]=[dict(spec,enabled_key={"mail.verschieben":"mail.can_move","mail.papierkorb":"mail.can_trash"}[spec["key"]]) if spec.get("key") in ("mail.verschieben","mail.papierkorb") else spec for spec in config["Kommunikation: Mailclient"]]
        signature=repr(config["Kommunikation: Mailclient"])
        with self._button_presentation():
            if signature!=self._ribbon_config_signature:
                self._ribbon_config_signature=signature
                self.ribbon.configure(["Kommunikation: Mailclient"],self._ribbon_actions,config=config)
                self.full_ribbon.configure(config["Kommunikation: Mailclient"],self._ribbon_actions)
            self._apply_ribbon_mode()

    def _native_ribbon_shell(self):
        from ui.ribbon import RibbonShell
        shell=getattr(self.app,"tabs",None)
        return shell if isinstance(shell,RibbonShell) else None

    def _sync_native_ribbon(self,shell):
        from ui.responsive_ribbon import presentation
        mode=presentation(shell)
        self._full_ribbon=mode=="klassisch"
        self.ribbon_toggle.hide()
        self.ribbon_host.setCurrentWidget(self.full_ribbon)
        self.ribbon.hide();self.full_ribbon.show()
        self.full_ribbon.set_presentation(mode,getattr(shell,"_band_groesse","normal"),getattr(shell,"_band_mindest",None))
        self.ribbon_host.setFixedHeight(self.full_ribbon.height())

    def _apply_ribbon_mode(self):
        shell=self._native_ribbon_shell()
        if shell is not None:
            self._sync_native_ribbon(shell)
            return
        # Fallback (SidebarShell): same unboxed arrow and native band builder.
        self.ribbon_host.setCurrentWidget(self.full_ribbon if self._full_ribbon else self.ribbon)
        self.ribbon.setVisible(not self._full_ribbon);self.full_ribbon.setVisible(self._full_ribbon)
        self.full_ribbon.set_presentation("klassisch")
        self.ribbon_host.setFixedHeight(self.full_ribbon.height() if self._full_ribbon else 36)
        self.ribbon_toggle.show()
        from ui.ribbon import update_ribbon_toggle_icon
        update_ribbon_toggle_icon(self.ribbon_toggle, self._full_ribbon)

    def _toggle_ribbon(self,*_):
        shell=self._native_ribbon_shell()
        if shell is not None:
            shell.toggle_ribbon()
            return
        self._full_ribbon=not self._full_ribbon;self._apply_ribbon_mode();self._buttons()
        if self._source is None:
            from settings import load_ui_state,save_ui_state
            state=load_ui_state();state["mail_full_ribbon"]=self._full_ribbon;save_ui_state(state)

    def showEvent(self,event):
        super().showEvent(event)
        if self._initial_split:
            self._initial_split=False
            QTimer.singleShot(0,self._set_initial_split)
        QTimer.singleShot(0,self,self._warm_start)

    def _warm_start(self):
        if self._source is not None:
            if self.isVisible() and self._source.active() and not self._loaded and not self._list_active:
                from ui.aerion_server_binding import load
                load(self,False)
            return
        # The default aggregate is selected while the tree's signals are blocked.
        # Opening the tab must start the first load explicitly, even without
        # persistent copies. Hidden eager loading stays opt-in.
        if not self.ctx or self._loaded or self._list_active or self._busy or not self._entries:return
        if not self._can("akt_mail_lesen"):return
        ref=self._folder() or {}
        if not ref.get("all"):return # never replace an explicit folder, customer or record choice
        if not self.isVisible() and not any(local.prefs(e.scope)[0] for e in self._entries.values()):return
        for ident,entry in self._entries.items():
            try:
                mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
                fs=local.cached_folders(entry.scope,entry.real_id,expected_key=entry.account["key"])
                if fs is not None:self._folders[ident]=fs
            except mail.MailError:pass
        if self._folders:self._tree(ref)
        self._refresh_messages()

    def _set_initial_split(self):
        if not isValid(self) or not self.isVisible():return
        outer=self.split.width()
        if outer>600:self.split.setSizes([200,max(0,outer-200)])
        w=self.inner.width()
        if w>560:
            width=max(280,min(354,round(w*0.29)))
            self.inner.setSizes([width,max(250,w-width)])

    def eventFilter(self,obj,event):
        if hasattr(self,"messages") and obj is self.messages.viewport() and event.type() in (QEvent.MouseButtonPress,QEvent.MouseButtonRelease) and event.button()==Qt.LeftButton:
            from PySide6.QtCore import QRect
            pos=event.position().toPoint();item=self.messages.itemAt(pos)
            rect=self.messages.visualItemRect(item) if item else QRect()
            hit=item is not None and QRect(rect.right()-34,rect.y()+3,30,30).contains(pos)
            if hit:
                if event.type()==QEvent.MouseButtonRelease:self._star_card(item.data(0,ROLE))
                return True
        if obj is self.messages and event.type()==QEvent.KeyPress and event.key() in (
                Qt.Key_Up,Qt.Key_Down,Qt.Key_PageUp,Qt.Key_PageDown,Qt.Key_Home,Qt.Key_End,Qt.Key_Return,Qt.Key_Enter):
            QTimer.singleShot(0,self,lambda:self._mark_read(self._row()))
        return False

    def _fit_columns(self):
        # The list always has a single visible card column.
        if hasattr(self,"messages"):
            for i in range(1,5):self.messages.setColumnHidden(i,True)

    def _server_search(self,*_):
        from ui.server_mail_history_browse_binding import search
        return search(self)

    def _show_search(self):
        self.search_panel.show();self.search_btn.setChecked(True);self.search.setFocus()

    def _toggle_search(self,*_):
        if self.search_panel.isHidden():self._show_search()
        else:
            self.search_panel.hide();self.search_btn.setChecked(False);self._fach_nummer=""
            if self.search.text():
                self.search.clear()
                if self._source is not None:self._server_search()
                else:self._refresh_messages()

    def _filter_menu(self,*_):
        if self._source is not None:
            from ui.aerion_server_binding import filter_menu
            return filter_menu(self)
        menu=QMenu(self)
        for i in range(self.filter.count()):
            a=menu.addAction(self.filter.itemText(i),lambda _=False,i=i:self.filter.setCurrentIndex(i));a.setCheckable(True);a.setChecked(i==self.filter.currentIndex())
        menu.addSeparator()
        if self._can("tab_kommunikation"):
            menu.addAction("Reise-Rückmeldungen abrufen",self._fach_abrufen)
            menu.addAction("Reiseplanungsnummer suchen …",self._fach_suchdialog)
            if self._can("akt_mail_lesen"):
                menu.addAction("Post nach Kunde anzeigen …",self._kunden_auswahl)
        menu.addSeparator()
        for w in (self.threads,self.all_folders):
            a=menu.addAction(w.text(),w.setChecked);a.setCheckable(True);a.setChecked(w.isChecked())
        menu.exec(self.filter_btn.mapToGlobal(self.filter_btn.rect().bottomLeft()))

    def _toggle_sort(self,*_):
        self._newest_first=not self._newest_first
        key="sort_newest" if self._newest_first else "sort_oldest"
        self.sort_btn.setIcon(svg_icon(ICONS[key],ICON_AKZENT[key],18))
        aktuell="Neueste zuerst" if self._newest_first else "Älteste zuerst"
        self.sort_btn.setToolTip(aktuell+" – "+("älteste zuerst anzeigen" if self._newest_first else "neueste zuerst anzeigen"))
        self.sort_btn.setAccessibleName("Nach Datum sortieren: "+aktuell)
        self._show_headers(behalten=True)

    def _star_card(self,ref):
        row=next((m for m in self._headers if self._row_key(m)==self._row_key(ref)),None)
        if not row or self._offline or not self._can("akt_mail_verwalten"):return
        value=not row["flagged"]
        self._batch([row],"flag",lambda r:{"flag":"flagged","enable":value},lambda r:r.update(flagged=value),"Markierung wird geändert …")

    def _view_accounts(self):
        return [e.display() for e in self._entries.values()]

    def _entry(self,ident):
        if self._source is not None:return self._entries.get(ident) if self._source.active() else None
        if not ident:return None
        memo=self._button_snapshot
        if memo is not None and ident in memo["entries"]:return memo["entries"][ident]
        try:e=company_view.resolve(self._entries,ident)
        except mail.MailError:e=None
        if memo is not None:memo["entries"][ident]=e
        return e

    def _ui_id(self,scope,real_id):
        return next((i for i,e in self._entries.items() if e.scope==scope and e.real_id==real_id),real_id)

    def _rebuild_entries(self):
        self._entries=company_view.build(self.app,self.ctx,self._all_firms) if self.ctx else {}
        self.company_label.setText("Alle Firmen" if self._all_firms else (self.ctx.firma if self.ctx else "Mailkonten"))
        self.company_label.setToolTip(self.company_label.text())
        self._sync_all_button()

    def _sync_all_button(self):
        from PySide6.QtGui import QIcon
        self.all_firms_btn.setChecked(self._all_firms)
        self.all_firms_btn.setIcon(svg_icon(ICONS["check"],ICON_AKZENT["check"],14) if self._all_firms else QIcon())
        self.all_firms_btn.setToolTip("Alle Firmen aktiv – zurück zur ausgewählten Firma" if self._all_firms
                                     else "Konten aller verfügbaren Firmen anzeigen")
        self.all_firms_btn.style().unpolish(self.all_firms_btn);self.all_firms_btn.style().polish(self.all_firms_btn)

    def _can_switch_firms(self):
        if self._source is not None:return False
        # Das Wechseln einer Ansicht darf einen veralteten lesenden Worker
        # abbrechen. Keine unbestätigten Schreib-/Kontooperationen abbrechen.
        return bool(self.ctx and (not self._busy or self._busy_right=="akt_mail_lesen")
                    and self._button_right("akt_mail_lesen") and self._button_scope()==self.ctx)

    def accounts_changed(self):
        if self._source is not None:return
        if self.ctx is None or mail.scope(self.app)!=self.ctx:return
        # Ignore results from the previous account configuration.
        self._stop.set();self._stop=threading.Event();self._generation+=1;self._busy=False;self._busy_right=None;self._background_busy=False
        self._reset_loads()
        self._headers=[];self._folders={};self._pages={};self._counts={};self._snippets={};self._offline=False;self._loaded=False
        self._search_key=None;self._customer_ref=None;self._record_ref=None;self._fach_texte.clear();self.content_stack.setCurrentWidget(self.inner);self._rebuild_entries();self._tree();self._show_headers();self._set_busy(False)
        QTimer.singleShot(0,self,self._warm_start)

    def _toggle_all_firms(self,pressed):
        if not self._can_switch_firms():
            self._sync_all_button();return
        if not pressed and self._composer is not None and isValid(self._composer) and self._composer.ctx!=self.ctx:
            if QMessageBox.question(self,"Ansicht wechseln","Offenen Entwurf der anderen Firma schließen?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                self._sync_all_button();return
            self._composer.invalidate()
        self._all_firms=bool(pressed)
        self._fach_nummer=""
        self.search.clear();self.search_panel.hide();self.search_btn.setChecked(False)
        old=self.kategorie.blockSignals(True)
        self.kategorie.setCurrentIndex(self.kategorie.findData("all"))
        self.kategorie.blockSignals(old)
        self.accounts_changed()
        if self._entries:self._folder_refresh()
        elif self._all_firms:self.status.setText("Alle Firmen – keine Mailkonten eingerichtet.")

    @contextmanager
    def _button_presentation(self):
        # Nur für die synchrone Darstellung der Zustände eines Ribbon-Passes.
        # Danach werden Ausführungsberechtigungen wieder frisch geprüft.
        if self._button_snapshot is not None:
            yield
            return
        from contextlib import nullcontext
        with (nullcontext() if self._source is not None else mail.presentation_settings()):
            self._button_snapshot={"scope":None,"scope_checked":False,"rights":{},"entries":{}}
            try:yield
            finally:self._button_snapshot=None

    def _button_scope(self):
        if self._source is not None:return self._source.bound.session if self._source.active() else None
        memo=self._button_snapshot
        if memo is None:return mail.scope(self.app)
        if not memo["scope_checked"]:
            memo["scope"]=mail.scope(self.app);memo["scope_checked"]=True
        return memo["scope"]

    def _button_right(self,right):
        if self._source is not None:return self._source.active() and right in ("akt_mail_lesen","tab_kommunikation")
        memo=self._button_snapshot
        if memo is None:return mail.darf(self.app,right)
        if right not in memo["rights"]:memo["rights"][right]=mail.darf(self.app,right)
        return memo["rights"][right]

    def _can(self,right):
        return bool(self.ctx and not self._busy and self._button_right(right) and self._button_scope()==self.ctx)
    def _folder(self):
        item=self.folders.currentItem()
        ref=item.data(0,ROLE) if item else None
        if ref and ref.get("category") is not None:
            return self._actual_folder
        if ref:
            self._actual_folder=ref;self._actual_folder_title=item.text(0)
        return ref

    def _category_changed(self,*_):
        self._category_icons()
        self._show_headers()

    def _category_icons(self):
        active=self.kategorie.currentData()
        icons={"all":"list","reise":"mail","klaerung":"filter","sonstige":"folder"}
        for val,item in self._category_items.items():
            if not isValid(item):continue
            icon="check" if val==active else icons[val]
            item.setIcon(0,svg_icon(ICONS[icon],ICON_AKZENT.get(icon,"#94a3b8"),16))
            font=item.font(0);font.setBold(val==active);item.setFont(0,font)
            item.setToolTip(0,item.text(0)+(" (aktiver Filter)" if val==active else ""))
    @staticmethod
    def _row_key(row):
        return tuple(row.get(k) for k in ("account","folder","validity","uid")) if row else None

    def _row(self):
        item=self.messages.currentItem();data=item.data(0,ROLE) if item else None
        if not data:return None
        key=self._row_key(data)
        return self._row_index.get(key) or next((r for r in self._sichtbare_headers if self._row_key(r)==key),None)
    def _account(self):
        ref=self._folder();e=self._entry(ref.get("account")) if ref and ref.get("account") else None;return e.display() if e else None
    def _type(self,row):
        if not row:return ""
        if self._source is not None:return "drafts" if row.get("_server_compose") else "sent" if row.get("_server_history") or row.get("_server_sent") else "inbox"
        return next((f["type"] for f in self._folders.get(row["account"],[]) if f["name"]==row["folder"]),"inbox" if row["folder"].upper()=="INBOX" else "")
    def _is_draft(self):return self._type(self._row())=="drafts"

    def _buttons(self):
        with self._button_presentation():
            if hasattr(self,"ribbon"):
                if self._native_ribbon_shell() is not None or self._full_ribbon:self.full_ribbon.refresh()
                else:self.ribbon.refresh()
            self.account_btn.setEnabled(self._can("akt_mail_konten") or self._can("akt_mail_lesen"));self.all_firms_btn.setEnabled(self._can_switch_firms())
            if self._source is not None:
                self.all_firms_btn.setToolTip("Im Servermodus nur das ausgewählte Unternehmen")
                from ui.aerion_server_binding import can_download
                self.download.setEnabled(can_download(self));self.eml.setEnabled(False);self.formatted.setEnabled(False)
                from ui.server_mail_history_browse_binding import can_more,available
                self.more.setVisible(available(self));self.more.setEnabled(can_more(self))
                self.link_open.setEnabled(self._server_detail is not None and self._source.active() and not self.app._busy)
                return
            self.download.setEnabled(self._can("akt_mail_lesen") and self.attachments.currentRow()>=0 and self._message is not None)
            self.eml.setEnabled(self._can("akt_mail_lesen") and self._message is not None)
            self.more.setVisible(any(x[1] for x in self._pages.values()));self.more.setEnabled(self._can("akt_mail_lesen") and any(x[1] for x in self._pages.values()))

    def _reset_loads(self):
        self._ram_messages.clear();self._read_active=False;self._pending_read=None;self._read_serial+=1
        self._list_serial+=1;self._list_active=False;self._list_stop.set();self._list_stop=threading.Event();self._seen_pending.clear();self._seen_confirmed.clear();self._seen_queue.clear();self._seen_active=False
        self._prefetch_active=False;self._folder_loading.clear()

    def _clear_preview(self):
        self._message=None;self._reference=None;self._server_detail=None;self._server_travel_projection=None;self._server_attachment_refs=[];self._server_attachment_busy=False
        self.subject.clear();self.details.clear();self.image_notice.hide();self.body.clear();self.attachments.clear();self.links.clear();self.link_open.hide();self.link_panel.hide();self.attachment_panel.hide();self.preview_stack.setCurrentIndex(0)

    def privacy_changed(self):
        if self._source is not None:
            from ui.aerion_server_binding import clear
            return clear(self)
        self._stop.set();self._stop=threading.Event();self._timer.stop()
        self._reset_loads()
        if self._aux_dialog is not None and isValid(self._aux_dialog):self._aux_dialog.reject()
        self._generation+=1;self._busy=False;self._busy_right=None;self.ctx=None;self._entries={};self._all_firms=False;self._customer_ref=None;self._record_ref=None;self._fach_nummer=""
        self._actual_folder=None;self._actual_folder_title="Alle Posteingänge";self._category_items={}
        self.search.clear();self.search_panel.hide();self.search_btn.setChecked(False)
        old=self.kategorie.blockSignals(True);self.kategorie.setCurrentIndex(self.kategorie.findData("all"));self.kategorie.blockSignals(old)
        self.content_stack.setCurrentWidget(self.inner);self.legacy.clear_private()
        self._sync_all_button();self.company_label.setText("Mailkonten")
        self._offline=False;self._pages={};self._search_key=None;self._watermarks={};self._background_busy=False
        self._folders.clear();self._headers=[];self._sichtbare_headers=[];self._row_index.clear();self._fach_texte.clear();self._loaded=False;self._snippets.clear();self._counts.clear();self.count_label.clear()
        self.folders.blockSignals(True);self.folders.clear();self.folders.blockSignals(False)
        self.messages.blockSignals(True);self.messages.clear();self.messages.blockSignals(False)
        self._clear_preview();self.status.setText("Mailzugriff gesperrt." if getattr(self.app,"_gesperrt",False) else "")
        if self._composer is not None and isValid(self._composer):
            if getattr(self.app,"_gesperrt",False) and not getattr(self.app,"_logged_out",False):
                self._composer.suspend()
            elif self._composer.ctx==mail.scope(self.app) and not getattr(self.app,"_logged_out",False):
                self._composer.resume()
            else:self._composer.invalidate()
        self._set_busy(False)

    def refresh(self):
        if self._source is not None:
            from ui.aerion_server_binding import load
            self._configure_ribbon()
            if self._source.active() and not self._list_active:load(self,False)
            return
        s=mail.scope(self.app)
        if s!=self.ctx:
            self.privacy_changed();self.ctx=s;self._rebuild_entries();self._tree()
        elif self.folders.topLevelItemCount()==0:self._rebuild_entries();self._tree()
        elif s:
            entries=company_view.build(self.app,s,self._all_firms)
            if entries!=self._entries:self.accounts_changed()
        self._configure_ribbon();self._buttons();self._set_interval()
        # A visible scope/account change gets the same startup treatment as
        # showEvent. Repeated refreshes coalesce via the list-active/loaded guard.
        if self.ctx:QTimer.singleShot(0,self,self._warm_start)

    def _business(self):
        return (self._folder() or {}).get("business")

    def _customer_address(self, kunde):
        if self._source is not None:return False
        """Eindeutige Firmen-Kundenadresse, keine bloße Teilstringsuche."""
        from services.kundenpost import kundenliste
        from core import storage
        profil=self.legacy.profil
        if not profil or not self.ctx or profil.get("profil_name")!=self.ctx.firma:return ""
        address=str(kunde.get("email") or "").strip().casefold()
        if not mail.valid_address(address):return ""
        same=[k for k in kundenliste(profil,storage.load_kunden()) if str(k.get("email") or "").strip().casefold()==address]
        return address if len(same)==1 and same[0].get("kundennr")==kunde.get("kundennr") else ""

    def _current_customer(self,ref):
        if self._source is not None:return False
        from services.kundenpost import kundenliste
        from core import storage
        profil=self.legacy.profil
        if not profil:return None
        return next((k for k in kundenliste(profil,storage.load_kunden()) if str(k["kundennr"])==ref.get("customer")),None)

    def _open_customer_messages(self,kunde):
        if self._source is not None:return False
        if not self._can("akt_mail_lesen") or not any(e.scope==self.ctx for e in self._entries.values()):return False
        address=self._customer_address(kunde)
        if not address:
            self.legacy.kunden._status_anzeigen("Die E-Mail-Adresse ist nicht eindeutig diesem Kunden zugeordnet.")
            return True
        self._customer_ref={"customer":str(kunde["kundennr"]),"address":address,"name":str(kunde.get("name") or kunde["kundennr"])}
        self.search.clear()
        self._tree(self._customer_ref)
        self._folder_changed(self.folders.currentItem(),None)
        return True

    def _select_ref(self,ref):
        def walk(item):
            if item.data(0,ROLE)==ref:return item
            for index in range(item.childCount()):
                found=walk(item.child(index))
                if found is not None:return found
        for index in range(self.folders.topLevelItemCount()):
            item=walk(self.folders.topLevelItem(index))
            if item is not None:
                if item.parent():item.parent().setExpanded(True)
                self.folders.setCurrentItem(item)
                return True
        return False

    def select_business(self,section):
        if self._source is not None:return
        self.refresh()
        if self._can("tab_kommunikation"):
            self._select_ref({"business":"kunden"})
            self.kategorie.setCurrentIndex(self.kategorie.findData(
                {"reisen":"reise","klaerung":"klaerung"}.get(section,"all")))

    def select_inbox(self):
        self.refresh();self._select_ref({"all":True})

    def _kundenpost_lokal_zeigen(self):
        bisher=self._folder() or {}
        self.folders.blockSignals(True)
        try:
            if not self._select_ref({"business":"kunden"}):return False
        finally:
            self.folders.blockSignals(False)
        if not (bisher.get("business") or bisher.get("all") or bisher.get("firm_group")):
            self._headers=[];self._pages={};self._search_key=None
        self.content_stack.setCurrentWidget(self.inner)
        return True

    def reise_benachrichtigung_anzeigen(self,eintrag):
        if self._source is not None:return False
        self.refresh()
        if not self._can("tab_kommunikation") or not self._can("akt_mail_lesen") or not self.ctx:return False
        ident=str(eintrag.get("fach_id") or eintrag.get("meldung_id") or
                  eintrag.get("rueckmeldung_id") or eintrag.get("id") or "")
        firma=eintrag.get("firma") or eintrag.get("profil_name") or self.ctx.firma
        if not ident or firma!=self.ctx.firma:return False
        from core.storage import load_profiles
        from services import reise_kommunikation as dienst
        profil=next((p for p in load_profiles() if p["profil_name"]==firma),None)
        fach=dienst.sichtbarer_eingang(profil,self.ctx).get(ident) if profil else None
        if not fach or not self._kundenpost_lokal_zeigen():return False
        # Explizites Öffnen einer neuen Glockenmeldung lädt das tatsächliche
        # native Postfachobjekt (PEEK, UIDVALIDITY-Prüfung), nicht bloß Metadaten.
        # Bei älterer Fachpost ohne eindeutig verifizierbaren Header bleibt die
        # lokale Vorschau erhalten; keine Konto- oder UID-Zuordnung raten.
        if fach.get("native_header") and fach.get("konto") and fach.get("native_scope_keys"):
            passende=[(ident,e) for ident,e in self._entries.items() if e.scope.firma==firma
                       and dienst._hash(dienst.native_konto(e.account))==fach["konto"]]
            if passende:
                aid,entry=passende[0]
                try:
                    uid,validity=int(fach["uid"]),int(fach["uidvalidity"])
                    if uid>0 and validity>0:
                        vorhanden=any(r["account"]==aid and r["folder"].upper()=="INBOX"
                                      and int(r["uid"])==uid and int(r["validity"])==validity for r in self._headers)
                        if not vorhanden:
                            self._headers.append(dict(fach["native_header"],account=aid,folder="INBOX",
                                                      uid=uid,validity=validity,firma=firma))
                except (KeyError,ValueError,TypeError):
                    pass
        self._fach_nummer=""
        self.search.clear()
        self.filter.setCurrentIndex(self.filter.findData("all"))
        kat=self._fach_kategorie({"_fach":fach})
        self.kategorie.setCurrentIndex(self.kategorie.findData(kat))
        self._show_headers()
        iterator=QTreeWidgetItemIterator(self.messages)
        while (item:=iterator.value()) is not None:
            row=item.data(0,ROLE) or {}
            if row.get("_fach_firma")==firma and (row.get("_fach") or {}).get("id")==ident:
                if item.parent():item.parent().setExpanded(True)
                self.messages.setCurrentItem(item)
                self.messages.scrollToItem(item)
                return True
            iterator+=1
        return False

    def reiseplanung_anzeigen(self,beleg):
        if self._source is not None:return False
        from core.storage import load_profiles
        from core.firmen_snapshot import beleg_profilname,firmenprofil_index
        self.refresh()
        firma=beleg_profilname(beleg,firmenprofil_index(load_profiles()))
        if not self.ctx or self.ctx.firma!=firma:
            self.status.setText("Bitte zuerst das Unternehmen der Reiseplanung auswählen.");return
        if not self._kundenpost_lokal_zeigen():return
        self.kategorie.setCurrentIndex(self.kategorie.findData("reise"))
        self._nummer_anzeigen(str(beleg.get("rechnungsnummer") or ""))

    def _nummer_anzeigen(self,nummer):
        self._fach_nummer=nummer.casefold()
        self.search.setText(nummer)
        self.search_panel.show()
        self.search_btn.setChecked(True)
        self._show_headers()

    def _kunden_auswahl(self):
        if self._source is not None:return False
        from services.kundenpost import kundenliste
        from core.storage import load_kunden
        self.legacy.refresh()
        if not self.legacy.profil or not self._can("akt_mail_lesen"):
            return
        kunden = {f"{k.get('name') or k['kundennr']} · {k['kundennr']}": k
                  for k in kundenliste(self.legacy.profil, load_kunden())}
        if not kunden:
            self.status.setText("Keine Kunden für die ausgewählte Firma vorhanden.")
            return
        name, ok = QInputDialog.getItem(self, "Kundenpost", "Kunde:", list(kunden), 0, False)
        if ok and name in kunden:
            self._open_customer_messages(kunden[name])

    def _fach_suchdialog(self):
        if self._source is not None:return False
        nummer,ok=QInputDialog.getText(self,"Reise-Rückmeldung suchen","Reiseplanungsnummer:")
        if ok and nummer.strip():
            self._fach_abrufen(nummer.strip())

    def _fach_abrufen(self, nummer=""):
        if self._source is not None:return False
        if not self._can("tab_kommunikation") or not self.ctx:
            return
        nummer = nummer if isinstance(nummer,str) else ""
        from core import reisevertrag
        from core.storage import load_profiles
        from services import reise_kommunikation as dienst
        profil = next((p for p in load_profiles() if p["profil_name"] == self.ctx.firma),None)
        if not profil:
            return
        # Der integrierte Mailclient ist die primäre Quelle. Keine automatische
        # Rückkehr zum alten Fachpostfach, wenn native Konten vorhanden sind.
        if self._can("akt_mail_lesen"):
            from services import reise_benachrichtigungen as hinweise
            scope,accounts,shared=hinweise.collect_sources(self.app)
            if scope==self.ctx and accounts:
                stop=self._stop
                def native_fertig(_result):
                    update=getattr(self.app,"_reisehinweise_aktualisieren",None)
                    if callable(update):update(force=True)
                    if self._kundenpost_lokal_zeigen():
                        self.kategorie.setCurrentIndex(self.kategorie.findData("reise"))
                        if nummer:self._nummer_anzeigen(nummer)
                        self._refresh_messages()
                self._run(lambda:hinweise.scan_native(scope,accounts,shared,lambda:not stop.is_set()),
                          native_fertig,"Reise-Rückmeldungen werden abgerufen …")
                return
        try:transport=mail.fachtransport(self.app,profil)
        except mail.MailError as exc:self.status.setText(str(exc));return
        stop=self._stop
        def arbeiten():
            return dienst.abrufen(profil,suchnummer=nummer,active=lambda:not stop.is_set(),
                                  **({"transport":transport} if transport else {}))
        def fertig(result):
            texte,begrenzt=result
            self._fach_texte.update({(profil["profil_name"],i):text for i,text in texte.items()})
            if nummer:
                self.kategorie.setCurrentIndex(self.kategorie.findData("reise"))
                self._nummer_anzeigen(nummer)
            self._show_headers()
            update=getattr(self.app,"_reisehinweise_aktualisieren",None)
            if callable(update):update(force=True)
            self.status.setText(f"{len(texte)} Rückmeldung(en) gefunden."
                + (" Absender bei Nummernsuche ungeprüft." if nummer else "")
                + (" Abruf begrenzt." if begrenzt else ""))
        self._run(arbeiten,fertig,"Reise-Rückmeldungen werden abgerufen …",right="tab_kommunikation")

    def _set_interval(self):
        if self._source is not None:return
        _,minutes=local.prefs(self.ctx)
        if minutes and self._can('akt_mail_lesen'):
            if self._timer.interval()!=minutes*60000 or not self._timer.isActive():self._timer.start(minutes*60000)
        elif not minutes:self._timer.stop()

    def _auto_refresh(self):
        if self._source is not None:return
        if not self._can("akt_mail_lesen") or self._background_busy:return
        s=self.ctx;stop=self._stop;generation=self._generation;accounts=[(a["id"],a["key"]) for a in mail.accounts(s)]
        before=dict(self._watermarks);self._background_busy=True
        def work():
            result={};new=0
            for aid,key in accounts:
                if stop.is_set():break
                try:data,offline=local.list_page(s,aid,"INBOX",call=mail.call,expected_key=key,active=lambda:not stop.is_set())
                except mail.MailError:continue
                if offline:continue
                epoch=data["validity"];uid=max((r["uid"] for r in data["messages"]),default=0)
                old=before.get(aid)
                if old and old[0]==epoch:new+=sum(r["uid"]>old[1] for r in data["messages"])
                result[aid]=(epoch,uid)
            return result,new
        def finished(data,error):
            if generation!=self._generation or mail.scope(self.app)!=s:return
            self._background_busy=False
            if error or not mail.darf(self.app,"akt_mail_lesen"):return
            result,new=data;self._watermarks.update(result)
            if new:
                self.status.setText(f"{new} neue Nachrichten · Aktualisieren")
                bar=getattr(self.app,"statusBar",lambda:None)()
                if bar:bar.showMessage(f"Kommunikation: {new} neue Nachrichten",12000)
            if not self._all_firms and self.isVisible() and not self._busy and not self._list_active and not self._business() and not (self._folder() or {}).get("customer") and not self.search.text().strip() and not self._row():self._refresh_messages()
        run_job(self,work,finished)

    def vorgangspost_anzeigen(self,beleg):
        if self._source is not None:return False
        from ui.modul_verbindungen import zugelassener_vorgang
        if not self._can("akt_mail_lesen") or not zugelassener_vorgang(self.app,beleg.get("id"),mail.beleg_firma(beleg)):
            return False
        self._record_ref={"record":str(beleg["id"]),"firma":self.ctx.firma,
                          "name":str(beleg.get("rechnungsnummer") or beleg.get("typ") or "Vorgang")}
        self._fach_nummer=""
        self.search.clear();self.filter.setCurrentIndex(self.filter.findData("all"))
        self.kategorie.setCurrentIndex(self.kategorie.findData("all"))
        self._tree(self._record_ref);self._folder_changed(self.folders.currentItem(),None)
        return True

    def _tree(self,select=None):
        self._category_items={};self._actual_folder=None;self._actual_folder_title="Alle Posteingänge"
        self.folders.blockSignals(True);self.folders.clear()
        if self.ctx:
            aa=self._view_accounts()
            allitem=QTreeWidgetItem(["Alle Posteingänge"]);allitem.setData(0,ROLE,{"all":True})
            allitem.setIcon(0,svg_icon(ICONS["mail"],ICON_AKZENT.get("mail","#6fbf92"),16))
            self.folders.addTopLevelItem(allitem);chosen=allitem;allitem.setExpanded(True)
            groups={}
            if self._all_firms:
                # Sichtbarer Firmenwechsel auch bei leeren Postfächern/Firmen.
                # Ausschließlich verfügbare, erlaubte Scope-IDs, keine fremden Profile.
                for scope in mail.company_scopes(self.app):
                    company=scope.firma
                    group=QTreeWidgetItem([company]);group.setData(0,ROLE,{"firm_group":company})
                    group.setIcon(0,svg_icon(ICONS.get("building",ICONS["folder"]),identity_color(company).name(),16))
                    self.folders.addTopLevelItem(group);group.setExpanded(True);groups[company]=group
                    group.setToolTip(0,company if any(a["firma"]==company for a in aa) else company+" – keine Mailkonten eingerichtet")
                    if select=={"firm_group":company}:chosen=group
            for a in aa:
                aid=a["id"];company=a["firma"];root=QTreeWidgetItem([a["address"]])
                root.setToolTip(0,(a["name"]+" · " if a["name"] else "")+a["address"]+" · "+company)
                root.setData(0,ROLE,{"account":aid});root.setIcon(0,svg_icon(ICONS["mail"],identity_color(aid).name(),16))
                if self._all_firms:
                    group=groups.get(company)
                    if group is None:
                        group=QTreeWidgetItem([company]);group.setData(0,ROLE,{"firm_group":company})
                        group.setIcon(0,svg_icon(ICONS.get("building",ICONS["folder"]),identity_color(company).name(),16))
                        self.folders.addTopLevelItem(group);group.setExpanded(True);groups[company]=group
                        if select=={"firm_group":company}:chosen=group
                    group.addChild(root)
                else:self.folders.addTopLevelItem(root)
                for f in self._folders.get(aid,[{"name":"INBOX","type":"inbox"}]):
                    if "\\Noselect" in (f.get("attributes") or []):continue
                    item=QTreeWidgetItem([FOLDER_NAMES.get(f["type"],f["name"])])
                    item.setToolTip(0,company+" · "+a["address"]+" · "+f["name"]);ref={"account":aid,"folder":f["name"]};item.setData(0,ROLE,ref)
                    icon=FOLDER_ICONS.get(f["type"],"folder");item.setIcon(0,svg_icon(ICONS.get(icon,ICONS["folder"]),ICON_AKZENT.get(icon,"#6fbf92"),16));root.addChild(item)
                    if select==ref:chosen=item
                root.setExpanded(True)
                if not self._all_firms:
                    quick=QTreeWidgetItem([a["name"] or a["address"]]);quick.setData(0,ROLE,{"account":aid,"folder":"INBOX","quick":True})
                    quick.setIcon(0,svg_icon(ICONS["mail"],identity_color(aid).name(),14));quick.setToolTip(0,a["address"]);allitem.addChild(quick)
                    if select==quick.data(0,ROLE):chosen=quick
                if select=={"account":aid}:chosen=root
            if self._source is not None and self._source.bound:
                from services.server_inbox import folders_allowed
                if self._source.bound.inbox and folders_allowed(self._source.bound.client,self._source.bound.session):
                    sent=QTreeWidgetItem(["Alle gesendeten (IMAP)"]);sref={"server_sent":True};sent.setData(0,ROLE,sref)
                    sent.setToolTip(0,"Je Konto die neuesten bis zu 50 gespeicherten Nachrichten eines eindeutig erkannten Gesendet-Ordners. Nur lesend, kein Zustellnachweis.")
                    sent.setIcon(0,svg_icon(ICONS["send"],ICON_AKZENT.get("send","#94a3b8"),16));self.folders.insertTopLevelItem(1,sent)
                    if select==sref:chosen=sent
                if self._source.bound.history:
                    history=QTreeWidgetItem(["Versandverlauf"]);href={"server_history":True};history.setData(0,ROLE,href)
                    history.setIcon(0,svg_icon(ICONS["send"],ICON_AKZENT.get("send","#94a3b8"),16));history.setToolTip(0,"Protokoll der Sortware-Versandversuche; kein IMAP-Ordner und kein Zustellnachweis.");self.folders.addTopLevelItem(history);history.setExpanded(True)
                    if select==href or not self._source.bound.inbox:chosen=history
                    from services.server_mail_workspace import STATES
                    for status,label in STATES.items():
                        node=QTreeWidgetItem([label]);ref={"server_history":True,"server_state":status};node.setData(0,ROLE,ref);history.addChild(node)
                        if select==ref:chosen=node
                if getattr(self._source.bound,"compose",False):
                    drafts=QTreeWidgetItem(["Meine Serverentwürfe"]);dref={"server_compose":True};drafts.setData(0,ROLE,dref)
                    drafts.setToolTip(0,"Private zentrale Textentwürfe - nicht gesendet und kein IMAP-Entwurfsordner")
                    drafts.setIcon(0,svg_icon(ICONS["edit"],ICON_AKZENT.get("edit","#94a3b8"),16));self.folders.addTopLevelItem(drafts)
                    if select==dref or not self._source.bound.inbox and not self._source.bound.history:chosen=drafts
                if not self._source.bound.inbox:allitem.setDisabled(True)
            if self._button_right("tab_kommunikation"):
                ref={"business":"kunden"}
                item=QTreeWidgetItem(["Kundenpost"]);item.setData(0,ROLE,ref)
                item.setIcon(0,svg_icon(ICONS["user"],ICON_AKZENT.get("user","#6fbf92"),16))
                self.folders.addTopLevelItem(item)
                if self._source is not None:item.setDisabled(True);item.setToolTip(0,"Kundenpost im Serverpilot nicht freigegeben")
                elif select==ref:chosen=item
                if self._customer_ref:
                    customer=QTreeWidgetItem([self._customer_ref["name"]]);customer.setData(0,ROLE,self._customer_ref)
                    customer.setToolTip(0,self._customer_ref["address"]);item.addChild(customer);item.setExpanded(True)
                    if select==self._customer_ref:chosen=customer
            if self._record_ref and self._record_ref.get("firma")==self.ctx.firma:
                item=QTreeWidgetItem(["Vorgang: "+self._record_ref["name"]]);item.setData(0,ROLE,self._record_ref)
                item.setIcon(0,svg_icon(ICONS["file_text"],ICON_AKZENT.get("file_text","#94a3b8"),16))
                self.folders.addTopLevelItem(item)
                if select==self._record_ref:chosen=item
            if self._button_right("tab_kommunikation"):
                parent=QTreeWidgetItem(["Kategorien"])
                parent.setFlags(parent.flags() & ~Qt.ItemIsSelectable)
                parent.setIcon(0,svg_icon(ICONS["filter"],ICON_AKZENT.get("filter","#94a3b8"),16))
                self.folders.addTopLevelItem(parent);parent.setExpanded(True)
                for i in range(self.kategorie.count()):
                    val=self.kategorie.itemData(i)
                    item=QTreeWidgetItem([self.kategorie.itemText(i)])
                    item.setData(0,ROLE,{"category":val});parent.addChild(item);self._category_items[val]=item
                    if self._source is not None and val not in ("all","sonstige"):item.setDisabled(True)
                self._category_icons()
            self.folders.setCurrentItem(chosen)
            self._folder()
            if self._source is not None:pass
            elif not aa:self.status.setText("Noch kein Mailkonto für die Firma eingerichtet." if not self._all_firms else "Keine Mailkonten in den verfügbaren Firmen eingerichtet.")
            elif not self._loaded:self.status.setText("Posteingang auswählen und aktualisieren.")
        self.folders.blockSignals(False);self._update_folder_badges();self._update_list_header();self._buttons()

    def _set_busy(self,on):
        self._busy=on
        if not on:self._busy_right=None
        self.folders.setEnabled(not on);self.messages.setEnabled(not on)
        self.search.setEnabled(not on);self.filter.setEnabled(not on);self.all_folders.setEnabled(not on);self._buttons()

    def _run(self,work,done,label="Mail wird geladen …",right="akt_mail_lesen"):
        if not self._can(right):return
        ctx=self.ctx;generation=self._generation;self._busy_right=right;self._set_busy(True);self.status.setText(label)
        def finish(result,error):
            if generation!=self._generation or mail.scope(self.app)!=ctx:return
            self._set_busy(False)
            if not mail.darf(self.app,right):self.privacy_changed();return
            if error:self.status.setText(str(error))
            else:done(result)
            self._buttons()
        run_job(self,work,finish)

    def _folder_changed(self,item,old):
        if self._busy or item is None:return
        item_ref=item.data(0,ROLE) or {}
        if "category" in item_ref:
            if self._fach_nummer:
                self.search.clear()
            self._fach_nummer=""
            index=self.kategorie.findData(item_ref["category"])
            if index==self.kategorie.currentIndex():self._show_headers()
            else:self.kategorie.setCurrentIndex(index)
            self._category_icons();self._update_list_header()
            return
        if self._source is not None:
            from ui.aerion_server_binding import load
            return load(self,False)
        self._fach_nummer="";self._list_serial+=1;self._list_active=False;self._list_stop.set()
        self._read_serial+=1;self._pending_read=None
        previous=self._actual_folder or {};query=self.search.text().strip()
        previous_key=self._search_key;headers=self._headers;pages=self._pages
        ref=self._folder();self._headers=[];self._offline=False;self._pages={}
        # The aggregate already contains the first inbox page of every account.
        # Reuse the exact current-session rows when narrowing to one inbox,
        # even if durable encrypted storage is disabled. Never mix searches,
        # folders or a changed account identity; validate again in background.
        if ref and ref.get("account") and (ref.get("folder") or "INBOX").upper()=="INBOX" and previous.get("all"):
            target=(ref["account"],"INBOX")
            if previous_key==(str(previous),query,False) and target in pages and self._entry(target[0]):
                self._headers=[dict(r) for r in headers if (r["account"],r["folder"])==target]
                self._pages={target:pages[target]};self._search_key=(str(ref),query,False);self._offline=True
        self._show_headers();self._update_list_header()
        self.content_stack.setCurrentWidget(self.inner)
        if ref:
            if self._offline:self.status.setText("Sitzungscache – synchronisiere im Hintergrund …")
            self._refresh_messages()
            if ref.get("account") and not ref.get("folder"):
                self._discover_account_folders(ref["account"])

    def _discover_account_folders(self,ident):
        # Clicking an account is an inbox selection, not a blocking directory
        # refresh followed by another click. Browse the list immediately while
        # the optional folder tree is populated independently.
        if ident in self._folder_loading or not self._can("akt_mail_lesen"):return
        entry=self._entry(ident)
        if not entry:return
        try:mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
        except mail.MailError:return
        stop=self._stop;generation=self._generation;ctx=self.ctx
        self._folder_loading.add(ident)
        def work():
            return local.folders(entry.scope,entry.real_id,call=mail.call,
                                 expected_key=entry.account["key"],active=lambda:not stop.is_set())
        def finish(result,error):
            if generation!=self._generation or mail.scope(self.app)!=ctx:return
            self._folder_loading.discard(ident)
            if error or self._entry(ident)!=entry:return
            try:mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
            except mail.MailError:return
            self._folders[ident]=result[0]
            current=self._folder()
            if current and (current.get("account")==ident or current.get("all") or current.get("firm_group")==entry.scope.firma):self._tree(current)
        run_job(self,work,finish)

    def _folder_refresh(self,*_):
        if self._source is not None:
            from ui.aerion_server_binding import load
            return load(self,False)
        if not self.ctx:return
        ref=self._folder() or {};entries=dict(self._entries)
        ids=[ref["account"]] if ref.get("account") else [i for i,e in entries.items() if not ref.get("firm_group") or e.scope.firma==ref["firm_group"]]
        stop=self._stop
        def work():
            data={};errors=0
            for i in ids:
                if stop.is_set():break
                try:data[i]=company_view.folders(entries,i,call=mail.call)[0]
                except mail.MailError:errors+=1
            return data,errors
        def done(result):
            data,errors=result;self._folders.update(data);self._tree(ref);self.status.setText("Ordner aktualisiert."+ (f" {errors} Abruffehler." if errors else ""))
            if ref.get("folder") or ref.get("account") or ref.get("all") or ref.get("firm_group"):self._refresh_messages()
        self._run(work,done,"Ordner werden abgerufen …")

    def _refresh_messages(self,*_,more=False):
        if self._source is not None:
            # Search only the loaded central snapshot; the explicit ribbon/F5
            # refresh is the only control that starts a provider-side IMAP read.
            from ui.aerion_server_binding import load
            if more:
                from ui.server_mail_history_browse_binding import more as history_more
                return history_more(self)
            return load(self,True)
        ref=self._folder()
        if not ref or not self.ctx:return
        if ref.get("business") and not self._can("tab_kommunikation"):return
        if not self._can("akt_mail_lesen"):
            self._show_headers()
            return
        if ref.get("record"):
            return self._refresh_record_messages(ref)
        s=self.ctx;query=self.search.text().strip();stop=self._stop;entries=dict(self._entries)
        customer=ref.get("customer");customer_address=ref.get("address","") if customer else ""
        if customer:
            kunde=self._current_customer(ref)
            if not kunde or self._customer_address(kunde)!=customer_address:
                self.status.setText("Kundenadresse wurde geändert. Bitte Kundenpost erneut auswählen.");self._headers=[];self._show_headers();return
        if len(query)>300:self.status.setText("Suche ist zu lang.");return
        global_search=bool(customer) or (self.all_folders.isChecked() and bool(query))
        server_query=customer_address if customer else query
        key=(str(ref),query,global_search)
        if key!=self._search_key:more=False
        if more and self._list_active:return
        prev=list(self._headers) if more else []
        pages=dict(self._pages) if more else {}
        accounts=[a for a in self._view_accounts() if a["firma"]==s.firma] if customer else self._view_accounts()
        targets=[(a["id"],"INBOX") for a in accounts if not ref.get("firm_group") or a["firma"]==ref["firm_group"]] if ref.get("all") or ref.get("firm_group") or ref.get("business") else [(ref["account"],ref.get("folder") or "INBOX")] if ref.get("account") else []
        if not targets and not global_search:self._show_headers();return
        if not more and not global_search and not self._headers:
            warm=[];warm_pages={}
            for ident,folder in targets:
                try:
                    e=entries[ident];mail.guard_company(self.app,e.scope,"akt_mail_lesen")
                    data=local.cached_page(e.scope,e.real_id,folder,server_query,0,expected_key=e.account["key"])
                    if data is None:continue
                    rows=data["messages"];epoch=data["validity"]
                    warm.extend(dict(m,account=ident,folder=folder,validity=epoch,firma=e.scope.firma) for m in rows)
                    warm_pages[(ident,folder)]=(min((m["uid"] for m in rows),default=0),bool(rows and data.get("more",False)))
                except (mail.MailError,KeyError,ValueError):continue
            if warm_pages:
                self._headers=warm;self._pages=warm_pages;self._search_key=key
                # Cached IDs are not authoritative until the server confirms
                # the current epoch; mutating commands remain unavailable.
                self._offline=True
                self._show_headers();self.status.setText("Lokaler Cache – synchronisiere im Hintergrund …")
        if not self._headers and not self._pages:
            self.status.setText("Nachrichten werden im Hintergrund abgerufen …")
        self._list_serial+=1;list_serial=self._list_serial;generation=self._generation;self._list_active=True
        self._list_stop.set();self._list_stop=threading.Event();list_stop=self._list_stop
        confirmed_before=set(self._seen_confirmed)
        active=lambda:not (stop.is_set() or list_stop.is_set())
        def work():
            rows=[];errors=[];offline=0;folders={}
            actual=targets
            if global_search:
                actual=[]
                for a in accounts:
                    if not active():break
                    try:
                        fs,off=company_view.folders(entries,a["id"],call=mail.call);offline+=int(off)
                        folders[a["id"]]=fs
                        actual.extend((a["id"],f["name"]) for f in fs if "\\Noselect" not in (f.get("attributes") or []))
                    except mail.MailError as e:errors.append(str(e))
            for ident,folder in actual:
                if not active():break
                target=(ident,folder)
                old=pages.get(target)
                if old and not old[1]:continue
                before=old[0] if old else 0
                try:data,off=company_view.list_page(entries,ident,folder,server_query,before,call=mail.call,active=active);offline+=int(off)
                except mail.MailError as e:errors.append(str(e));continue
                validity=data["validity"];messages=data["messages"]
                previous=[m for m in prev if m["account"]==ident and m["folder"]==folder]
                if previous and any(m["validity"]!=validity for m in previous):
                    # Never mix old UID epochs or continue an old cursor.
                    try:data,off=company_view.list_page(entries,ident,folder,server_query,0,call=mail.call,active=active);offline+=int(off)
                    except mail.MailError as e:errors.append(str(e));continue
                    validity=data["validity"];messages=data["messages"]
                remaining=bool(data.get("more",len(messages)<data.get("total",len(messages))))
                pages[target]=(min((m["uid"] for m in messages),default=0),remaining and bool(messages))
                for m in messages:
                    if customer:
                        senders=[addr.casefold() for _,addr in getaddresses([m.get("from","")]) if addr]
                        recipients=[addr.casefold() for _,addr in getaddresses([m.get("to","")]) if addr]
                        if senders!=[customer_address] and customer_address not in recipients:continue
                        if query and query.casefold() not in " ".join(str(m.get(k,"")) for k in ("subject","from","to")).casefold():continue
                    rows.append(dict(m,account=ident,folder=folder,validity=validity,firma=entries[ident].scope.firma))
            return rows,errors,offline,pages,folders
        def done(result):
            rows,errors,offline,pages,folders=result
            allowed=set()
            for ident,e in entries.items():
                try:
                    mail.guard_company(self.app,e.scope,"akt_mail_lesen")
                    if self._entry(ident)==e:allowed.add(ident)
                except mail.MailError:pass
            rows=[r for r in rows if r["account"] in allowed]
            pages={k:v for k,v in pages.items() if k[0] in allowed};folders={k:v for k,v in folders.items() if k in allowed}
            epochs={(m["account"],m["folder"]):m["validity"] for m in rows}
            kept=[m for m in prev if m["account"] in allowed and epochs.get((m["account"],m["folder"]),m["validity"])==m["validity"]]
            seen={(m["account"],m["folder"],m["validity"],m["uid"]):m for m in kept+rows}
            for k in list(self._ram_messages):
                if epochs.get((k[0],k[1]),k[2])!=k[2]:self._ram_messages.pop(k,None)
            # A confirmation arriving after this server list started wins
            # over that older snapshot. A later successful list is authoritative.
            fresh_keys={self._row_key(m) for m in rows}
            if not offline and not errors:self._seen_confirmed.difference_update(confirmed_before & fresh_keys)
            for m in seen.values():
                if self._row_key(m) in self._seen_confirmed:m["seen"]=True
            self._headers=sorted(seen.values(),key=lambda m:self._mail_timestamp(m.get("date","")),reverse=True)
            self._offline=bool(offline);self._pages=pages;self._search_key=key;self._folders.update(folders)
            self._loaded=True
            if not customer and not query and not errors:self._record_counts()
            self._show_headers(behalten=bool(self._row()))
            status=f"{len(self._headers)} Nachrichten"
            if any(x[1] for x in pages.values()):status+=" · Weitere verfügbar"
            if offline:status+=" · Offline-Kopien (nicht aktuell)"
            if errors:status+=f" · {len(errors)} Abruffehler"
            self.status.setText(status if rows or not errors else errors[0])
            if not offline and not errors and not global_search:self._prefetch_rows(self._headers[:8])
        def fertig(result,error):
            if generation!=self._generation or list_serial!=self._list_serial or mail.scope(self.app)!=s:return
            self._list_active=False
            if not mail.darf(self.app,"akt_mail_lesen"):self.privacy_changed();return
            if error:self.status.setText(str(error))
            else:done(result)
        run_job(self,work,fertig)

    def _prefetch_rows(self,rows):
        # Nur bei ausdrücklich gewähltem persistentem Cache; PEEK, niemals Seen.
        if self._prefetch_active or not self.ctx:return
        candidates=[]
        for row in rows:
            e=self._entry(row["account"])
            if e and local.prefs(e.scope)[0] and row.get("size",0)<=2_000_000 and not row.get("_fach_only"):
                try:mail.guard_company(self.app,e.scope,"akt_mail_lesen")
                except mail.MailError:continue
                candidates.append((e,dict(row)))
        if not candidates:return
        generation=self._generation;ctx=self.ctx;stop=self._stop
        self._prefetch_active=True
        def work():
            total=0
            for e,row in candidates:
                if stop.is_set() or total>=8_000_000:break
                try:
                    args=(e.scope,e.real_id,row["folder"],row["validity"],row["uid"])
                    if local.cached_read(*args,expected_key=e.account["key"]) is not None:continue
                    raw,offline=local.read(*args,call=mail.call,active=lambda:not stop.is_set(),expected_key=e.account["key"])
                    total+=len(raw["raw"])*3//4
                except (mail.MailError,ValueError,KeyError):continue
        def finish(_result,_error):
            if generation==self._generation and self.ctx==ctx:self._prefetch_active=False
        run_job(self,work,finish)

    def _refresh_record_messages(self,ref):
        from ui.modul_verbindungen import zugelassener_vorgang
        from email import policy
        from email.parser import BytesParser
        from email.utils import parsedate_to_datetime
        if not zugelassener_vorgang(self.app,ref["record"],ref["firma"]):
            self._headers=[];self._show_headers();self.status.setText("Vorgang nicht verfügbar.");return
        s=self.ctx;entries=dict(self._entries);stop=self._stop
        refs=mail.links_for_record(s,ref["record"])
        ids={e.real_id:i for i,e in entries.items() if e.scope==s}
        query=self.search.text().strip().casefold()
        self._list_serial+=1;list_serial=self._list_serial;generation=self._generation;self._list_active=True
        self._list_stop.set();self._list_stop=threading.Event();list_stop=self._list_stop
        active=lambda:not (stop.is_set() or list_stop.is_set())
        def work():
            rows=[];fail=0;offline=False
            for link in refs[:100]:
                if not active():break
                ident=ids.get(link["account"])
                if ident is None:continue
                try:
                    entry=entries[ident]
                    try:data=local.cached_read(entry.scope,entry.real_id,link["folder"],link["validity"],link["uid"],expected_key=entry.account["key"])
                    except mail.MailError:data=None
                    if data is None:
                        data,off=company_view.read(entries,ident,link["folder"],link["validity"],link["uid"],call=mail.call,active=active)
                        offline=offline or off
                    msg=BytesParser(policy=policy.default).parsebytes(base64.b64decode(data["raw"]))
                    try:date=parsedate_to_datetime(str(msg.get("Date",""))).isoformat()
                    except (ValueError,TypeError):date=""
                    row=dict(account=ident,folder=link["folder"],validity=link["validity"],uid=link["uid"],firma=s.firma,
                             subject=str(msg.get("Subject","")),**{"from":str(msg.get("From",""))},to=str(msg.get("To","")),
                             date=date,seen=True,flagged=False,attach=any(msg.iter_attachments()),_flags_unknown=True)
                    if not query or query in " ".join(row[k] for k in ("subject","from","to")).casefold():rows.append(row)
                except (mail.MailError,ValueError,TypeError,KeyError):fail+=1
            return rows,fail,offline
        def done(result):
            if self._folder()!=ref:return
            if not zugelassener_vorgang(self.app,ref["record"],ref["firma"]):
                self._headers=[];self._show_headers();self.status.setText("Vorgang nicht mehr verfügbar.");return
            self._headers,fail,self._offline=result;self._pages={};self._loaded=True
            self._show_headers(behalten=bool(self._row()))
            self.status.setText(f"{len(self._sichtbare_headers)} zugeordnete Nachrichten"+
                                (" · bis zu 100 Direktzuordnungen" if len(refs)>100 else "")+
                                (f" · {fail} nicht abrufbar" if fail else "")+
                                (" · Offline-Kopien" if self._offline else ""))
        def fertig(result,error):
            if generation!=self._generation or list_serial!=self._list_serial or mail.scope(self.app)!=s:return
            self._list_active=False
            if not mail.darf(self.app,"akt_mail_lesen"):self.privacy_changed();return
            if error:self.status.setText(str(error))
            else:done(result)
        run_job(self,work,fertig)

    @staticmethod
    def _mail_timestamp(value):
        try:t=datetime.fromisoformat(str(value))
        except (ValueError,TypeError):
            try:
                from email.utils import parsedate_to_datetime
                t=parsedate_to_datetime(str(value))
            except (ValueError,TypeError,OverflowError):return float("-inf")
        try:return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError,TypeError,OverflowError,OSError):return float("-inf")

    @staticmethod
    def _short_date(value):
        try:
            t=datetime.fromisoformat(value).astimezone();today=datetime.now(t.tzinfo).date()
            days=(today-t.date()).days
            return t.strftime("%H:%M") if days==0 else "Gestern" if days==1 else t.strftime("%d.%m.%y")
        except Exception:return str(value)[:10]

    def _record_counts(self):
        for target,page in self._pages.items():
            n=sum(not r.get("seen") for r in self._headers if (r["account"],r["folder"])==target)
            self._counts[target]=(n,not page[1] and not self._offline)
        self._update_folder_badges()

    def _update_folder_badges(self):
        def walk(item):
            ref=item.data(0,ROLE) or {}
            key=(ref.get("account"),ref.get("folder"))
            if ref.get("all") or ref.get("firm_group"):
                relevant={i for i,e in self._entries.items() if not ref.get("firm_group") or e.scope.firma==ref["firm_group"]}
                counts=[v for (a,f),v in self._counts.items() if f.upper()=="INBOX" and a in relevant]
                n=sum(c[0] for c in counts)
                complete=bool(counts) and len(counts)==len(relevant) and all(c[1] for c in counts)
            else:n,complete=self._counts.get(key,(0,False))
            item.setData(0,BADGE,("≥" if not complete else "")+str(n) if n else "")
            for i in range(item.childCount()):walk(item.child(i))
        for i in range(self.folders.topLevelItemCount()):walk(self.folders.topLevelItem(i))

    def _update_list_header(self):
        ref=self._folder()
        title=self._actual_folder_title if ref else "Alle Posteingänge"
        self.folder_title.setText(title)
        self.folder_title.setToolTip(title+" · "+self.kategorie.currentText())
        historical=getattr(self,"_server_history_view",None) if self._source is not None else None
        if historical:
            p=historical["last"]
            self.count_label.setText(str(len(self._headers))+(" · Teil" if p["has_more"] or p["limit_reached"] else " geladen"))
            self.count_label.setToolTip("Historische Lesesicht: begrenzte UID-Bereiche, maximal 8 Seiten à 50 Nachrichten. "+("Abrufgrenze erreicht." if p["limit_reached"] else "Weitere Bereiche möglich." if p["has_more"] else "Letzter UID-Bereich erreicht."))
            return
        if self._source is not None and ref and ref.get("server_sent"):
            self.count_label.setText(f"{len(self._headers)}"+(" · Teil" if self._offline else " geladen"))
            self.count_label.setToolTip("Geladene IMAP-Nachrichten. Maximal 50 je erkanntem Ordner; Teil bedeutet unvollständig oder veraltet.")
            return
        unread=sum(not r.get("seen") for r in self._headers)
        self.count_label.setText((("≥" if self._offline or any(x[1] for x in self._pages.values()) else "")+str(unread)+" ungelesen") if unread else "")
        self.count_label.setToolTip("Ungelesene in den geladenen Nachrichten")

    def _load_more(self,*_):self._refresh_messages(more=True)

    @staticmethod
    def _fach_kategorie(row):
        if row.get("_server_history") or "_server_revision" in row:return "sonstige"
        if row.get("_fach"):
            return ("reise" if row["_fach"].get("beleg_id")
                    and row["_fach"].get("status") == "automatisch" else "klaerung")
        if re.search(r"\bReiseplanung\b", str(row.get("subject") or ""),re.IGNORECASE):
            return "klaerung"
        return "sonstige"

    @staticmethod
    def _fach_label(row):
        kat=AerionMailTab._fach_kategorie(row)
        if kat=="sonstige":return ""
        if kat=="klaerung":return "Klärung · Reise"
        return "Reise-Rückmeldung"

    def _fach_zeilen(self):
        if self._source is not None:return list(self._headers) if self._source.active() else []
        try:
            rows=list(self._headers)
            ref=self._folder() or {}
            if not self.ctx or not self._can("tab_kommunikation"):return rows
            if ref.get("record"):
                from ui.modul_verbindungen import zugelassener_vorgang
                if not zugelassener_vorgang(self.app,ref["record"],ref["firma"]):return []
            from core.storage import load_profiles
            from services import reise_kommunikation as dienst
            scopes={sc.firma:sc for sc in mail.company_scopes(self.app)} if self._all_firms and not ref.get("record") else {self.ctx.firma:self.ctx}
            profile={p["profil_name"]:p for p in load_profiles() if p["profil_name"] in scopes}
            index={}
            for firma,profil in profile.items():
                for ident,e in dienst.sichtbarer_eingang(profil,scopes[firma]).items():
                    if ref.get("record") and str(e.get("beleg_id"))!=ref["record"]:continue
                    if not e.get("konto") or not e.get("uidvalidity") or not e.get("uid"):continue
                    key=(firma,e["konto"],str(e["uidvalidity"]),str(e["uid"]))
                    index.setdefault(key,[]).append({**e,"id":ident})
            konten={}
            for konto in self._view_accounts():
                konten[konto["id"]]=(konto.get("firma"),dienst._hash(dienst.native_konto(konto)))
            gesehen=set()
            result=[]
            for row in rows:
                konto=konten.get(row["account"])
                if konto and row.get("folder","").upper()=="INBOX":
                    key=(*konto,str(row["validity"]),str(row["uid"]))
                    fund=index.get(key,())
                    if len(fund)==1:
                        if key in gesehen:continue
                        gesehen.add(key)
                        row={**row,"_fach":fund[0],"_fach_firma":konto[0]}
                result.append(row)
            if ref.get("business") or ref.get("all") or ref.get("firm_group") or ref.get("record"):
                for key,werte in index.items():
                    firma=key[0]
                    if key in gesehen or (ref.get("firm_group") and ref["firm_group"]!=firma):continue
                    for e in werte:
                        ident=e["id"]
                        betreff=" · ".join(x for x in ("Reiseplanung "+e.get("nummer",""),e.get("art","")) if x)
                        result.append({"account":"@reise:"+firma,"folder":"Fachpost","validity":0,"uid":ident,
                            "firma":firma,"subject":betreff,"from":e.get("absender",""),"to":"",
                            "date":e.get("zeit",""),"seen":True,"flagged":False,"attach":False,
                            "_fach":e,"_fach_firma":firma,"_fach_only":True})
            return result
        except (ValueError,OSError,RuntimeError,KeyError,AttributeError):
            return rows

    def _fach_details(self,row):
        fach=row.get("_fach")
        if not fach:return "Klärung · Reise" if self._fach_kategorie(row)=="klaerung" else ""
        return " · ".join(x for x in (self._fach_label(row),fach.get("nummer"),fach.get("art"),
                                      fach.get("grund")) if x)

    def _can_assign_record(self):
        session=getattr(self.app,"session",None)
        return bool(self._can("akt_mail_lesen") and self._can("akt_kommunikation_zuordnen")
                    and (session is None or session.darf("tab_uebersicht")))

    def _fach_zuordnung(self,row,*,aufheben=False):
        if not self._can_assign_record() or not row.get("_fach"):return
        if self._row_key(self._row())!=self._row_key(row):return
        origin=self.ctx;generation=self._generation;rowkey=self._row_key(row)
        erwartet={k:row["_fach"].get(k) for k in ("beleg_id","status","grund")}
        from core.storage import load_profiles
        from services import reise_kommunikation as dienst
        scope=mail.scope_for_company(self.app,row["_fach_firma"])
        if not scope:return
        profil=next((p for p in load_profiles() if p["profil_name"]==scope.firma),None)
        if not profil:return
        ziel=None
        try:
            mail.guard_company(self.app,scope,"akt_kommunikation_zuordnen")
            if not aufheben:
                from ui.auswahl_dialoge import VorgangAuswahlDialog
                from core.storage import load_belege
                plaene={str(p["id"]):p for p in dienst.reiseplanungen(profil)}
                records=[dict(b) for b in load_belege() if str(b.get("id")) in plaene
                         and mail.beleg_firma(b)==scope.firma and b.get("typ")=="Reiseplanung"]
                if not records and not row["_fach"].get("beleg_id"):
                    self.status.setText("Keine Reiseplanung für diese Firma vorhanden.");return
                dlg=VorgangAuswahlDialog(records,
                    titel="Reise-Rückmeldung zuordnen · "+scope.firma,
                    aktuell=row["_fach"].get("beleg_id"),parent=self)
                # Fachliche Zuordnung allein ist kein Absendernachweis.
                hinweis=QLabel("Absender bleibt ungeprüft.")
                dlg.layout().insertWidget(0,hinweis)
                if dlg.exec()!=QDialog.Accepted:return
                if dlg.selected is not None:ziel=str(dlg.selected["id"])
            if (self.ctx!=origin or self._generation!=generation or not self._can_assign_record()
                    or self._row_key(self._row())!=rowkey):return
            mail.guard_company(self.app,scope,"akt_kommunikation_zuordnen")
            dienst.zuordnen(profil,row["_fach"]["id"],ziel,scope=scope,erwartet=erwartet)
        except (ValueError,RuntimeError,OSError) as exc:
            self.status.setText(str(exc));return
        self._show_headers()
        self.status.setText("Zuordnung gespeichert. Der Reisebeleg wurde nicht geändert.")

    def reise_hinweise_aktualisieren(self):
        if self._can("tab_kommunikation") and self.ctx:
            # Never rebuild a live Qt tree twice for the same metadata.
            # Opening an incoming message can hand back an already known
            # Fachrecord; a paint/selection callback may still hold its item.
            if self._fach_zeilen()!=self._sichtbare_headers:
                self._show_headers(behalten=True)

    def _show_headers(self,*_,behalten=False):
        zeile_alt=self._row() if behalten else None
        index_alt=self._row_key(zeile_alt)
        scroll=self.messages.verticalScrollBar().value()
        self.messages.blockSignals(True);self.messages.clear()
        if not behalten:self._clear_preview()
        self.messages.setRootIsDecorated(self.threads.isChecked())
        filt=self.filter.currentData()
        kat=self.kategorie.currentData()
        self._sichtbare_headers=self._fach_zeilen()
        self._row_index={self._row_key(r):r for r in self._sichtbare_headers}
        names={a["id"]:a["name"] or a["address"] for a in self._view_accounts()}
        items=[]
        for m in sorted(self._sichtbare_headers,key=lambda r:self._mail_timestamp(r.get("date","")),reverse=self._newest_first):
            art=self._fach_kategorie(m)
            if self._source is not None:
                query=self.search.text().strip().casefold()
                # Provider-filtered history can match To even though list headers
                # intentionally do not contain the recipient. Do not lose true hits.
                provider_match=m.get("_server_history_page") and m.get("_server_history_query","").casefold()==query
                if query and not provider_match and query not in " ".join(str(m.get(k,"")) for k in ("subject","from","to","_server_archive","_server_state")).casefold():continue
            if self._fach_nummer:
                fach=(m.get("_fach") or {}).get("nummer")
                if fach and fach.casefold()!=self._fach_nummer:continue
                if not fach and self._fach_nummer not in m.get("subject","").casefold():continue
            if kat!="all" and not (art==kat or (kat=="reise" and art=="klaerung")):continue
            if m.get("_fach_only") and self.search.text().strip():
                if self.search.text().strip().casefold() not in (m.get("subject","")+" "+m.get("from","")).casefold():continue
            if (filt=="unread" and m["seen"] or filt=="flagged" and not m["flagged"] or filt=="attachment" and not m["attach"]):continue
            state=("★" if m["flagged"] else "●" if not m["seen"] else "")
            if m["attach"]:state+=" •"
            try:date=datetime.fromisoformat(m["date"]).astimezone().strftime("%d.%m.%y %H:%M")
            except Exception:date=str(m.get("date",""))[:16]
            peer=m["to"] if self._type(m) in ("sent","drafts") else m["from"]
            if m.get("_server_sent") and not peer:
                peer="Empfänger nicht im To-Kopf" if m.get("_server_recipient_checked") else "Empfänger in Vorschau"
                parsed=[];short=peer
            else:
                parsed=getaddresses([peer]);short=", ".join(name or addr for name,addr in parsed) or peer
            row=QTreeWidgetItem([short,m["subject"] or "(Ohne Betreff)",short,date,names.get(m["account"],"")]);row.setData(0,ROLE,m)
            identity=(parsed[0][1] if parsed else short) or short
            initials="".join(word[0].upper() for word in short.split()[:2] if word) or "?"
            summary=self._snippets.get(self._row_key(m)) or (("Anhang · " if m.get("attach") else "")+names.get(m["account"],""))
            if m.get("_server_history"):summary=m["_server_state"]+" · "+m["_server_archive"]
            elif m.get("_server_sent"):summary="Gesendet (IMAP) · "+summary
            elif m.get("_server_compose"):summary="Privater Entwurf · nicht gesendet · "+m["from"]
            if m.get("_flags_unknown"):summary=("Lesestatus im Mailordner · "+summary).rstrip(" ·")
            if self._source is not None:
                move_state=getattr(self,"_server_move_blocked",{}).get((*self._row_key(m),m.get("_server_revision")))
                if move_state:summary=("MOVE-Ausgang ungeklärt" if move_state=="unknown" else "Bereits verschoben")+" · "+summary
            kategorie=self._fach_label(m)
            if kategorie:summary=kategorie+(" · "+summary if summary else "")
            if self._all_firms:summary=m.get("firma","")+" · "+summary
            row.setData(0,CARD,{"identity":identity,"initials":initials,"sender":short,"date":self._short_date(m.get("date","")),"seen":bool(m.get("seen")),"flagged":bool(m.get("flagged")),"subject":m["subject"] or "(Ohne Betreff)","summary":summary,"account":m["account"]})
            row.setToolTip(0,short+"\n"+(m["subject"] or "(Ohne Betreff)")+"\n"+date+("\nFirma: "+m.get("firma","") if self._all_firms else ""))
            if not m["seen"]:
                for i in range(5):font=row.font(i);font.setBold(True);row.setFont(i,font)
            for i in range(1,5):row.setToolTip(i,row.text(i))
            row.setToolTip(2,peer)
            items.append((m,row))
        if self.threads.isChecked():
            # Group only explicit RFC Message-ID/In-Reply-To relationships
            # within the same account and loaded mailbox result.
            groups={}
            known={(m["account"],m.get("message_id")):m for m,_ in items if m.get("message_id")}
            for m,row in items:
                account=m["account"];root=m.get("message_id") or str(m["uid"]);seen=set()
                current=m
                while root not in seen:
                    seen.add(root)
                    parent=next((x for x in current.get("in_reply_to") or [] if (account,x) in known),"")
                    if not parent or parent in seen:break
                    root=parent;current=known[(account,root)]
                key=(account,root)
                if key in groups:groups[key].addChild(row)
                else:self.messages.addTopLevelItem(row);groups[key]=row
        else:
            for _,row in items:self.messages.addTopLevelItem(row)
        if behalten:
            aktuell=next(((r,i) for r,i in items if self._row_key(r)==index_alt),None)
            if aktuell:
                row,item=aktuell
                if item.parent():item.parent().setExpanded(True)
                self.messages.setCurrentItem(item)
                vorher,neu=self._fach_details(zeile_alt),self._fach_details(row)
                if neu!=vorher:
                    angaben=self.details.text()
                    if vorher and angaben.endswith(vorher):
                        angaben=angaben[:-len(vorher)].rstrip()
                    self.details.setText(angaben+("\n"+neu if neu else ""))
            else:self._clear_preview()
            self.messages.verticalScrollBar().setValue(scroll)
        self.messages.blockSignals(False);self._fit_columns();self._update_list_header();self._buttons()

    def _linked_record_for_row(self,row):
        if self._source is not None:return None,None
        if not row or not self.ctx:return None,None
        if row.get("_fach"):
            return (row["_fach"].get("beleg_id"),row.get("_fach_firma"))
        entry=self._entry(row.get("account"))
        if entry is None:return None,None
        try:
            mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
            return mail.linked_record(entry.scope,entry.real_id,row["folder"],row["validity"],row["uid"]),entry.scope.firma
        except (mail.MailError,OSError,ValueError):return None,None

    def _update_linked_record(self,row):
        from ui.modul_verbindungen import zugelassener_vorgang
        rid,firma=self._linked_record_for_row(row)
        rec=zugelassener_vorgang(self.app,rid,firma,current_only=False)
        self.links.setText("Vorgang: "+str(rec.get("rechnungsnummer") or rec.get("typ") or rid) if rec else "")
        self.link_open.setVisible(bool(rec));self.link_panel.setVisible(bool(rec))
        return rec

    def _open_linked_record(self):
        if self._source is not None:
            from ui.aerion_server_binding import preview
            return preview(self)
        from ui.modul_verbindungen import vorgang_oeffnen
        rid,firma=self._linked_record_for_row(self._row())
        if not rid:return
        if not vorgang_oeffnen(self.app,rid,firma):
            self.status.setText("Vorgang nicht sichtbar. Bitte Firma, Betriebsmodus und Berechtigungen prüfen.")

    def _selection(self,item,old):
        if self._source is not None:
            from ui.aerion_server_binding import select
            return select(self)
        self._read_serial+=1;serial=self._read_serial;self._pending_read=None
        self._clear_preview();row=self._row()
        if not row or not self._can("akt_mail_lesen"):self._buttons();return
        if row.get("_fach_only"):
            scope=mail.scope_for_company(self.app,row.get("_fach_firma") or "")
            if not scope:return
            self.preview_stack.setCurrentIndex(1)
            self.subject.setText(row["subject"])
            self.details.setText("Von: "+row["from"]+"\n"+self._fach_details(row))
            key=(row["_fach_firma"],row["_fach"]["id"])
            self.body.render_mail({"body":self._fach_texte.get(key) or "Keine Textvorschau vorhanden. Bei Bedarf erneut abrufen."},False)
            self._update_linked_record(row)
            self._buttons()
            return
        entry=self._entry(row["account"])
        if not entry:return
        s=entry.scope;actual=entry.real_id
        try:mail.guard_company(self.app,s,"akt_mail_lesen")
        except mail.MailError:return
        self.preview_stack.setCurrentIndex(1);self.subject.setText(row["subject"] or "(Ohne Betreff)");self.details.setText(row["from"])
        if hinweis:=self._fach_details(row):self.details.setText(row["from"]+"\n"+hinweis)
        ref={k:row[k] for k in ("account","folder","validity","uid")}
        def done(result):
            if serial!=self._read_serial or self._row_key(self._row())!=self._row_key(row):return
            try:mail.guard_company(self.app,s,"akt_mail_lesen")
            except mail.MailError:self._clear_preview();return
            try:m=dict(result[2])
            except Exception:self.status.setText("Nachricht konnte nicht sicher gelesen werden.");return
            m["raw"]=result[0]["raw"]
            self._message=m;self._reference=ref
            if not m.get("encrypted") and m.get("body"):
                self._snippets[self._row_key(row)]=" ".join(m["body"].split())[:220]
                current=self.messages.currentItem()
                if current:
                    card=current.data(0,CARD) or {};card["summary"]=(entry.scope.firma+" · " if self._all_firms else "")+(self._fach_label(row)+" · " if self._fach_label(row) else "")+self._snippets[self._row_key(row)];current.setData(0,CARD,card)
            self.attachment_panel.setVisible(bool(m["attachments"]))
            self.subject.setText(m["subject"] or "(Ohne Betreff)")
            self.details.setText(("Firma: "+s.firma+"\n" if self._all_firms else "")+"Von: "+m["from"]+"\nAn: "+m["to"]+("\nCc: "+m["cc"] if m["cc"] else "")+"\n"+"Datum: "+m["date"]+("\n"+m["security_notice"] if m.get("security_notice") else "")+
                                 ("\n"+self._fach_details(row) if self._fach_details(row) else ""))
            self._display_body()
            for file in m["attachments"]:self.attachments.addItem(f'{file["name"]} · {len(file["data"])//1024:,} KB')
            self._update_linked_record(row)
            self.status.setText("Lokale Mailkopie." if result[1] else "Nachricht geladen.");self._buttons()
            if len(result)>3 and result[3]:
                # Run after the current read/selection event, not while the
                # native view's item is still in a selection/paint callback.
                def aktualisieren():
                    if not isValid(self) or not self.ctx or self.ctx!=s:return
                    update=getattr(self.app,"_reisehinweise_aktualisieren",None)
                    if callable(update):update(force=True)
                    else:self.reise_hinweise_aktualisieren()
                QTimer.singleShot(0,self,aktualisieren)
        stop=self._stop
        from services import reise_kommunikation as dienst
        geteilt=set()
        fach_kandidat=ref["folder"].upper()=="INBOX" and self._fach_kategorie(row)!="sonstige"
        if fach_kandidat:
            try:
                konto=dienst.native_konto(entry.account)
                geteilt={sc.firma for sc in mail.company_scopes(self.app)
                         if sc.firma!=s.firma and any(dienst.native_konto(a)==konto
                                                     for a in mail.accounts(sc))}
            except (ValueError,RuntimeError,OSError,KeyError):
                fach_kandidat=False
        def load():
            if stop.is_set():raise mail.MailError("scope","Veralteter Mailabruf verworfen.")
            from services import aerion_crypto as crypto
            try:raw=local.cached_read(s,actual,ref["folder"],ref["validity"],ref["uid"],expected_key=entry.account["key"])
            except mail.MailError:raw=None
            if raw is not None:offline=True
            else:raw,offline=local.read(s,actual,ref["folder"],ref["validity"],ref["uid"],call=mail.call,active=lambda:not stop.is_set(),expected_key=entry.account["key"])
            fach=None
            if not offline and not stop.is_set() and fach_kandidat:
                try:
                    account=entry.account
                    try:zeit=datetime.fromisoformat(str(row.get("date") or ""))
                    except (ValueError,TypeError):zeit=None
                    fach=dienst.native_verbuchen(s,account,ref["validity"],ref["uid"],
                        base64.b64decode(raw["raw"],validate=True),zeit,
                        active=lambda:not stop.is_set(),shared_firms=geteilt,folder=ref["folder"],header=row)
                except (ValueError,RuntimeError,OSError,KeyError):
                    # Der gleiche Mailinhalt bleibt auch bei nicht
                    # möglicher Fachzuordnung normal lesbar.
                    pass
            if stop.is_set():raise mail.MailError("scope","Veralteter Mailabruf verworfen.")
            return raw,offline,crypto.open_message(s,actual,raw["raw"]),fach
        key=self._row_key(row)
        cached=self._ram_messages.get(key)
        if cached is not None:
            done(cached);return
        self.status.setText("Nachricht wird geladen …")
        # A local disk hit must not wait behind an obsolete slow network read.
        try:cached_raw=local.cached_read(s,actual,ref["folder"],ref["validity"],ref["uid"],expected_key=entry.account["key"])
        except mail.MailError:cached_raw=None
        if cached_raw is not None:
            generation=self._generation;ctx=self.ctx
            def cache_work():
                if stop.is_set():raise mail.MailError("scope","Veralteter Mailabruf verworfen.")
                from services import aerion_crypto as crypto
                return cached_raw,True,crypto.open_message(s,actual,cached_raw["raw"]),None
            def cache_finished(result,error):
                if generation!=self._generation or mail.scope(self.app)!=ctx:return
                if not mail.darf(self.app,"akt_mail_lesen"):self.privacy_changed();return
                try:mail.guard_company(self.app,s,"akt_mail_lesen")
                except mail.MailError:return
                if not error:
                    self._remember_mail(key,result)
                    if serial==self._read_serial:done(result)
                elif serial==self._read_serial:self.status.setText(str(error))
            run_job(self,cache_work,cache_finished)
            return
        self._pending_read=(self._generation,serial,key,load,done)
        self._start_read()

    def _remember_mail(self,key,result):
        if len(result[0].get("raw",""))>4_000_000:return
        self._ram_messages.pop(key,None)
        self._ram_messages[key]=result
        while len(self._ram_messages)>12 or sum(len(r[0].get("raw","")) for r in self._ram_messages.values())>24_000_000:
            self._ram_messages.pop(next(iter(self._ram_messages)))

    def _start_read(self):
        if self._read_active or not self._pending_read:return
        generation,serial,key,work,done=self._pending_read;self._pending_read=None
        self._read_active=True;ctx=self.ctx
        def finish(result,error):
            if generation!=self._generation or mail.scope(self.app)!=ctx:return
            self._read_active=False
            if not mail.darf(self.app,"akt_mail_lesen"):self.privacy_changed();return
            entry=self._entry(key[0])
            if not entry:self._start_read();return
            try:mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
            except mail.MailError:self._start_read();return
            if not error:
                self._remember_mail(key,result)
                if serial==self._read_serial:done(result)
            elif serial==self._read_serial:self.status.setText(str(error))
            self._start_read()
        run_job(self,work,finish)

    def _mark_read(self,row):
        if self._source is not None:
            from ui.aerion_server_binding import mark_displayed
            return mark_displayed(self,row)
        if not row or row.get("_fach_only") or (row.get("seen") and not row.get("_flags_unknown")) or not self.ctx:return
        if not self._can("akt_mail_lesen") or not self._can("akt_mail_verwalten"):return
        key=self._row_key(row)
        if key in self._seen_pending or key in self._seen_confirmed:return
        entry=self._entry(row["account"])
        if not entry:return
        try:
            mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
            mail.guard_company(self.app,entry.scope,"akt_mail_verwalten")
        except mail.MailError:return
        self._seen_pending.add(key)
        self._seen_queue.append((key,dict(row)))
        self._start_seen()

    def _start_seen(self):
        # Rapid navigation can enqueue many real clicks, but only one
        # server status worker may be in flight. No thread-pool flood.
        if self._seen_active or not self._seen_queue:return
        while self._seen_queue:
            key,row=self._seen_queue.popleft()
            if not self.ctx or not mail.darf(self.app,"akt_mail_lesen") or not mail.darf(self.app,"akt_mail_verwalten") or mail.scope(self.app)!=self.ctx:
                self._seen_pending.discard(key)
                continue
            entry=self._entry(row["account"])
            if not entry:
                self._seen_pending.discard(key);continue
            try:
                mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
                mail.guard_company(self.app,entry.scope,"akt_mail_verwalten")
            except mail.MailError:
                self._seen_pending.discard(key);continue
            break
        else:return
        generation=self._generation;stop=self._stop;ctx=self.ctx
        self._seen_active=True
        def work():
            if stop.is_set():return False
            mail.call(entry.scope,entry.real_id,"flag",folder=row["folder"],validity=row["validity"],uid=row["uid"],flag="seen",enable=True,expected_key=entry.account["key"])
            try:
                if not stop.is_set():local.cache_seen(entry.scope,entry.real_id,row["folder"],row["validity"],row["uid"],expected_key=entry.account["key"])
            except (mail.MailError,OSError):pass
            return True
        def done(result,error):
            if generation!=self._generation or mail.scope(self.app)!=ctx:return
            self._seen_active=False;self._seen_pending.discard(key)
            try:
                mail.guard_company(self.app,entry.scope,"akt_mail_lesen")
                if error or not result:
                    if self._row_key(self._row())==key:self.status.setText("Lesestatus konnte nicht bestätigt werden.")
                    return
                self._seen_confirmed.add(key)
                for record in self._headers+self._sichtbare_headers:
                    if self._row_key(record)==key:record["seen"]=True
                iterator=QTreeWidgetItemIterator(self.messages)
                while (item:=iterator.value()) is not None:
                    record=item.data(0,ROLE) or {}
                    if self._row_key(record)==key:
                        record["seen"]=True;item.setData(0,ROLE,record)
                        card=item.data(0,CARD) or {};card["seen"]=True;item.setData(0,CARD,card)
                        for i in range(5):font=item.font(i);font.setBold(False);item.setFont(i,font)
                        break
                    iterator+=1
                self._record_counts();self._update_list_header();self._buttons()
            except mail.MailError:return
            finally:self._start_seen()
        run_job(self,work,done)

    def _display_body(self,*_):
        if not self._message or not hasattr(self,"body"):return
        formatted=self.formatted.isChecked() and bool(self._message.get("html"))
        self.body.render_mail(self._message,formatted)
        self.image_notice.setVisible(formatted and bool(self._message.get("blocked_images")))

    def _open_link(self,url):
        if not self._can("akt_mail_lesen") or url.scheme() not in ("https","http") or not url.host() or url.userInfo():return
        if QMessageBox.question(self,"Externen Link öffnen",f"Diese Adresse im Browser öffnen?\n{url.toDisplayString()}",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes and self._can("akt_mail_lesen"):
            QDesktopServices.openUrl(url)

    def _export_eml(self,*_):
        if self._source is not None:return
        if not self._can("akt_mail_lesen") or self._message is None:return
        raw=self._message.get("raw")
        path,_=QFileDialog.getSaveFileName(self,"Nachricht exportieren","Nachricht.eml","E-Mail (*.eml)")
        if path and raw and self._can("akt_mail_lesen"):
            try:Path(path).write_bytes(base64.b64decode(raw,validate=True));self.status.setText("Nachricht exportiert.")
            except (OSError,ValueError):self.status.setText("Export fehlgeschlagen.")

    def _download(self,*_):
        if self._source is not None:
            from ui.aerion_server_binding import download
            return download(self)
        if not self._can("akt_mail_lesen") or self._message is None:return
        i=self.attachments.currentRow()
        if i<0:return
        item=self._message["attachments"][i]
        filename,_=QFileDialog.getSaveFileName(self,"Anhang speichern",item["name"])
        if filename and self._can("akt_mail_lesen"):
            try:Path(filename).write_bytes(item["data"]);self.status.setText("Anhang gespeichert.")
            except OSError:self.status.setText("Anhang konnte nicht gespeichert werden.")

    def _selected_rows(self):
        memo=self._button_snapshot
        if memo is not None and "selected" in memo:return memo["selected"]
        keys={self._row_key(i.data(0,ROLE)) for i in self.messages.selectedItems()}
        if len(keys)==1:
            row=self._row_index.get(next(iter(keys)))
            rows=[row] if row else []
        elif keys:rows=[r for r in self._sichtbare_headers if self._row_key(r) in keys]
        else:rows=[]
        if not rows:
            row=self._row()
            rows=[row] if row else []
        if any(r.get("_fach_only") for r in rows):rows=[]
        if memo is not None:memo["selected"]=rows
        return rows

    def _message_menu(self,pos):
        if self._source is not None:
            if self._server_detail:
                menu=QMenu(self);menu.addAction("Belegvorschau",self._open_linked_record);menu.exec(self.messages.viewport().mapToGlobal(pos))
            elif self._row() and self._row().get("_server_compose"):
                from ui.server_compose_binding import can_edit,open_composer
                menu=QMenu(self);action=menu.addAction("Entwurf bearbeiten",lambda:open_composer(self,edit=True));action.setEnabled(can_edit(self));menu.exec(self.messages.viewport().mapToGlobal(pos))
            elif self._row():
                from ui.aerion_server_binding import can_mark,toggle_seen
                menu=QMenu(self);action=menu.addAction("Gelesen/Ungelesen",lambda:toggle_seen(self));action.setEnabled(can_mark(self,self._selected_rows()))
                from ui.server_mail_move_binding import can_move,move
                menu.addAction("Verschieben",lambda:move(self)).setEnabled(can_move(self))
                menu.addAction("In Papierkorb",lambda:move(self,"trash")).setEnabled(can_move(self,"trash"))
                from ui.server_mail_public_pdf import can_attach,attach
                action=menu.addAction("Als Anhang",lambda:attach(self));action.setEnabled(can_attach(self))
                menu.exec(self.messages.viewport().mapToGlobal(pos))
            return
        row=self._row()
        if not row:return
        menu=QMenu(self)
        if self._linked_record_for_row(row)[0]:
            menu.addAction("Vorgang öffnen",self._open_linked_record)
        if row.get("_fach"):
            if self._can_assign_record():
                menu.addAction("Reiseplanung zuordnen …",lambda:self._fach_zuordnung(row))
                if row["_fach"].get("beleg_id"):
                    menu.addAction("Reisezuordnung aufheben",lambda:self._fach_zuordnung(row,aufheben=True))
        elif self._fach_kategorie(row)=="klaerung" and self._can("tab_kommunikation"):
            menu.addAction("Reise-Rückmeldungen abrufen",self._fach_abrufen)
        if row.get("_fach_only"):
            menu.addAction("Reise-Rückmeldungen abrufen",self._fach_abrufen)
            menu.exec(self.messages.viewport().mapToGlobal(pos));return
        attachment=menu.addAction("Als Anhang",self._mail_als_anhang);attachment.setEnabled(self._mail_can_attach())
        for text,slot in (("Antworten",lambda:self._reply(False)),("Allen antworten",lambda:self._reply(True)),("Weiterleiten",self._forward)):
            act=menu.addAction(text,slot);act.setEnabled(self._can("akt_mail_senden") and self._message is not None and len(self._selected_rows())==1)
        menu.addSeparator()
        for text,slot in (("Gelesen/Ungelesen",lambda:self._flag("seen")),("Markieren",lambda:self._flag("flagged")),("Archivieren",lambda:self._move_type("archive")),("In Papierkorb",lambda:self._move_type("trash")),("Verschieben",self._move_dialog)):
            act=menu.addAction(text,slot);act.setEnabled(self._can("akt_mail_verwalten") and not self._offline)
        copy=menu.addAction("In Ordner kopieren",self._copy_dialog);copy.setEnabled(self._can("akt_mail_verwalten") and not self._offline)
        delete=menu.addAction("Endgültig löschen",self._delete_trash);delete.setEnabled(self._can("akt_mail_verwalten") and not self._offline and all(self._type(r)=="trash" for r in self._selected_rows()))
        menu.exec(self.messages.viewport().mapToGlobal(pos))

    def _copy_dialog(self):
        rows=self._selected_rows()
        if not rows or len({r["account"] for r in rows})!=1:return
        options=[f["name"] for f in self._get_folders(rows[0]["account"]) if "\\Noselect" not in (f.get("attributes") or []) and all(r["folder"]!=f["name"] for r in rows)]
        if not options:self.status.setText("Bitte zuerst die Ordner aktualisieren.");return
        dest,ok=QInputDialog.getItem(self,"Nachrichten kopieren","Zielordner:",options,0,False)
        if ok:self._batch(rows,"copy",lambda r:{"destination":dest},lambda r:None,"Nachrichten werden kopiert …")

    def _delete_trash(self):
        rows=self._selected_rows()
        if not rows or any(self._type(r)!="trash" for r in rows) or not self._can("akt_mail_verwalten") or self._offline:return
        if QMessageBox.warning(self,"Endgültig löschen",f"{len(rows)} Nachricht(en) unwiderruflich aus dem Papierkorb löschen?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        self._batch(rows,"delete_trash",lambda r:{},lambda r:self._headers.remove(r) if r in self._headers else None,"Nachrichten werden endgültig gelöscht …")

    def _batch(self,rows,op,payload,success,label):
        if self._offline or not self._can("akt_mail_verwalten"):return
        entries=dict(self._entries);stop=self._stop
        def work():
            done=[];failed=0
            for row in rows:
                if stop.is_set():break
                try:
                    entry=company_view.resolve(entries,row["account"])
                    args=payload(row)
                    company_view.operate(entries,row["account"],op,call=mail.call,folder=row["folder"],validity=row["validity"],uid=row["uid"],**args)
                    done.append(row)
                    if op=="flag" and args.get("flag")=="seen":
                        try:local.cache_seen(entry.scope,entry.real_id,row["folder"],row["validity"],row["uid"],args["enable"],expected_key=entry.account["key"])
                        except (mail.MailError,OSError):pass
                    else:local.clear(entry.scope,entry.account["key"])
                except (mail.MailError,OSError):failed+=1
            return done,failed
        def finished(result):
            completed,failed=result
            for row in completed:success(row)
            if not self.search.text().strip():self._record_counts()
            self._show_headers();self.status.setText(f"{len(completed)} erfolgreich · {failed} Fehler/unklar. Bei Fehlern vor erneutem Versuch aktualisieren.")
        self._run(work,finished,label,"akt_mail_verwalten")

    def _flag(self,flag):
        if self._source is not None:
            if flag=="seen":
                from ui.aerion_server_binding import toggle_seen
                return toggle_seen(self)
            return
        rows=self._selected_rows()
        if not rows:return
        if any(r.get("_flags_unknown") for r in rows):
            self.status.setText("Lesestatus/Markierung bitte im ursprünglichen Mailordner ändern.");return
        if flag=="seen" and any(self._row_key(r) in self._seen_pending for r in rows):
            self.status.setText("Lesestatus wird noch aktualisiert. Bitte gleich erneut versuchen.");return
        enable=not all(r[flag] for r in rows)
        if flag=="seen":
            for row in rows:self._seen_confirmed.discard(self._row_key(row))
        self._batch(rows,"flag",lambda r:{"flag":flag,"enable":enable},lambda r:r.update({flag:enable}),"Status wird aktualisiert …")

    def _get_folders(self,a):return self._folders.get(a) or []

    def _move_type(self,typ):
        rows=self._selected_rows()
        if not rows:return
        dests={}
        for r in rows:
            dest=next((x["name"] for x in self._get_folders(r["account"]) if x["type"]==typ),"")
            if not dest:
                if len(rows)==1:self._move_dialog(typ)
                else:self.status.setText("Bitte zuerst alle Kontoordner aktualisieren.")
                return
            dests[r["account"]]=dest
        if QMessageBox.question(self,"Nachrichten verschieben",f"{len(rows)} Nachricht(en) verschieben?",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        self._batch(rows,"move",lambda r:{"destination":dests[r["account"]]},lambda r:self._headers.remove(r) if r in self._headers else None,"Nachrichten werden verschoben …")

    def _move_dialog(self,typ=None):
        row=self._row()
        if row is None:return
        auswahl=self._selected_rows()
        auswahl_keys={self._row_key(r) for r in auswahl};generation=self._generation;ctx=self.ctx
        if len({r["account"] for r in auswahl})>1:self.status.setText("Zum freien Verschieben nur Nachrichten desselben Kontos auswählen.");return
        def choose(folders):
            if generation!=self._generation or ctx!=self.ctx or auswahl_keys!={self._row_key(r) for r in self._selected_rows()}:
                self.status.setText("Auswahl wurde geändert. Bitte Verschieben erneut starten.");return
            self._folders[row["account"]]=folders
            options=[f["name"] for f in folders if f["name"]!=row["folder"] and "\\Noselect" not in (f.get("attributes") or [])]
            if typ:
                preferred=[f["name"] for f in folders if f["type"]==typ]
                if preferred and preferred[0] in options:options.remove(preferred[0]);options.insert(0,preferred[0])
            if not options:self.status.setText("Kein Zielordner verfügbar.");return
            name,ok=QInputDialog.getItem(self,"Nachricht verschieben","Zielordner:",options,0,False)
            if ok:self._move(row,name,expected_keys=auswahl_keys,generation=generation,ctx=ctx)
        folders=self._get_folders(row["account"])
        if folders:choose(folders)
        else:
            entries=dict(self._entries);self._run(lambda:company_view.operate(entries,row["account"],"folders",call=mail.call),choose,"Ordner werden abgerufen …","akt_mail_verwalten")

    def _move(self,row,dest,*,expected_keys=None,generation=None,ctx=None):
        rows=self._selected_rows()
        def unveraendert():
            return (expected_keys is None or expected_keys=={self._row_key(r) for r in self._selected_rows()}) and (generation is None or generation==self._generation and ctx==self.ctx)
        if not unveraendert():
            self.status.setText("Auswahl wurde geändert. Bitte Verschieben erneut starten.");return
        if not self._can("akt_mail_verwalten") or self._offline or not rows:return
        if any(r["account"]!=row["account"] for r in rows):return
        if QMessageBox.question(self,"Nachrichten verschieben",f'{len(rows)} Nachricht(en) nach "{dest}" verschieben?',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if not unveraendert():
            self.status.setText("Auswahl wurde geändert. Bitte Verschieben erneut starten.");return
        self._batch(rows,"move",lambda r:{"destination":dest},lambda r:self._headers.remove(r) if r in self._headers else None,"Nachrichten werden verschoben …")

    def _create_folder(self,*_):
        a=self._account()
        if not a:return
        name,ok=QInputDialog.getText(self,"Ordner anlegen","Ordnername:")
        if ok and name.strip():
            entries=dict(self._entries)
            self._run(lambda:company_view.operate(entries,a["id"],"folder_create",call=mail.call,folder=name.strip()),lambda _:self._folder_refresh(),"Ordner wird angelegt …","akt_mail_verwalten")

    def _rename_folder(self,*_):
        a=self._account();ref=self._folder()
        if not a or not ref.get("folder"):return
        name,ok=QInputDialog.getText(self,"Ordner umbenennen","Neuer Ordnername:",text=ref["folder"])
        if ok and name.strip() and name!=ref["folder"]:
            entries=dict(self._entries)
            self._run(lambda:company_view.operate(entries,a["id"],"folder_rename",call=mail.call,folder=ref["folder"],destination=name.strip()),lambda _:self._folder_refresh(),"Ordner wird umbenannt …","akt_mail_verwalten")

    def _open_firm_mail_panel(self,*_):
        if not self._can("akt_mail_konten"):return
        account=self._account();name=account["firma"] if account else self.ctx.firma
        settings=getattr(self.app,"settings_tab",None);firma=getattr(settings,"firma",None)
        shell=getattr(self.app,"tabs",None)
        if not mail.darf(self.app,"tab_einstellungen") or firma is None or shell is None:
            self._account_dialog();return
        if not firma.detail_edit_mode.pruefe_verlassen(firma):return
        profile,version=firma.repo.hole(name)
        if not profile:return
        # Editing a profile is distinct from activating it in the main shell.
        navigate=getattr(shell,"unterseite_oeffnen",None)
        if not callable(navigate) or not navigate("Einstellungen","Firma & Logo"):
            self._account_dialog();return
        firma._formular_laden(profile,version);firma._liste_anzeigen()
        firma.detail_tabs.setCurrentWidget(firma.mail_panel)
        if firma.detail_manager.separat():firma.detail_manager.oeffnen(force=True)

    def _accounts_menu(self,*_):
        if self._source is not None:
            from ui.aerion_server_binding import accounts_menu
            return accounts_menu(self)
        menu=QMenu(self)
        settings=self._can("akt_mail_konten")
        menu.addAction("Mailkonten im Firmenprofil",self._open_firm_mail_panel).setEnabled(settings)
        menu.addAction("Konto hinzufügen",lambda:self._account_dialog()).setEnabled(settings)
        account=self._account()
        menu.addSeparator()
        menu.addAction("Ordner anlegen",self._create_folder).setEnabled(bool(account) and self._can("akt_mail_verwalten"))
        menu.addAction("Ordner umbenennen",self._rename_folder).setEnabled(bool(account and (self._folder() or {}).get("folder")) and self._can("akt_mail_verwalten"))
        menu.addAction("Konten / Ordner aktualisieren",self._folder_refresh).setEnabled(self._can("akt_mail_lesen") and bool(self._view_accounts()))
        menu.addSeparator()
        edit=menu.addAction("Konto bearbeiten",lambda:self._account_dialog(account));edit.setEnabled(bool(account) and settings)
        rem=menu.addAction("Konto entfernen",self._remove_account);rem.setEnabled(bool(account) and settings)
        check=menu.addAction("Verbindung testen",self._test_account);check.setEnabled(bool(account) and settings)
        menu.addSeparator();menu.addAction("Mailversand / Outlook-Alternative",self._routing_dialog).setEnabled(settings)
        menu.addAction("Versandverlauf",self._journal_dialog)
        menu.addAction("Reise-Vertragsannahmen",self._reise_vertraege).setEnabled(self._can("akt_mail_lesen") and self._can("akt_auftraege_workflow"))
        menu.addSeparator();menu.addAction("Offline und Abrufintervall",self._offline_dialog).setEnabled(settings)
        sync=menu.addAction("Offline-Kopien abrufen",self._sync_offline);sync.setEnabled(bool(account) and local.prefs(self._entry(account["id"]).scope)[0])
        menu.addAction("Lokale Mailkopien löschen",self._clear_cache)
        menu.addSeparator();menu.addAction("Adressbuch",lambda:self._local_records("contacts"))
        menu.addAction("Textvorlagen",lambda:self._local_records("templates"))
        menu.addAction("CardDAV-Adressbuch abrufen",lambda:self._dav_dialog("contacts"))
        menu.addAction("CalDAV-Kalender abrufen",lambda:self._dav_dialog("calendar"))
        menu.addAction("Kalender / ICS",self._calendar_dialog)
        action=menu.addAction("Schlüssel und Zertifikate",self._crypto_dialog);action.setEnabled(bool(account) and settings)
        menu.exec(self.account_btn.mapToGlobal(self.account_btn.rect().bottomLeft()))

    def _offline_dialog(self):
        if not self._can("akt_mail_konten"):return
        d=QDialog(self);d.setWindowTitle("Mail-Abruf und Cache-Modus · "+self.ctx.firma)
        form=QFormLayout(d);enabled,minutes=local.prefs(self.ctx)
        check=QCheckBox("Schneller Cache-Modus / Offline: verschlüsselte lokale Mailkopien");check.setChecked(enabled)
        interval=QComboBox()
        for m in (0,1,5,10,15,30,60):interval.addItem("Manuell" if not m else f"Alle {m} Minuten",m)
        interval.setCurrentIndex(interval.findData(minutes))
        form.addRow("Cache-Modus:",check);form.addRow("Hintergrundabruf Posteingänge:",interval)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);buttons.accepted.connect(d.accept);buttons.rejected.connect(d.reject);form.addRow(buttons)
        ctx=self.ctx
        if d.exec() and self.ctx==ctx and self._can("akt_mail_konten"):
            try:
                local.configure(ctx,check.isChecked(),interval.currentData())
                self._set_interval();self.status.setText("Mail-Abruf eingestellt.")
                # Explicit activation should populate the encrypted inbox cache
                # now (including when the optional recurring interval is off),
                # without changing the user’s current folder or company.
                if check.isChecked() and not enabled:
                    if (self._folder() or {}).get("all") and not self._all_firms:self._refresh_messages()
                    else:self._auto_refresh()
            except mail.MailError as e:self.status.setText(str(e))

    def _sync_offline(self):
        if self._source is not None:return False
        a=self._account();entry=self._entry(a["id"]) if a else None;stop=self._stop
        if not entry or not self._can("akt_mail_lesen"):return
        s=entry.scope
        if QMessageBox.question(self,"Offline-Kopien abrufen","Bis zu 50 aktuelle Nachrichten je Ordner dieses Kontos verschlüsselt lokal speichern? Der Gesamtabruf ist begrenzt.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        self._run(lambda:local.sync(s,entry.real_id,lambda:not stop.is_set(),call=mail.call),lambda r:self.status.setText(f"{r[0]} Mailkopien gespeichert, {r[1]} übersprungen"+(" · Teilergebnis" if r[2] else "")),"Offline-Kopien werden abgerufen …")

    def _clear_cache(self):
        if not self._can("akt_mail_konten"):return
        if QMessageBox.question(self,"Lokale Kopien löschen","Alle Offline-Mailkopien dieses Benutzers und dieser Firma löschen? Servernachrichten bleiben erhalten.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            local.clear(self.ctx);self._ram_messages.clear();self.status.setText("Lokale Mailkopien gelöscht.")

    def _crypto_dialog(self):
        a=self._account()
        if not a or not self._can("akt_mail_konten"):return
        from ui.aerion_crypto_dialog import CryptoKeysDialog
        entry=self._entry(a["id"])
        if not entry:return
        d=CryptoKeysDialog(self,entry.scope,entry.account,scope_access=lambda:self._all_firms and self._entry(a["id"]) is not None);self._aux_dialog=d
        try:d.exec()
        finally:self._aux_dialog=None

    def _dav_dialog(self,kind):
        if not self._can("akt_mail_konten"):return
        from ui.aerion_dav_dialog import DavSettings
        from services import aerion_dav as dav
        ctx=self.ctx
        try:d=DavSettings(self,ctx,kind)
        except mail.MailError as e:self.status.setText(str(e));return
        self._aux_dialog=d
        try:accepted=d.exec()
        finally:self._aux_dialog=None
        if not accepted or ctx!=self.ctx or not self._can("akt_mail_konten"):return
        cfg=d.values();d.password.clear();remember=d.remember.isChecked()
        def work():
            data=dav.report(cfg["url"],cfg["user"],cfg["password"],kind)
            return dav.contacts(data) if kind=="contacts" else dav.events(data)
        def done(rows):
            try:
                local.put(ctx,"dav_data",kind,rows)
                if remember:local.put(ctx,"dav_config",kind,cfg)
                else:local.delete(ctx,"dav_config",kind)
                self.status.setText(f"{len(rows)} Einträge abgerufen · nur lesend")
            except mail.MailError as e:self.status.setText(str(e))
        self._run(work,done,"DAV-Collection wird abgerufen …","akt_mail_konten")

    def _calendar_dialog(self):
        if self._source is not None:return False
        if not self._can("akt_mail_lesen"):return
        from ui.aerion_dav_dialog import CalendarDialog
        try:
            d=CalendarDialog(self,self.ctx);self._aux_dialog=d
            try:d.exec()
            finally:self._aux_dialog=None
        except mail.MailError as e:self.status.setText(str(e))

    def _local_records(self,kind):
        if not self._can("akt_mail_konten"):return
        from ui.aerion_local_dialog import LocalRecordsDialog
        ctx=self.ctx
        try:
            d=LocalRecordsDialog(self,ctx,kind);self._aux_dialog=d
            try:accepted=d.exec()
            finally:self._aux_dialog=None
            if accepted and self.ctx==ctx and self._can("akt_mail_konten"):local.save_records(ctx,kind,d.rows)
        except mail.MailError as e:self.status.setText(str(e))

    def _account_dialog(self,a=None):
        if not self._can("akt_mail_konten"):return
        active=self.ctx;entry=self._entry(a["id"]) if a else None
        if a and not entry:return
        s=entry.scope if entry else active;ident=entry.real_id if entry else None
        d=AccountDialog(self,entry.account if entry else None);d.setWindowTitle(d.windowTitle()+" · "+s.firma);self._aux_dialog=d
        try:accepted=d.exec()
        finally:self._aux_dialog=None
        if not accepted or self.ctx!=active or not self._can("akt_mail_konten"):return
        try:mail.guard_company(self.app,s,"akt_mail_konten")
        except mail.MailError:return
        values=d.values();pw=d.password.text();d.password.clear()
        def done(account):
            self.accounts_changed();self._tree({"account":self._ui_id(s,account["id"])});self.status.setText("Konto gespeichert · "+s.firma)
        if values.get("oauth_provider"):
            from services import aerion_oauth as oauth
            try:new=mail.normalized_account(s,values,ident);oauth.validate(new)
            except mail.MailError as e:self.status.setText(str(e));return
            generation=self._generation
            def authorized(state):
                if generation!=self._generation or not self._can("akt_mail_konten"):return
                try:mail.guard_company(self.app,s,"akt_mail_konten");done(oauth.save(s,values,ident,state))
                except mail.MailError as e:self.status.setText(str(e))
            self._run(lambda:oauth.authorize(new,pw),authorized,"Anmeldung im Browser abschließen …","akt_mail_konten")
            return
        self._run(lambda:mail.save_account(s,values,pw,ident),done,"Konto wird eingerichtet …","akt_mail_konten")

    def _remove_account(self):
        a=self._account();entry=self._entry(a["id"]) if a else None
        if not entry or not self._can("akt_mail_konten"):return
        if QMessageBox.question(self,"Mailkonto entfernen",f'{a["address"]} aus {entry.scope.firma} entfernen? Servernachrichten bleiben erhalten.',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if self._entry(a["id"])!=entry or not self._can("akt_mail_konten"):return
        def done(_):
            self.accounts_changed();self.status.setText("Kontoverbindung entfernt.")
        def remove():
            mail.remove_account(entry.scope,entry.real_id);local.clear(entry.scope,entry.account["key"])
        self._run(remove,done,"Kontoverbindung wird entfernt …","akt_mail_konten")

    def _test_account(self):
        a=self._account();entry=self._entry(a["id"]) if a else None
        if entry:self._run(lambda:mail.call(entry.scope,entry.real_id,"test"),lambda _:self.status.setText("IMAP- und SMTP-Anmeldung erfolgreich."),"Verbindung wird geprüft …","akt_mail_konten")

    def _reise_vertraege(self):
        if not self._can("akt_mail_lesen") or not self._can("akt_auftraege_workflow"):return
        from core.storage import load_profiles
        profil=next((x for x in load_profiles() if x.get("profil_name")==self.ctx.firma),None)
        if not profil:return
        from ui.reisevertraege_dialog import ReisevertraegeDialog
        dialog=ReisevertraegeDialog(profil,getattr(self.app,"session",None),self)
        dialog.exec()

    def _routing_dialog(self):
        if not self._can("akt_mail_konten"):return
        s=self.ctx;d=QDialog(self);d.setWindowTitle("Mailversand und Outlook · "+self.ctx.firma)
        layout=QFormLayout(d);mode=QComboBox()
        for label,key in (("Outlook / bisheriger Mailclient","outlook"),("Aerion in Sortware","aerion"),("Outlook bevorzugt, Aerion bei fehlender Outlook-Anbindung","outlook_aerion")):
            mode.addItem(label,key)
        acc=QComboBox()
        for a in mail.accounts(s):acc.addItem(a["address"],a["id"])
        backend,ident=mail.preference(s);mode.setCurrentIndex(mode.findData(backend));acc.setCurrentIndex(max(0,acc.findData(ident)))
        layout.addRow("Beleg-E-Mail:",mode);layout.addRow("Aerion-Absender:",acc)
        receive=QComboBox();receive.addItem("Nicht eingerichtet",None)
        for a in mail.accounts(s):receive.addItem("Aerion · "+a["address"],a["id"])
        receive.setCurrentIndex(max(0,receive.findData(mail.receive_preference(s))))
        receive.setToolTip("Zentrales Aerion-Antwortkonto für Reisen. Keine zweite IMAP-Anmeldung.")
        layout.addRow("Fachpostfach-Empfang:",receive)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);buttons.accepted.connect(d.accept);buttons.rejected.connect(d.reject);layout.addRow(buttons)
        if d.exec() and self._can("akt_mail_konten"):
            try:
                mail.set_preference(s,mode.currentData(),acc.currentData())
                mail.bind_receive_preference(self.app,s,receive.currentData())
                self.status.setText("Versand- und Empfangsweg gespeichert.")
            except mail.MailError as e:self.status.setText(str(e))

    def compose(self,account_id=None,**kwargs):
        if not self._can("akt_mail_senden"):return False
        accounts=self._view_accounts()
        if not accounts:
            self.status.setText("Bitte zuerst ein Mailkonto im Firmenprofil einrichten.");return False
        active=self.ctx
        if not account_id:
            a=self._account()
            if a:account_id=a["id"]
            elif self._all_firms:
                options={f'{x["firma"]} · {x["address"]} [{i+1}]':x["id"] for i,x in enumerate(accounts)}
                label,ok=QInputDialog.getItem(self,"Absenderfirma und Konto","Absender:",list(options),0,False)
                if not ok or not self._can("akt_mail_senden"):return False
                account_id=options[label]
            else:account_id=mail.preference(self.ctx)[1] or accounts[0]["id"]
        e=self._entry(account_id)
        if not e:return False
        try:mail.guard_company(self.app,e.scope,"akt_mail_senden")
        except mail.MailError:return False
        folders=self._folders.get(account_id,[])
        kwargs.setdefault("draft_folder",next((f["name"] for f in folders if f["type"]=="drafts"),""))
        kwargs.setdefault("sent_folder",next((f["name"] for f in folders if f["type"]=="sent"),""))
        kwargs.setdefault("lock_identity",bool(kwargs.get("in_reply_to") or kwargs.get("draft_mode")))
        if self._composer is not None and isValid(self._composer) and self._composer.isVisible():
            self._composer.raise_();self.status.setText("Zuerst den geöffneten Entwurf abschließen.");return False
        if e.scope!=active:
            # Authorization is tied to this deliberate all-companies view.
            kwargs["scope_access"]=lambda:self._all_firms and self.ctx==active and mail.scope(self.app)==active and self._entry(account_id) is not None
        d=AerionComposer(self.app,e.scope,e.real_id,parent=self.app,**kwargs);self._composer=d
        d.setWindowTitle("E-Mail verfassen · "+e.scope.firma)
        d.setModal(False)
        def closed(*_):
            if self._composer is d:self._composer=None
            d.deleteLater()
        d.finished.connect(closed);d.show();d.raise_()
        return True

    def _compose_new(self):
        if self._source is not None:
            from ui.server_compose_binding import open_composer
            return open_composer(self)
        ref=self._folder() or {}
        if ref.get("customer"):
            if not self._can("akt_mail_senden"):return
            kunde=self._current_customer(ref)
            if not kunde or self._customer_address(kunde)!=ref.get("address"):
                self.status.setText("Kundenadresse wurde geändert. Bitte Kundenpost erneut auswählen.");return
            accounts=[a for a in self._view_accounts() if a["firma"]==self.ctx.firma]
            if not accounts:return
            preferred=mail.preference(self.ctx)[1]
            aid=next((a["id"] for a in accounts if self._entry(a["id"]).real_id==preferred),accounts[0]["id"])
            self.compose(aid,to=ref["address"])
        else:self.compose()

    def _reply(self,all_recipients):
        if self._source is not None:return
        m=self._message;row=self._row()
        if not m or not row or (m.get("encrypted") and not m.get("decrypted")):return
        entry=self._entry(row["account"]);a=entry.account if entry else None
        if not a:return
        recipients=getaddresses([m["reply_to"] or m["from"]]);cc=getaddresses([m["to"],m["cc"]]) if all_recipients else []
        seen={a["address"].casefold()}
        def unique(items):
            result=[]
            for _,address in items:
                if mail.valid_address(address) and address.casefold() not in seen:
                    seen.add(address.casefold());result.append(address)
            return ", ".join(result)
        to=unique(recipients);cc_text=unique(cc)
        subject=m["subject"] if m["subject"].lower().startswith(("re:","aw:")) else "Re: "+m["subject"]
        quote="\n\n"+m["from"]+" schrieb:\n"+ "\n".join("> "+x for x in m["body"].splitlines())
        security=(m.get("crypto_mode")+"_both") if m.get("decrypted") else ""
        self.compose(row["account"],to=to,cc=cc_text,subject=subject,body=quote,
                     in_reply_to=m["message_id"],references=m["references"]+[m["message_id"]] if m["message_id"] else m["references"],
                     security_mode=security,security_lock=bool(security))

    def _forward(self):
        if self._source is not None:return False
        m=self._message;row=self._row()
        if not m or not row or (m.get("encrypted") and not m.get("decrypted")):return
        att=[{"filename":f["name"],"content_type":f["content_type"],"content_base64":base64.b64encode(f["data"]).decode()} for f in m["attachments"]]
        self.compose(row["account"],subject="Fwd: "+m["subject"],body="\n\n--- Weitergeleitete Nachricht ---\nVon: "+m["from"]+"\nBetreff: "+m["subject"]+"\n\n"+m["body"],attachments=att,security_mode=(m.get("crypto_mode")+"_both") if m.get("decrypted") else "",security_lock=bool(m.get("decrypted")))

    def _edit_draft(self):
        if self._source is not None:
            from ui.server_compose_binding import open_composer
            return open_composer(self,edit=True)
        m=self._message;row=self._row()
        if not m or not row or not self._is_draft() or m.get("encrypted"):return
        att=[{"filename":f["name"],"content_type":f["content_type"],"content_base64":base64.b64encode(f["data"]).decode()} for f in m["attachments"]]
        self.compose(row["account"],to=m["to"],cc=m["cc"],bcc=m.get("bcc",""),subject=m["subject"],body=m["body"],attachments=att,draft_mode=True)

    def _mail_can_attach(self):
        if self._source is not None:
            from ui.server_mail_public_pdf import can_attach
            return can_attach(self)
        from ui.mail_anhaenge import can_attach
        return can_attach(self)

    def _mail_als_anhang(self):
        if self._source is not None:
            from ui.server_mail_public_pdf import attach
            return attach(self)
        from ui.mail_anhaenge import attach_selected
        return attach_selected(self)

    def _link_record(self):
        if self._source is not None:
            from ui.server_mail_association_binding import assign
            return assign(self)
        row=self._row()
        if row is None or not self._can_assign_record():return
        origin=self.ctx;generation=self._generation
        if row.get("_fach"):
            return self._fach_zuordnung(row)
        if self._fach_kategorie(row)=="klaerung":
            self.status.setText("Bitte die Reise-Rückmeldungen abrufen, bevor diese Mail einer Reiseplanung zugeordnet wird.")
            return
        entry=self._entry(row["account"])
        if not entry:return
        from core.storage import load_belege,load_profiles
        from core.firmen_snapshot import beleg_profilname,firmenprofil_index
        from ui.auswahl_dialoge import VorgangAuswahlDialog
        def sichtbare_vorgaenge():
            index=firmenprofil_index(load_profiles())
            return [b for b in load_belege() if b.get("id")
                    and beleg_profilname(b,index)==entry.scope.firma]
        ref=(entry.scope,entry.real_id,row["folder"],row["validity"],row["uid"])
        try:
            mail.guard_company(self.app,entry.scope,"akt_kommunikation_zuordnen")
            records=sichtbare_vorgaenge()
            aktuell=mail.linked_record(*ref)
            if not records and not aktuell:
                self.status.setText("Keine Vorgänge dieser Firma gefunden.");return
            dlg=VorgangAuswahlDialog(records,titel="E-Mail zuordnen · "+entry.scope.firma,
                                     aktuell=aktuell,parent=self)
            if dlg.exec()!=QDialog.Accepted:return
            if (not self._can_assign_record() or self.ctx!=origin or self._generation!=generation or
                    self._entry(row["account"])!=entry or self._row_key(self._row())!=self._row_key(row)):
                return
            mail.guard_company(self.app,entry.scope,"akt_kommunikation_zuordnen")
            ziel=None
            if dlg.selected is not None:
                ziel=str(dlg.selected["id"])
                rec=next((b for b in sichtbare_vorgaenge() if str(b["id"])==ziel),None)
                if rec is None:
                    self.status.setText("Der ausgewählte Vorgang ist nicht mehr verfügbar.");return
            mail.link_record(*ref,ziel,expected_key=entry.account["key"],expected_record=aktuell)
            self._update_linked_record(row)
            self.status.setText("Zuordnung gespeichert. Der Vorgang selbst wurde nicht verändert."
                                if ziel else "Zuordnung aufgehoben. Der Vorgang wurde nicht verändert.")
        except (ValueError,RuntimeError,OSError) as exc:
            self.status.setText(str(exc));return


    def open_workflow_composer(self,account_id,**kwargs):
        if not self._can("akt_mail_senden") or not mail.get_account(self.ctx,account_id):return False
        if self._composer is not None and isValid(self._composer) and self._composer.isVisible():
            self._composer.raise_();self.status.setText("Zuerst den geöffneten Entwurf abschließen.");return False
        folders=self._folders.get(self._ui_id(self.ctx,account_id),[])
        kwargs.setdefault("draft_folder",next((f["name"] for f in folders if f["type"]=="drafts"),""))
        kwargs.setdefault("sent_folder",next((f["name"] for f in folders if f["type"]=="sent"),""))
        kwargs["lock_identity"]=True
        d=AerionComposer(self.app,self.ctx,account_id,parent=self.app,**kwargs)
        d.setModal(False);self._composer=d
        def closed(*_):
            if self._composer is d:self._composer=None
            d.deleteLater()
        d.finished.connect(closed)
        d.show();d.raise_();return True

    def _journal_dialog(self):
        if self._source is not None:return False
        if not self._can("akt_mail_senden"):return
        d=QDialog(self);d.setWindowTitle("Mailversand-Verlauf")
        fit_to_screen(d,680,430,min_w=500,min_h=320)
        layout=QVBoxLayout(d);tree=QTreeWidget();tree.setRootIsDecorated(False)
        tree.setHeaderLabels(["Datum","Status","Message-ID"])
        states={"unknown":"Unklar – nicht wiederholen","not_sent":"Nicht gesendet","accepted":"SMTP angenommen"}
        for row in mail.journal(self.ctx):
            date=datetime.fromtimestamp(row["created"]).strftime("%d.%m.%Y %H:%M")
            tree.addTopLevelItem(QTreeWidgetItem([date,states.get(row["state"],row["state"]),row["message_id"]]))
        tree.header().setSectionResizeMode(2,QHeaderView.Stretch);layout.addWidget(tree)
        close=QPushButton("Schließen");close.clicked.connect(d.accept);layout.addWidget(close);d.exec()
