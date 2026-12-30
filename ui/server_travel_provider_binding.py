"""Original ReiseAnbieterlistenEditor inside central Reiseplanung type editor."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox,QHBoxLayout,QLabel,QPushButton,QWidget
from core.travel_provider_lists import normalize
from ui.reise_anbieterlisten_editor import ReiseAnbieterlistenEditor
from services.server_travel_provider_lists import allowed


def clear(dialog):
    if dialog is None:return
    editor=getattr(dialog,'_provider_editor',None)
    if editor is not None:
        editor._werte={};editor._extra_gruppen=set();editor._aktiv=None
        with QSignalBlocker(editor.eintraege):editor.eintraege.clear()
    dialog.reject()


def install(provider,dialog,tabs,general_form,service,initial,general_save,have_templates):
    """Independent list save: never silently submit a template assignment."""
    registry=provider.registry;serial=provider._serial
    editor=ReiseAnbieterlistenEditor();dialog._provider_editor=editor
    editor.laden({'reise_anbieter_vorschlaege':initial['data']})
    state=[deepcopy(initial)];busy=[False];uncertain=[False]
    tabs.addTab(editor,'Listen')
    entry=QWidget();layout=QHBoxLayout(entry);layout.setContentsMargins(0,0,0,0);layout.setSpacing(6)
    selector=QComboBox();selector.addItems([editor.liste.itemText(i) for i in range(editor.liste.count())]);selector.setCurrentText(editor.liste.currentText());selector.setAccessibleName('Anbieterliste')
    go=QPushButton('Öffnen');layout.addWidget(selector,1);layout.addWidget(go)
    general_form.addRow('Anbieterliste:',entry)
    selector.currentTextChanged.connect(editor.liste.setCurrentText)
    def mirror(text):
        with QSignalBlocker(selector):selector.setCurrentText(text)
    editor.liste.currentTextChanged.connect(mirror);go.clicked.connect(lambda:tabs.setCurrentWidget(editor))
    status=QLabel();status.setWordWrap(True);editor.layout().addWidget(status)
    footer=QHBoxLayout();footer.addStretch();close=QPushButton('Schließen');close.setProperty('class','secondary');close.clicked.connect(dialog.reject);footer.addWidget(close)
    save=QPushButton('Anbieterlisten speichern');dialog._provider_save=save;footer.addWidget(save);editor.layout().addLayout(footer)
    def active():return provider.registry is registry and provider._serial==serial and provider._active() and provider._travel_type_dialog is dialog and allowed(service.client,service.session,write=True)
    def update():
        dirty=editor.konfiguration()!=state[0]['data']
        save.setEnabled(active() and not busy[0] and not uncertain[0] and dirty)
        general_save.setEnabled(have_templates and not busy[0] and not uncertain[0] and not dirty)
        general_save.setToolTip('Bitte zuerst die geänderten Listen separat speichern.' if dirty else '')
        editor.liste.setEnabled(not busy[0]);editor.eintraege.setReadOnly(busy[0] or uncertain[0])
        editor.zuruecksetzen.setEnabled(not busy[0] and not uncertain[0] and editor._aktiv in editor._werte)
    editor.eintraege.textChanged.connect(update);editor.zuruecksetzen.clicked.connect(update);editor.liste.currentTextChanged.connect(update)
    def commit():
        if not active() or busy[0] or uncertain[0]:return
        try:
            data=normalize(editor.konfiguration())
            if data==state[0]['data']:return
        except ValueError as exc:status.setText(str(exc));return
        busy[0]=True;update();status.setText('Anbieterlisten werden separat gespeichert.')
        revision=state[0]['revision'];operation=str(uuid4())
        def done(result):
            if not active():return
            busy[0]=False;state[0]=deepcopy(result);selected=editor.liste.currentText()
            editor.laden({'reise_anbieter_vorschlaege':state[0]['data']});editor.liste.setCurrentText(selected)
            update();status.setText('Anbieterlisten gespeichert.');provider.owner.status.setText('Anbieterlisten gespeichert.')
        def failed(error):
            if not active():return
            busy[0]=False;uncertain[0]=bool(getattr(error,'uncertain',False) or getattr(error,'status',None)==412)
            status.setText(str(error)+(' – Editor schließen und erneut öffnen.' if uncertain[0] else ''));update()
        provider.owner._submit(lambda:service.save(revision,data,operation),done,on_error=failed,foreground=False)
    save.clicked.connect(commit);update()
