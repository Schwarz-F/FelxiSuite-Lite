"""Nativer Aerion-Composer mit Sortware-Dialog- und Anlagenregeln."""
from __future__ import annotations

import base64
import uuid
import threading
from email import policy
from email.parser import BytesParser
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QObject, Signal, QRunnable, QThreadPool, QEvent, QTimer
from PySide6.QtGui import QPalette, QTextCharFormat, QFont, QShortcut, QKeySequence, QTextListFormat, QTextBlockFormat
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLineEdit,
    QTextEdit,QComboBox,QListWidget,QListWidgetItem,QLabel,QPushButton,QToolButton,
    QFileDialog,QMessageBox,QCompleter,QWidget,QFrame,QSizePolicy,QInputDialog)
from shiboken6 import isValid

from services import aerion_mail as mail
from ui.sizing import fit_to_screen
from ui.shell import svg_icon, ICON_AKZENT
from ui.ribbon import ICONS


class _Signals(QObject):
    finished=Signal(object,object)


class Job(QRunnable):
    def __init__(self,fun):
        super().__init__()
        self.fun=fun
        self.signals=_Signals()
    def run(self):
        try:result=self.fun();self.signals.finished.emit(result,None)
        except Exception as e:self.signals.finished.emit(None,e if isinstance(e,mail.MailError)
                                                         else mail.MailError("internal"))


def run_job(owner,fun,done):
    job=Job(fun)
    # Signal carrier remains alive until the queued GUI callback completes.
    jobs=getattr(owner,"_mail_jobs",None)
    if jobs is None:jobs=owner._mail_jobs=set()
    jobs.add(job)
    def finish(result,error):
        jobs.discard(job)
        if isValid(owner):
            done(result,error)
    job.signals.finished.connect(finish,Qt.ConnectionType.QueuedConnection)
    QThreadPool.globalInstance().start(job)
    return job


def icon_button(name,label,parent,slot, *, text=False):
    b=QToolButton(parent)
    b.setIcon(svg_icon(ICONS.get(name,ICONS["_default"]),ICON_AKZENT.get(name,"#6fbf92"),20))
    b.setToolTip(label);b.setAccessibleName(label);b.setIconSize(QSize(20,20))
    if text:
        b.setText(label);b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    else:b.setFixedSize(32,32)
    b.setFixedHeight(32)
    b.clicked.connect(slot)
    return b


# Lokale Toolbar-SVGs, dieselbe 24er-Liniengrammatik wie das Sortware-Ribbon.
_FORMAT_ICONS = {
    "align_left": '<path d="M3 5h18M3 10h12M3 15h18M3 20h12"/>',
    "align_center": '<path d="M3 5h18M6 10h12M3 15h18M6 20h12"/>',
    "align_right": '<path d="M3 5h18M9 10h12M3 15h18M9 20h12"/>',
    "ordered": '<path d="M9 5h12M9 12h12M9 19h12M3 4v4M2 8h2M2 12h3l-3 4h3M2 19h3l-1 2h-2"/>',
}


class ComposeBody(QTextEdit):
    """Texteditor ohne Nachladen fremder Ressourcen aus eingefügtem HTML."""
    def loadResource(self,typ,name):
        return None


class ComposeStatus(QLabel):
    """Nur bei tatsächlicher Statusmeldung Platz beanspruchen."""
    def setText(self,text):
        super().setText(text)
        self.setVisible(bool(text))


def compose_tool(parent, text, tip, slot, *, icon=None, toggle=False, fontstyle=None):
    """Flache Sortware-Aktion, kein dauerhaft grüner Formatknopf."""
    b=QToolButton(parent)
    b.setText(text);b.setToolTip(tip);b.setAccessibleName(tip)
    b.setAutoRaise(True);b.setCursor(Qt.PointingHandCursor)
    b.setCheckable(toggle);b.setFixedHeight(30)
    b.setStyleSheet("QToolButton { border: none; background: transparent; border-radius: 6px; padding: 3px 6px; } "
                    "QToolButton:hover { background: palette(midlight); } "
                    "QToolButton:checked { background: palette(highlight); color: palette(highlighted-text); } "
                    "QToolButton:disabled { background: transparent; color: palette(placeholder-text); }")
    if icon:
        markup=_FORMAT_ICONS.get(icon) or ICONS.get(icon,ICONS["_default"])
        b.setIcon(svg_icon(markup,ICON_AKZENT.get(icon,"#94a3b8"),18));b.setIconSize(QSize(16,16))
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if text else Qt.ToolButtonIconOnly)
    if not text or fontstyle:b.setFixedWidth(30)
    if fontstyle:
        f=QFont(b.font());f.setBold(fontstyle=="bold");f.setItalic(fontstyle=="italic")
        f.setUnderline(fontstyle=="underline");f.setStrikeOut(fontstyle=="strike")
        b.setFont(f);b.setToolButtonStyle(Qt.ToolButtonTextOnly)
        style={"bold":"font-weight: 700;","italic":"font-style: italic;",
               "underline":"text-decoration: underline;","strike":"text-decoration: line-through;"}[fontstyle]
        b.setStyleSheet(b.styleSheet()+" QToolButton { "+style+" }")
    elif not icon:b.setToolButtonStyle(Qt.ToolButtonTextOnly)
    b.clicked.connect(slot)
    return b


class AerionComposer(QDialog):
    def __init__(self,app,scope, account_id, *, parent=None,to="",cc="",bcc="",subject="",body="",
                 html_body="",reply_to="",attachments=(),required=False,in_reply_to="",references=(),
                 draft_folder="",sent_folder="",draft_mode=False,lock_identity=False,security_mode="",security_lock=False,scope_access=None,server_accounts=None):
        super().__init__(parent or app)
        self.app,self.ctx=app,scope;self._scope_access=scope_access
        self._busy=False
        self._blocked=False
        self._invalid=False
        self._suspended=False
        self._scope_cancel=threading.Event()
        self.finished.connect(lambda *_:self._scope_cancel.set())
        self._operation=uuid.uuid4().hex
        self._attachments=list(attachments)
        self._required=bool(required)
        self._in_reply_to=in_reply_to
        self._references=list(references)
        self._draft_folder=draft_folder
        self._sent_folder=sent_folder
        self._original_html=html_body
        self._signature_added=False
        self._selected_account=account_id
        self._lock_identity=bool(lock_identity);self._security_lock=bool(security_lock)
        self.setAcceptDrops(server_accounts is None)
        self.setWindowTitle("E-Mail verfassen")
        fit_to_screen(self,830,690,min_w=570,min_h=460)
        layout=QVBoxLayout(self);layout.setContentsMargins(8,6,8,6);layout.setSpacing(0)
        self._optional={}
        self._format_tools=[]
        self._kontakt_dialog=None
        self._kontakt_aktionen=[]

        # Kopfbereich mit ausschließlich einer grünen Primäraktion.
        header=QHBoxLayout();header.setContentsMargins(4,2,4,5);header.setSpacing(6)
        heading=QLabel("Entwurf bearbeiten" if draft_mode else "Neue Nachricht")
        font=QFont(heading.font());font.setPixelSize(17);font.setBold(True);heading.setFont(font)
        header.addWidget(heading);header.addStretch()
        self.cancel=compose_tool(self,"Schließen","Nachricht schließen",self.reject)
        if server_accounts is None:
            from core.theme import theme_aus_einstellungen
            from settings import load_settings
            from ui.qss_builder import theme_werte
            theme=theme_werte(theme_aus_einstellungen(load_settings(include_secrets=False)) or {})
        else:
            palette=self.palette();accent=palette.color(QPalette.Highlight)
            theme={"accent":accent.name(),"accent_hover":accent.lighter(115).name(),"accent_pressed":accent.darker(115).name(),"accent_text":palette.color(QPalette.HighlightedText).name(),"neutral_button":palette.color(QPalette.Button).name(),"neutral_disabled":palette.color(QPalette.Disabled,QPalette.ButtonText).name(),"text":palette.color(QPalette.Text).name()}
        self.send=QPushButton("Senden");self.send.setObjectName("mailComposeSend")
        self.send.setIcon(svg_icon(ICONS["send"],theme["accent_text"],18))
        self.send.setIconSize(QSize(16,16));self.send.setMinimumHeight(32)
        # Eigene primäre Sendeaktion bleibt auch im modeless AeroUI-Fenster
        # sichtbar; andere Verfassen-/Ribbon-Aktionen sind flach.
        self.send.setStyleSheet(
            f'QPushButton#mailComposeSend:enabled {{ background:{theme["accent"]}; '
            f'color:{theme["accent_text"]}; border:0; border-radius:6px; padding:5px 12px; }} '
            f'QPushButton#mailComposeSend:enabled:hover {{ background:{theme["accent_hover"]}; }} '
            f'QPushButton#mailComposeSend:enabled:pressed {{ background:{theme["accent_pressed"]}; }} '
            f'QPushButton#mailComposeSend:disabled {{ background:{theme["neutral_button"]}; '
            f'color:{theme["neutral_disabled"]}; border:0; border-radius:6px; padding:5px 12px; }}')
        self.send.clicked.connect(self._send)
        header.addWidget(self.cancel);header.addWidget(self.send);layout.addLayout(header)
        layout.addWidget(self._line())

        self.identity=QComboBox();self._account_keys={}
        if server_accounts is None:
            for a in mail.accounts(scope):
                self._account_keys[a["id"]]=a["key"]
                self.identity.addItem(a["name"]+" · "+a["address"] if a["name"] else a["address"],a["id"])
            idx=self.identity.findData(account_id)
        else:
            self.identity.addItem("Absender auswählen",None)
            for a in server_accounts:
                ref=(a["id"],a["revision"])
                self.identity.addItem(a["label"]+" · "+a["address"],ref)
            idx=next((i for i in range(self.identity.count()) if self.identity.itemData(i)==account_id),0)
        self.identity.setCurrentIndex(idx)
        self.identity.setEnabled(not self._lock_identity)
        self.identity.setAccessibleName("Absender")
        self.to,self.cc,self.bcc,self.subject,self.reply_to=[QLineEdit(v) for v in (to,cc,bcc,subject,reply_to)]
        for field in (self.to,self.cc,self.bcc,self.reply_to):field.setMaxLength(4000 if server_accounts is None else 16500)
        self.subject.setMaxLength(998 if server_accounts is None else 500)
        self.to.setPlaceholderText("Empfänger hinzufügen …")
        self.cc.setPlaceholderText("Cc-Empfänger hinzufügen …")
        self.bcc.setPlaceholderText("Bcc-Empfänger hinzufügen …")
        self.reply_to.setPlaceholderText("Abweichende Antwortadresse …")
        self.subject.setPlaceholderText("Betreff")

        self.reply_toggle=compose_tool(self,"Antwort an","Abweichende Antwortadresse anzeigen",lambda _:self._toggle_optional("reply"),toggle=True)
        self.cc_toggle=compose_tool(self,"Cc","Cc-Empfänger anzeigen",lambda _:self._toggle_optional("cc"),toggle=True)
        self.bcc_toggle=compose_tool(self,"Bcc","Bcc-Empfänger anzeigen",lambda _:self._toggle_optional("bcc"),toggle=True)
        self.security_toggle=compose_tool(self,"Schutz","Nachrichtenschutz anzeigen",lambda _:self._toggle_optional("security"),icon="lock",toggle=True)

        layout.addWidget(self._field_row("Von",self.identity,(self.reply_toggle,self.security_toggle)))
        self._add_optional(layout,"reply","Antwort an",self.reply_to,self.reply_toggle,bool(reply_to))
        layout.addWidget(self._field_row("An",self.to,(self.cc_toggle,self.bcc_toggle)))
        self._add_optional(layout,"cc","Cc",self.cc,self.cc_toggle,bool(cc))
        self._add_optional(layout,"bcc","Bcc",self.bcc,self.bcc_toggle,bool(bcc))
        layout.addWidget(self._field_row("Betreff",self.subject))
        self.security=QComboBox()
        for label,key in (("Standard (TLS)",""),("OpenPGP signieren","pgp_sign"),("OpenPGP verschlüsseln","pgp_encrypt"),("OpenPGP signieren + verschlüsseln","pgp_both"),("S/MIME signieren","smime_sign"),("S/MIME verschlüsseln","smime_encrypt"),("S/MIME signieren + verschlüsseln","smime_both")):
            self.security.addItem(label,key)
        self.security.setCurrentIndex(max(0,self.security.findData(security_mode)));self.security.setEnabled(not self._security_lock)
        self._add_optional(layout,"security","Schutz",self.security,self.security_toggle,bool(security_mode or self._security_lock))
        # Eingebettete, rahmenlose Adressbuch-Aktionssymbole.
        for field in ((self.to,self.cc,self.bcc,self.reply_to) if server_accounts is None else (self.to,self.cc,self.bcc) if getattr(self,"_central_contact_picker",False) else ()):
            action=field.addAction(svg_icon(ICONS["users"],theme["text"],18),
                                   QLineEdit.TrailingPosition)
            action.setText("Kontakte auswählen")
            action.setToolTip("Kontakte auswählen · "+scope.firma)
            action.triggered.connect(lambda _,f=field:self._kontakt_auswahl(f))
            for button in field.findChildren(QToolButton):
                button.setAccessibleName("Kontakte auswählen")
                button.setAutoRaise(True)
                button.setStyleSheet("QToolButton { border:0; background:transparent; padding:0; } "
                                     "QToolButton:hover { background:palette(midlight); }")
            self._kontakt_aktionen.append(action)
            if server_accounts is None:field.installEventFilter(self)
        # Formatierung wie in einem Mailclient, nicht als Reihe Primärbuttons.
        toolbar=QHBoxLayout();toolbar.setContentsMargins(3,3,3,3);toolbar.setSpacing(2)
        for label,kind,tip in (("B","bold","Fett"),("I","italic","Kursiv"),("U","underline","Unterstreichen"),("S","strike","Durchstreichen")):
            b=compose_tool(self,label,tip,lambda _,k=kind:self._format(k),toggle=True,fontstyle=kind)
            setattr(self,{"strike":"strike","bold":"bold","italic":"italic","underline":"underline"}[kind],b)
            self._format_tools.append(b);toolbar.addWidget(b)
        toolbar.addWidget(self._line(vertical=True))
        self.font_size=QComboBox();self.font_size.setAccessibleName("Schriftgröße")
        self.font_size.setToolTip("Schriftgröße");self.font_size.setFixedWidth(80)
        self.font_size.setStyleSheet("QComboBox { background: transparent; border: none; padding: 3px 5px; }")
        for n in (9,10,11,12,14,16,18,20,24):self.font_size.addItem(f"{n} pt",n)
        self.font_size.setCurrentIndex(self.font_size.findData(11))
        self.font_size.activated.connect(lambda _:self._format_size())
        toolbar.addWidget(self.font_size)
        toolbar.addWidget(self._line(vertical=True))
        for icon,tip,flag in (("align_left","Linksbündig",Qt.AlignLeft),("align_center","Zentrieren",Qt.AlignHCenter),("align_right","Rechtsbündig",Qt.AlignRight)):
            b=compose_tool(self,"",tip,lambda _,a=flag:self._align(a),icon=icon)
            self._format_tools.append(b);toolbar.addWidget(b)
        for icon,tip,style in (("list","Aufzählung",QTextListFormat.ListDisc),("ordered","Nummerierte Liste",QTextListFormat.ListDecimal)):
            b=compose_tool(self,"",tip,lambda _,a=style:self._list_format(a),icon=icon)
            self._format_tools.append(b);toolbar.addWidget(b)
        self.link_insert=compose_tool(self,"","Link einfügen",self._insert_link,icon="link")
        self._format_tools.append(self.link_insert);toolbar.addWidget(self.link_insert)
        toolbar.addWidget(self._line(vertical=True))
        self.template=compose_tool(self,"Vorlage","Textvorlage einfügen",self._insert_template,icon="file_text");toolbar.addWidget(self.template)
        toolbar.addStretch()
        self.rich=compose_tool(self,"Nur Text","Zwischen Nur-Text und formatiertem Text wechseln",lambda _:None,toggle=True)
        self.rich.setChecked(bool(html_body));self.rich.setText("HTML" if html_body else "Nur Text")
        toolbar.addWidget(self.rich)
        layout.addLayout(toolbar);layout.addWidget(self._line())
        self.body=ComposeBody();self.body.setObjectName("composeMessageBody")
        self.body.setAcceptRichText(bool(html_body));self.body.setPlaceholderText("Nachricht schreiben …")
        self.body.setFrameShape(QFrame.NoFrame);self.body.setMinimumHeight(88)
        self.body.setStyleSheet("QTextEdit#composeMessageBody { border: none; border-radius: 0; padding: 6px; }")
        # Never render imported remote resources in the composer. Workflow HTML
        # is retained byte-for-byte until user deliberately edits its plain text.
        self.body.setPlainText(body)
        self.body.textChanged.connect(self._edited)
        self.body.currentCharFormatChanged.connect(self._sync_format)
        self.rich.toggled.connect(self._rich_changed)
        layout.addWidget(self.body,1)
        layout.addWidget(self._line())

        self.files=QListWidget();self.files.setMaximumHeight(82)
        self.files.setAccessibleName("Dateianhänge")
        self.files.currentRowChanged.connect(lambda _:self._update_actions())
        layout.addWidget(self.files)
        self.status=ComposeStatus("");self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True);self.status.hide()
        layout.addWidget(self.status)
        footer=QHBoxLayout();footer.setContentsMargins(3,3,3,0);footer.setSpacing(4)
        self.add=compose_tool(self,"Dateien anhängen","Dateien anhängen",self._add,icon="paperclip")
        self.remove=compose_tool(self,"","Ausgewählten Anhang entfernen",self._remove,icon="trash")
        footer.addWidget(self.add);footer.addWidget(self.remove)
        self.attachment_count=QLabel("");self.attachment_count.setAccessibleName("Anzahl der Anhänge")
        footer.addWidget(self.attachment_count)
        footer.addStretch()
        self.save=compose_tool(self,"Entwurf speichern","Entwurf speichern",self._save,icon="archive")
        footer.addWidget(self.save)
        if server_accounts is not None:
            self.server_delete=compose_tool(self,"Entwurf löschen","Privaten zentralen Entwurf löschen",self._delete_saved,icon="trash")
            footer.addWidget(self.server_delete)
        shortcut=QLabel("Strg+Enter zum Senden" if server_accounts is None else "Nur privater Textentwurf");shortcut.setStyleSheet("color: palette(placeholder-text);")
        footer.addWidget(shortcut);layout.addLayout(footer)
        self._files()
        for field in (self.to,self.cc,self.bcc,self.reply_to,self.subject):
            field.textChanged.connect(self._update_actions)
        self.security.currentIndexChanged.connect(self._update_actions)
        self.identity.currentIndexChanged.connect(self._update_actions)
        self._update_actions()
        self._sync_format()
        if server_accounts is None and not body and not draft_mode:
            a=mail.get_account(scope,account_id)
            sig=(a or {}).get("signature")
            if sig:self.body.setPlainText("\n\n"+sig);self.body.moveCursor(self.body.textCursor().MoveOperation.Start)
        self._source_fields=(to,subject,body)
        self._send_shortcut=QShortcut(QKeySequence("Ctrl+Return"),self)
        self._send_shortcut.activated.connect(self._send)
        if server_accounts is not None:self._send_shortcut.setEnabled(False)
        (self.body if to and subject else self.subject if to else self.to).setFocus()

    @staticmethod
    def _line(vertical=False):
        line=QFrame();line.setStyleSheet("QFrame { background: palette(mid); border: none; }")
        if vertical:line.setFixedSize(1,20)
        else:line.setFixedHeight(1)
        return line

    def _kontakte(self):
        if self._valid() is None or self._suspended:
            return []
        from ui.aerion_kontaktpicker import kontaktliste
        try:return kontaktliste(self.app,self.ctx)
        except (mail.MailError,OSError,ValueError):
            return []

    def eventFilter(self,obj,event):
        if (event.type()==QEvent.FocusIn and
                obj in (self.to,self.cc,self.bcc,self.reply_to)):
            # Kein dauerhaft aus einer alten Sitzung gefülltes Adressbuch.
            rows=self._kontakte()
            values=sorted({r["adresse"] for r in rows})
            existing=obj.completer()
            if existing is not None:
                existing.model().setStringList(values)
            else:
                comp=QCompleter(values,obj)
                comp.setCaseSensitivity(Qt.CaseInsensitive)
                obj.setCompleter(comp)
        return super().eventFilter(obj,event)

    def _kontakt_auswahl(self,field):
        account=self._valid()
        if account is None or self._suspended:return
        from ui.aerion_kontaktpicker import KontaktAuswahlDialog
        records=self._kontakte()
        if not records:
            self.status.setText("Keine freigegebenen E-Mail-Kontakte für dieses Unternehmen vorhanden.")
            return
        dlg=KontaktAuswahlDialog(records,self.ctx.firma,self)
        self._kontakt_dialog=dlg
        timer=QTimer(dlg);timer.setInterval(250)
        rechte=("tab_kunden","tab_warenwirtschaft","akt_wws_lieferanten","tab_einstellungen")
        initial=tuple(mail.darf(self.app,r) for r in rechte)
        def guard_picker():
            if (self._valid()!=account or self._suspended or
                    tuple(mail.darf(self.app,r) for r in rechte)!=initial):
                dlg.reject()
        timer.timeout.connect(guard_picker);timer.start()
        try:
            if dlg.exec()!=QDialog.Accepted:return
            if self._valid()!=account or self._suspended:return
            allowed={r["adresse"].casefold() for r in self._kontakte()}
            try:existing=mail.addresses(field.text())
            except mail.MailError as e:self.status.setText(str(e));return
            seen={r["address"].casefold() for r in existing}
            additions=[]
            for r in dlg.selected or []:
                addr=r["adresse"];key=addr.casefold()
                if key in allowed and key not in seen:
                    additions.append(addr);seen.add(key)
            if not additions:return
            new=", ".join([v for v in (field.text().strip(),*additions) if v])
            if len(new)>field.maxLength():
                self.status.setText("Die Empfängerliste ist zu lang.");return
            try:mail.addresses(new)
            except mail.MailError as e:self.status.setText(str(e));return
            field.setText(new)
        finally:
            timer.stop();self._kontakt_dialog=None;dlg.deleteLater()

    def _field_row(self,label,field,actions=()):
        row=QWidget(self);col=QVBoxLayout(row);col.setContentsMargins(0,0,0,0);col.setSpacing(0)
        h=QHBoxLayout();h.setContentsMargins(4,1,4,1);h.setSpacing(4)
        l=QLabel(label+":");l.setFixedWidth(83);l.setBuddy(field)
        l.setStyleSheet("color: palette(placeholder-text);");h.addWidget(l)
        field.setAccessibleName(label)
        field.setMinimumHeight(30);field.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        if isinstance(field,QLineEdit):
            field.setStyleSheet("QLineEdit { background: transparent; border: none; border-radius: 0; padding: 3px 5px; } QLineEdit:focus { border-bottom: 1px solid palette(link); }")
        else:
            field.setStyleSheet("QComboBox { background: transparent; border: none; border-radius: 0; padding: 3px 5px; }")
        h.addWidget(field,1)
        for b in actions:h.addWidget(b)
        col.addLayout(h);col.addWidget(self._line())
        return row

    def _add_optional(self,layout,key,label,field,toggle,visible):
        row=self._field_row(label,field);layout.addWidget(row);self._optional[key]=(row,field,toggle)
        self._show_optional(key,visible)
        signal=field.textChanged if isinstance(field,QLineEdit) else field.currentIndexChanged
        signal.connect(lambda *_,k=key:self._optional_value_changed(k))

    def _show_optional(self,key,show):
        row,field,toggle=self._optional[key]
        row.setVisible(bool(show))
        old=toggle.blockSignals(True);toggle.setChecked(bool(show));toggle.blockSignals(old)

    def _optional_value_changed(self,key):
        row,field,toggle=self._optional[key]
        value=field.text().strip() if isinstance(field,QLineEdit) else field.currentData()
        if value:self._show_optional(key,True)

    def _toggle_optional(self,key):
        row,field,toggle=self._optional[key]
        value=field.text().strip() if isinstance(field,QLineEdit) else field.currentData()
        visible=not row.isHidden()
        # Nie ausgefüllte Empfänger oder aktive Schutzstufe unsichtbar machen.
        if visible and (value or (key=="security" and self._security_lock)):
            self._show_optional(key,True)
            field.setFocus()
            return
        self._show_optional(key,not visible)
        if not visible:field.setFocus()

    def _rich_changed(self,on):
        self.body.setAcceptRichText(on);self.rich.setText("HTML" if on else "Nur Text")

    def _sync_format(self,*_):
        if not hasattr(self,"body"):return
        for button,active in ((self.bold,self.body.fontWeight()==QFont.Weight.Bold),
                              (self.italic,self.body.fontItalic()),(self.underline,self.body.fontUnderline()),
                              (self.strike,self.body.currentCharFormat().fontStrikeOut())):
            old=button.blockSignals(True);button.setChecked(bool(active));button.blockSignals(old)

    def _format_size(self):
        if self._busy or self._blocked:return
        self.rich.setChecked(True);self._original_html=""
        fmt=QTextCharFormat();fmt.setFontPointSize(float(self.font_size.currentData()))
        self.body.mergeCurrentCharFormat(fmt);self.body.setFocus()

    def _align(self,alignment):
        if self._busy or self._blocked:return
        self.rich.setChecked(True);self._original_html=""
        self.body.setAlignment(alignment);self.body.setFocus()

    def _list_format(self,style):
        if self._busy or self._blocked:return
        self.rich.setChecked(True);self._original_html=""
        cursor=self.body.textCursor()
        current=cursor.currentList()
        if current and current.format().style()==style:
            current.remove(cursor.block())
            block=QTextBlockFormat();block.setIndent(0);cursor.mergeBlockFormat(block)
        else:cursor.createList(style)
        self.body.setTextCursor(cursor);self.body.setFocus()

    def _insert_link(self,*_):
        if self._valid() is None:return
        from urllib.parse import urlsplit
        cursor=self.body.textCursor();url,ok=QInputDialog.getText(self,"Link einfügen","Link-Adresse:")
        url=url.strip()
        if not ok or not url:return
        try:parts=urlsplit(url)
        except ValueError:parts=None
        if not parts or not ((parts.scheme.lower() in ("https","http") and parts.netloc)
                             or (parts.scheme.lower()=="mailto" and parts.path)):
            self.status.setText("Bitte eine HTTP-, HTTPS- oder E-Mail-Adresse verwenden.");return
        if self._valid() is None:return
        self.rich.setChecked(True);self._original_html=""
        fmt=QTextCharFormat();fmt.setAnchor(True);fmt.setAnchorHref(url);fmt.setFontUnderline(True)
        fmt.setForeground(self.palette().color(QPalette.Link))
        cursor.insertText(cursor.selectedText().replace("\u2029"," ") or url,fmt)
        self.body.setTextCursor(cursor);self.body.setFocus()

    def _update_actions(self,*_):
        if not hasattr(self,"send") or not hasattr(self,"save"):return
        ready=not(self._busy or self._blocked or self._invalid) and bool(self.identity.currentData())
        try:addressed=any([mail.addresses(w.text()) for w in (self.to,self.cc,self.bcc)])
        except mail.MailError:addressed=False
        allow=ready and addressed and (not self._required or bool(self._attachments))
        self.send.setEnabled(allow);self.save.setEnabled(allow and not self.security.currentData())
        for action in self._kontakt_aktionen:action.setEnabled(ready)
        self.remove.setVisible(bool(self._attachments))
        self.remove.setEnabled(ready and not self._required and self.files.currentRow()>=0)

    def _insert_template(self):
        if self._valid() is None:return
        from PySide6.QtWidgets import QInputDialog
        from services import aerion_local as local
        try:rows=local.records(self.ctx,"templates")
        except mail.MailError as e:self.status.setText(str(e));return
        if not rows:self.status.setText("Keine Textvorlagen im Adressbuch-Menü eingerichtet.");return
        labels=[f"{i+1}. {r['name']}" for i,r in enumerate(rows)]
        choice,ok=QInputDialog.getItem(self,"Textvorlage einfügen","Vorlage:",labels,0,False)
        if not ok or self._valid() is None:return
        r=rows[labels.index(choice)]
        if not self.subject.text():self.subject.setText(r["detail"])
        self.body.insertPlainText(r["body"])

    def _format(self,kind):
        if self._busy or self._blocked:return
        self.rich.setChecked(True)
        self._original_html=""
        fmt=QTextCharFormat()
        if kind=="bold":fmt.setFontWeight(QFont.Weight.Bold if self.body.fontWeight()!=QFont.Weight.Bold else QFont.Weight.Normal)
        if kind=="italic":fmt.setFontItalic(not self.body.fontItalic())
        if kind=="underline":fmt.setFontUnderline(not self.body.fontUnderline())
        if kind=="strike":fmt.setFontStrikeOut(not self.body.currentCharFormat().fontStrikeOut())
        self.body.mergeCurrentCharFormat(fmt);self.body.setFocus();self._sync_format()

    def _edited(self):
        self._original_html=""

    def _files(self):
        self.files.clear()
        for a in self._attachments:
            n=len(a["content_base64"])*3//4
            item=QListWidgetItem(f'{a["filename"]} · {n//1024:,} KB')
            item.setToolTip(a["filename"]);self.files.addItem(item)
        self.files.setVisible(bool(self._attachments))
        self.files.setFixedHeight(min(82, max(32, len(self._attachments)*27+6)))
        self.attachment_count.setText(f"{len(self._attachments)} Anhang" if len(self._attachments)==1 else f"{len(self._attachments)} Anhänge" if self._attachments else "")
        self._update_actions()

    def _add(self):
        paths,_=QFileDialog.getOpenFileNames(self,"Anhänge auswählen")
        self._add_paths(paths)

    def dragEnterEvent(self,event):
        if not self._busy and not self._blocked and event.mimeData().hasUrls() and all(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self,event):
        if not self._busy and not self._blocked and event.mimeData().hasUrls() and all(u.isLocalFile() for u in event.mimeData().urls()):
            self._add_paths([u.toLocalFile() for u in event.mimeData().urls()])
            event.acceptProposedAction()

    def _add_paths(self,paths):
        try:
            prepared=mail.prepare_attachments(paths,self._attachments)
            self._attachments.extend(prepared);self._files()
        except (OSError,mail.MailError) as e:self.status.setText(str(e))

    def _remove(self):
        if self._required:return
        i=self.files.currentRow()
        if i>=0:self._attachments.pop(i);self._files()

    def _valid(self):
        try:
            if self._scope_access is not None:
                if not self._scope_access():raise mail.MailError("scope")
                mail.guard_company(self.app,self.ctx,"akt_mail_senden")
            else:mail.guard(self.app,self.ctx,"akt_mail_senden")
            if self._invalid or self._blocked or self._busy or self._suspended:raise mail.MailError("scope")
            account=self.identity.currentData()
            record=mail.get_account(self.ctx,account)
            if not record or record["key"]!=self._account_keys.get(account):raise mail.MailError("scope","Absenderkonto wurde geändert; bitte neuen Entwurf öffnen.")
            return account
        except mail.MailError as e:self.status.setText(str(e));return None

    def _payload(self):
        return dict(to=self.to.text(),cc=self.cc.text(),bcc=self.bcc.text(),subject=self.subject.text(),
            body=self.body.toPlainText(),html_body=(self._original_html or self.body.toHtml() if self.rich.isChecked() else ""),
            reply_to=self.reply_to.text(),attachments=tuple(self._attachments),
            in_reply_to=self._in_reply_to,references=tuple(self._references))

    def _busy_set(self,on):
        self._busy=on
        enabled=not on and not self._blocked and not self._invalid
        for w in (self.send,self.save,self.add,self.to,self.cc,self.bcc,self.subject,self.reply_to,self.body,self.rich,
                  self.font_size,self.template,self.cc_toggle,self.bcc_toggle,self.reply_toggle,self.security_toggle,*self._format_tools):
            w.setEnabled(enabled)
        self.identity.setEnabled(enabled and not self._lock_identity)
        self.security.setEnabled(enabled and not self._security_lock)
        self._update_actions()

    def _worker_access(self, account):
        """Erlaubnis-Snapshot ohne Qt-Zugriff aus dem Worker; bei Sperre widerrufbar."""
        token=self._scope_cancel;session=getattr(self.app,"session",None)
        generation=getattr(self.app,"_mail_scope_generation",0)
        expected_key=self._account_keys.get(account)
        def active():
            if (token.is_set() or self._invalid or self._suspended or
                    getattr(self.app,"_gesperrt",False) or getattr(self.app,"_logged_out",False)
                    or getattr(self.app,"session",None) is not session
                    or getattr(self.app,"_mail_scope_generation",0)!=generation
                    or not mail.darf(self.app,"akt_mail_senden")):
                return False
            record=mail.get_account(self.ctx,account)
            return bool(record and expected_key and record["key"]==expected_key)
        return active,expected_key

    def _prepare(self,after):
        a=self._valid()
        if not a:return
        args=self._payload();security=self.security.currentData()
        active,_=self._worker_access(a)
        # Validate addressing and required attachments before any network call.
        try:
            if not any([mail.addresses(args[k]) for k in ("to","cc","bcc")]):
                raise mail.MailError("invalid_address","Empfänger fehlt.")
            if self._required and not self._attachments:raise mail.MailError("invalid_attachment","Pflichtanhang fehlt.")
        except mail.MailError as e:self.status.setText(str(e));return
        self._busy_set(True);self.status.setText("Entwurf wird vorbereitet …")
        def done(result,error):
            self._busy_set(False)
            if self._invalid:return
            if error:self.status.setText(str(error));return
            if not active():return
            after(a,result,args)
        def build():
            if not active():raise mail.MailError("scope")
            prepared=mail.build_message(self.ctx,a,**args)
            if not active():raise mail.MailError("scope")
            if security:
                from services import aerion_crypto as crypto
                mode,option=security.split("_",1)
                if option in ("encrypt","both") and args["bcc"]:
                    raise mail.MailError("crypto_failed","Verschlüsselter Versand mit Bcc ist noch nicht verfügbar; keine Nachricht wurde gesendet.")
                prepared=crypto.protect(self.ctx,a,prepared,mode,option in ("sign","both"),option in ("encrypt","both"))
            if not active():raise mail.MailError("scope")
            return prepared
        run_job(self,build,done)

    def _send(self):
        def prepared(a,result,args):
            if self._valid()!=a:return
            if QMessageBox.question(self,"E-Mail senden",
                "Diese E-Mail jetzt über das ausgewählte Aerion-Konto senden?\n\n"
                + "\n".join(f"{key}: {args[key]}" for key in ("to","cc","bcc","subject") if args[key])
                +f"\nAnhänge: {len(args['attachments'])}\nSchutz: {self.security.currentText()}",
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            if self._valid()!=a:return
            active,expected_key=self._worker_access(a)
            self._busy_set(True);self.status.setText("Versand läuft …")
            def send():
                if not active():return {"state":"not_sent","sent_copy":False,"cancelled":True}
                account,_,_=mail.verify_prepared(self.ctx,a,result)
                sent=self._sent_folder if account.get("copy_sent") and a==self._selected_account else ""
                if account.get("copy_sent") and not sent:
                    try:
                        folders=mail.call(self.ctx,a,"folders",expected_key=expected_key)
                        sent=next((f["name"] for f in folders if f["type"]=="sent"),"")
                    except mail.MailError:pass
                if not active():return {"state":"not_sent","sent_copy":False,"cancelled":True}
                return mail.send_prepared(self.ctx,a,result,self._operation,sent_folder=sent,active=active)
            def complete(result,error):
                self._busy_set(False)
                if self._invalid:return
                if error or result.get("state")=="unknown":
                    self._blocked=True;self._busy_set(False)
                    self.status.setText("Versandstatus unklar. Nicht erneut senden; gesendete Nachrichten prüfen.")
                    return
                if result["state"]=="not_sent":
                    self._operation=uuid.uuid4().hex
                    if result.get("cancelled"):
                        self.status.setText("Versand vor dem Start abgebrochen.");return
                    self.status.setText("Nicht gesendet. Verbindung/Anmeldung prüfen. Ein erneuter Versuch ist möglich.")
                    return
                self.status.setText("SMTP-Server hat die E-Mail angenommen."+
                    (" Gesendet-Kopie gespeichert." if result.get("sent_copy") else " Keine zusätzliche Gesendet-Kopie bestätigt."))
                if self._suspended or getattr(self.app,"_gesperrt",False):
                    self._blocked=True;self._busy_set(False)
                else:
                    QMessageBox.information(self,"E-Mail",self.status.text())
                    self.accept()
            run_job(self,send,complete)
        self._prepare(prepared)

    def _save(self):
        if self.security.currentData():self.status.setText("Geschützte Serverentwürfe sind noch nicht verfügbar.");return
        def prepared(a,result,args):
            if self._valid()!=a:return
            active,expected_key=self._worker_access(a)
            self._busy_set(True);self.status.setText("Entwurf wird gespeichert …")
            def save():
                if not active():raise mail.MailError("scope")
                mail.verify_prepared(self.ctx,a,result)
                folder=self._draft_folder if a==self._selected_account else ""
                if not folder:
                    folders=mail.call(self.ctx,a,"folders",expected_key=expected_key)
                    folder=next((x["name"] for x in folders if x["type"]=="drafts"),"")
                if not folder:raise mail.MailError("no_draft_folder","Kein Entwurfsordner gefunden.")
                # Bcc darf nur in bewusst gespeichertem, privatem Draft stehen.
                raw=result["raw"]
                if args["bcc"]:
                    msg=BytesParser(policy=policy.SMTP).parsebytes(base64.b64decode(raw))
                    msg["Bcc"]=", ".join(x["address"] for x in mail.addresses(args["bcc"]))
                    raw=base64.b64encode(msg.as_bytes()).decode()
                if not active():raise mail.MailError("scope")
                mail.verify_prepared(self.ctx,a,result)
                return mail.call(self.ctx,a,"append_draft",folder=folder,raw=raw,expected_key=expected_key)
            def done(v,e):
                self._busy_set(False)
                if self._invalid:return
                if e:
                    if isinstance(e,mail.MailError) and e.code=="action_unknown":
                        self._blocked=True;self._busy_set(False)
                        self.status.setText("Speicherstatus unklar. Entwurfsordner prüfen, nicht erneut speichern.")
                    else:self.status.setText(str(e))
                else:
                    self.status.setText("Entwurf im Mailkonto gespeichert.")
                    if not self._suspended and not getattr(self.app,"_gesperrt",False):self.accept()
            run_job(self,save,done)
        self._prepare(prepared)

    def suspend(self):
        self._scope_cancel.set()
        self._suspended=True
        if self._kontakt_dialog is not None:self._kontakt_dialog.reject()
        for field in (self.to,self.cc,self.bcc,self.reply_to):
            if field.completer():field.completer().model().setStringList([])
        self.hide()

    def resume(self):
        if self._suspended and not self._invalid:
            self._scope_cancel=threading.Event()
            self._suspended=False
            self.show()

    def invalidate(self):
        self._scope_cancel.set()
        self._invalid=True
        if self._kontakt_dialog is not None:self._kontakt_dialog.reject()
        self.hide()
        self.reject()
