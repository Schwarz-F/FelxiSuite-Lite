"""Output-format management using the same workflow as design templates."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (QTableWidgetItem, QInputDialog, QMessageBox,
                               QDialog, QVBoxLayout, QPushButton, QLabel, QFormLayout,
                               QLineEdit, QComboBox, QDialogButtonBox)
from core.storage import data_dir
from ui.reportlab_bibliothek_dialog import ReportLabBibliothekDialog
from integrations.reportlab_designer.vendor.output_formats import Ausgabetypen,format_spec


def output_library():
    library=Ausgabetypen(Path(data_dir())/'vorlagen'/'ausgabetypen')
    library.defaults()
    return library


def refresh_output_choices(editor, *, combo=None, standardtext=None):
    if combo is None:
        combo=getattr(editor,'ausgabe',None)
    if combo is None:return
    previous_data=combo.currentData();previous=previous_data or editor._ausgabe_wahl();text=combo.currentText()
    fresh=editor._ausgabe_combo()
    if standardtext is not None:
        fresh.insertItem(0, standardtext)
    try:
        with QSignalBlocker(combo):
            combo.clear()
            for i in range(fresh.count()):combo.addItem(fresh.itemText(i),fresh.itemData(i))
            legacy=combo.findText(text)
            if previous_data is None and legacy>=0 and combo.itemData(legacy) is None:
                combo.setCurrentIndex(legacy)
            elif isinstance(previous,dict):
                index=next((i for i in range(combo.count()) if combo.itemData(i)==previous),-1)
                if index < 0 and previous.get('format_id') and previous.get('format_spec'):
                    caption = (previous.get('label') or text) + f" (gespeichert · v{previous.get('format_revision', 1)})"
                    combo.addItem(caption, previous)
                    index = combo.count() - 1
                if index < 0:
                    index = editor._ausgabe_index(combo, previous)
                combo.setCurrentIndex(index if index >= 0 else fresh.currentIndex())
            else:
                index=combo.findText(text)
                if index>=0:combo.setCurrentIndex(index)
    finally:fresh.deleteLater()


class AusgabetypenDialog(ReportLabBibliothekDialog):
    def __init__(self,app=None,parent=None,*,data_source=None):
        super().__init__(app,parent,data_source=data_source)
        self.setWindowTitle('Ausgabetypen bearbeiten')
        from ui.sizing import fit_to_screen
        fit_to_screen(self,1000,620,min_w=640,min_h=430)
        self.table.setHorizontalHeaderLabels(['Ausgabetyp','Format / Ausgabe','Version','Status','Zuletzt geändert'])
        self.btn_new.setText('+ Neuer Ausgabetyp')
        self.btn_preview = QPushButton('Beispielvorschau')
        self.btn_preview.setToolTip('Zeigt den Ausgabetyp auf zwei Seiten eines echten Beispieldokuments.')
        self.btn_preview.clicked.connect(self.vorschau)
        action_row = self.layout().itemAt(self.layout().count()-1).layout()
        action_row.insertWidget(2, self.btn_preview)
        self.btn_activate.hide()
        self.btn_default.hide()
        self.btn_import.hide()
        for button,action in self._menu_actions:
            if button in (self.btn_default,self.btn_import):action.setVisible(False)
        from ui.bedienhinweise import als_kurzinfo
        als_kurzinfo(self.table,
            'Papierformate, Briefköpfe und Empfängerpositionen gestalten. '
            'Die Vorschau zeigt das Format mit einem eingebauten Beispieldokument. '
            'Gespeicherte Dokumente behalten ihre gewählte Formatversion.')

    def refresh(self,*_):
        if self._source is not None:
            from ui.server_design_binding import list_outputs
            return list_outputs(self)
        self._bibliothek=output_library()
        selected=self.auswahl()
        entries=self._bibliothek.liste()
        self.table.setRowCount(len(entries))
        for row,meta in enumerate(entries):
            spec=self._bibliothek.hole(meta['id'])['spec']
            cfg=spec['output_format'];page=spec['page']
            values=[meta['name'],f"{page['size']} · {'Brief' if cfg['art']=='brief' else 'Digital'}",
                    f"v{meta['revision']}",meta.get('status','Entwurf'),meta.get('geaendert','')]
            for col,value in enumerate(values):
                item=QTableWidgetItem(str(value));item.setData(Qt.UserRole,meta['id'])
                self.table.setItem(row,col,item)
            if selected==meta['id']:self.table.selectRow(row)
        if entries and not self.auswahl():self.table.setCurrentCell(0,0);self.table.selectRow(0)
        self.count.setText(f'{len(entries)} Ausgabetypen · versionierte Benutzerablage')
        self._auswahl_aktualisieren()
        self.liste_aktualisiert.emit()

    def _auswahl_aktualisieren(self):
        super()._auswahl_aktualisieren()
        if hasattr(self, 'btn_preview'):
            self.btn_preview.setEnabled(bool(self.auswahl()))

    def vorschau(self):
        ident = self.auswahl()
        if not ident:
            QMessageBox.information(self, 'Ausgabetypen', 'Bitte zuerst einen Ausgabetyp auswählen.')
            return
        if self._source is not None:
            source = self._source
            record = source.selected(ident)
            if record:
                source.preview(ident, lambda pdf: self._show_example(pdf, record['name'])
                               if self.isVisible() and self.auswahl() == ident else None,
                               lambda err: QMessageBox.warning(self, 'Ausgabetyp-Vorschau', str(err)))
            return
        try:
            from integrations.reportlab_designer.vendor.output_formats import preview_document, output_choice
            from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec, beispieldaten
            from integrations.reportlab_designer.vendor.app.spec import load_spec
            from integrations.reportlab_designer.vendor.app.render import render_pdf
            from ui.pdf_render import PdfPreviewWidget
            record = self._bibliothek.hole(ident)
            context = beispieldaten()
            context['beleg']['_word_record'] = {'ausgabe': output_choice(record)}
            pdf = render_pdf(load_spec(bind_spec(preview_document(record['spec']), context)))
            self._show_example(pdf, record['meta']['name'])
        except Exception as exc:
            QMessageBox.warning(self, 'Ausgabetyp-Vorschau', str(exc))

    def _show_example(self, pdf, name):
        from ui.pdf_render import PdfPreviewWidget
        dialog = QDialog(self)
        dialog.setWindowTitle('Beispielvorschau · ' + name)
        layout = QVBoxLayout(dialog)
        caption = QLabel('Formatansicht im Beispieldokument · erste Seite und Folgeseite')
        layout.addWidget(caption)
        viewer = PdfPreviewWidget(dialog)
        layout.addWidget(viewer, 1)
        viewer.load(pdf)
        close = QPushButton('Schließen')
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        from ui.sizing import fit_to_screen
        fit_to_screen(dialog, 840, 810, min_w=520, min_h=440)
        dialog.exec()

    def neu(self):
        source = self._source
        if source is not None and not source.can_write():
            return
        registry = source.registry if source is not None else None
        # Die technischen Grundeigenschaften werden nur beim Anlegen gewählt.
        # Im Briefkopf-Designer bleiben anschließend ausschließlich Gestaltung
        # und unter „Seite“ die Seitengeometrie editierbar.
        dialog=QDialog(self)
        dialog.setWindowTitle('Neuen Ausgabetyp anlegen')
        layout=QVBoxLayout(dialog)
        fields=QFormLayout()
        name=QLineEdit(dialog)
        name.setPlaceholderText('z. B. Firmenbrief C4')
        fields.addRow('Bezeichnung:',name)
        kind=QComboBox(dialog)
        kind.addItem('Digitales Dokument','digital')
        kind.addItem('Brief / Druckausgabe','brief')
        fields.addRow('Ausgabeart:',kind)
        envelope=QComboBox(dialog)
        for label,key in (('DIN lang · Fenster links','din-lang'),
                          ('C6/5 · Fenster oben','c6-5'),
                          ('C5 · Fenster oben','c5'),
                          ('C4 · Fenster oben','c4'),
                          ('Ohne Fenster / Etikett','ohne-fenster')):
            envelope.addItem(label,key)
        env_label=QLabel('Umschlag / Fenster:',dialog)
        fields.addRow(env_label,envelope)
        form=QComboBox(dialog)
        form.addItem('Form B','B')
        form.addItem('Form A','A')
        form_label=QLabel('DIN 5008:',dialog)
        fields.addRow(form_label,form)
        paper=QComboBox(dialog)
        for value in ('A4','A5','A3','A6','B4','B5','letter','legal'):
            paper.addItem(value,value)
        fields.addRow('Papierformat:',paper)
        orientation=QComboBox(dialog)
        orientation.addItem('Hochformat','portrait')
        orientation.addItem('Querformat','landscape')
        fields.addRow('Ausrichtung:',orientation)
        def update():
            brief=kind.currentData()=='brief'
            for widget in (envelope,env_label,form,form_label):widget.setVisible(brief)
        kind.currentIndexChanged.connect(update)
        layout.addLayout(fields)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel,dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        update()
        if dialog.exec()!=QDialog.Accepted or not name.text().strip():return
        try:
            spec=format_spec(name.text().strip(),art=kind.currentData(),umschlag=envelope.currentData())
            spec['output_format']['brief_form']=form.currentData()
            spec['page']['size']=paper.currentData()
            spec['page']['orientation']=orientation.currentData()
            if source is not None:
                from server.portable_design import validate_design
                from uuid import uuid4
                if source.registry is registry and source.can_write():
                    source._open({'id':str(uuid4()), 'revision':0, 'kind':'output',
                                  'spec':validate_design(spec,'output')})
                return
            meta=self._bibliothek.anlegen(name.text().strip(),spec=spec)
            self.refresh();self.waehlen(meta['id']);self._starten(meta['id'])
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'Ausgabetyp',str(exc))
