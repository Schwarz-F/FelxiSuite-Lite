"""Bindet AS-IS-Dokumenttypen- und Vorlagenwidgets an den zentralen Katalog."""
from PySide6.QtCore import Qt,QSignalBlocker,QBuffer,QByteArray,QIODevice
from PySide6.QtWidgets import QTableWidgetItem,QMenu
from server.portable_design import TYPE_CODES,CONTRACT_TYPE_CODES,TRAVEL_TYPE_CODES


def list_types(tab):
    previous=tab._aktuell;rows=[];source=tab._source
    term=tab.suche.text().strip().casefold()
    if source._active():
        for binding in source.bindings:
            name=TYPE_CODES[binding["code"]]
            art="vertrag" if binding["code"] in CONTRACT_TYPE_CODES else "auftrag" if binding["code"] in TRAVEL_TYPE_CODES else "dokument"
            if tab.typ_filter.currentData() not in (("alle","dokument","vertrag") if art=="vertrag" else ("alle",art)):continue
            if term and term not in name.casefold():continue
            rows.append(dict(name=name,art=art,kategorie="auftrag" if art=="auftrag" else "dokument",central_code=binding["code"],binding=binding))
    tab._zeilen=rows
    with QSignalBlocker(tab.table):
        tab.table.clearSelection();tab.table.setCurrentCell(-1,-1);tab.table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            info=row['binding']['data'] or {};item=source.selected(info.get('template_id'))
            values=(row['name'],'Vertrag' if row['art']=='vertrag' else 'Auftrag' if row['art']=='auftrag' else 'Dokument','',f"{item['name']} · R{info['template_revision']}" if item else 'Nicht zugeordnet',
                    'Zugeordnet' if info else 'Nicht zugeordnet',f"{info['prefix']} · {info['width']} Stellen" if info and row["art"]=="dokument" else '',
                    'Bearbeiten' if source.can_write() else '')
            for col,value in enumerate(values):tab.table.setItem(i,col,QTableWidgetItem(value))
            if previous==(row['art'],row['name']):tab.table.selectRow(i)
    tab.zaehler.setText(f'{len(rows)} Typen');tab._auswahl_aktualisieren()


def list_templates(panel):
    old=getattr(panel,'_vorlagen_auswahl',None)
    source=panel._source;term=panel.vorlagen_suche.text().strip().casefold()
    records=[d for d in source.entries('template') if panel.vorlagen_filter.currentData() in ('alle','reportlab') and (not term or term in d['name'].casefold())]
    links={b['data']['template_id']:TYPE_CODES[b['code']] for b in source.bindings if b['data']}
    with QSignalBlocker(panel.vorlagen_tabelle):
        panel.vorlagen_tabelle.clearSelection();panel.vorlagen_tabelle.setCurrentCell(-1,-1);panel.vorlagen_tabelle.setRowCount(len(records))
        index=-1
        for i,rec in enumerate(records):
            values=(rec['name'],'ReportLab',links.get(rec['id'],'—'),f"Revision {rec['revision']}")
            for col,value in enumerate(values):
                item=QTableWidgetItem(value);item.setData(Qt.UserRole,('reportlab',rec['id']));panel.vorlagen_tabelle.setItem(i,col,item)
            if old==('reportlab',rec['id']):index=i
        if records:panel.vorlagen_tabelle.selectRow(max(0,index));panel.vorlagen_tabelle.setCurrentCell(max(0,index),0)
    panel.vorlagen_count.setText(f'{len(records)} Vorlagen');select_template(panel)


def clear_preview(panel):
    doc=panel._pdf_doc
    if doc is None:
        if panel.preview is not None:panel.preview.clear()
    elif panel._pdf_raster:
        doc._leeren()
    else:
        doc.close()
        buf=getattr(panel,'_preview_buffer',None)
        if buf is not None:buf.close();buf.deleteLater();panel._preview_buffer=None


def select_template(panel):
    panel._central_preview_serial+=1;serial=panel._central_preview_serial
    row=panel.vorlagen_tabelle.currentRow();item=panel.vorlagen_tabelle.item(row,0)
    panel._vorlagen_auswahl=item.data(Qt.UserRole) if item else None
    clear_preview(panel);panel._aktionen_nach_engine()
    selection=panel._vorlagen_auswahl
    if not selection:return
    panel.lbl_preview.setText('PDF-Vorschau (Beispieldaten, wird geladen …)')
    def valid():return panel._source._active() and panel._central_preview_serial==serial and panel._vorlagen_auswahl==selection
    def loaded(data):
        if not valid():return
        try:
            if panel._pdf_raster:panel._pdf_doc.load(data)
            elif panel._pdf_doc is not None:
                buf=QBuffer(panel);buf.setData(QByteArray(data));buf.open(QIODevice.ReadOnly)
                panel._preview_buffer=buf;panel._pdf_doc.load(buf);panel.pdf_view.setDocument(panel._pdf_doc)
            elif panel.preview is not None:panel.preview.setPlainText('PDF-Anzeige nicht verfügbar.')
            panel.lbl_preview.setText('PDF-Vorschau (fiktive Beispieldaten)')
        except Exception as exc:failed(exc)
    def failed(err):
        if valid():clear_preview(panel);panel.lbl_preview.setText('PDF-Vorschau nicht verfügbar: '+str(err))
    panel._source.preview(selection[1],loaded,failed)


def template_menu(panel):
    menu=QMenu(panel)
    for caption in ('Duplizieren','Version wiederherstellen','Archivieren','Standardvorlage nutzen'):
        a=menu.addAction(caption);a.setEnabled(False)
    a=menu.addAction('JSON-Vorlage importieren',panel._source.import_portable);a.setEnabled(panel._source.can_write())
    a=menu.addAction('Aktualisieren',panel._source.refresh);a.setEnabled(panel._source._active())
    menu.exec(panel._vorlage_mehr.mapToGlobal(panel._vorlage_mehr.rect().bottomLeft()))


def list_outputs(dialog):
    old=dialog.auswahl();records=dialog._source.entries('output')
    with QSignalBlocker(dialog.table):
        dialog.table.clearSelection();dialog.table.setCurrentCell(-1,-1);dialog.table.setRowCount(len(records))
        index=-1
        for i,rec in enumerate(records):
            for col,value in enumerate((rec['name'],'ReportLab',f"v{rec['revision']}",'Zentral','—')):
                cell=QTableWidgetItem(value);cell.setData(Qt.UserRole,rec['id']);dialog.table.setItem(i,col,cell)
            if old==rec['id']:index=i
        if records:dialog.table.selectRow(max(0,index));dialog.table.setCurrentCell(max(0,index),0)
    dialog.count.setText(f'{len(records)} Ausgabetypen');dialog._auswahl_aktualisieren()
