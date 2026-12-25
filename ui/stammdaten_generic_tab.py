"""Gemeinsames Master-Detail-Grundgerüst für eigene Stammdatenbereiche.

Links Datensatzliste, rechts die tatsächlich konfigurierten Registerkarten.
Formulare/Filter werden aus derselben Felddefinition erzeugt wie im Designer.
"""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QLineEdit,QComboBox,QCheckBox,QTextEdit,QDateEdit,QTabWidget,
    QFormLayout,QTreeWidget,QTreeWidgetItem,QSplitter,QMessageBox,QSizePolicy,QStackedWidget)
from core.stammdaten_eigenschaften import laden, modus_sichtbar
from core.stammdaten_bereiche import datensaetze, schreiben, entfernen
from ui.stammdaten_splitview import splitter_absichern, DetailEditMode
from ui.spalten_wahl import installiere_spaltenwahl, wende_zustand_an


class EigeneStammdatenTab(QWidget):
    """Mit eigenständigen Datensätzen und einem konfigurierbaren Formulartab."""
    def __init__(self, ident, titel, parent=None):
        super().__init__(parent)
        self.ident=ident
        self.setObjectName('eigenerStammdatenbereich_' + ident)
        self._rec=None
        self._widgets={}
        self._filter_widgets={}
        self._records=[]
        self._cfg={}
        self._building=False
        root=QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(root, oben=6, unten=8)
        actions=QHBoxLayout()
        self.title_label=QLabel(titel)
        actions.addWidget(self.title_label)
        self.neu_btn=QPushButton('Neu')
        self.save_btn=QPushButton('Speichern')
        self.delete_btn=QPushButton('Löschen')
        self.reload_btn=QPushButton('Aktualisieren')
        for widget in (self.neu_btn,self.save_btn,self.delete_btn,self.reload_btn):
            actions.addWidget(widget)
        actions.addStretch()
        self.actions_host=QWidget()
        self.actions_host.setLayout(actions)
        root.addWidget(self.actions_host)
        self.filters_host=QWidget()
        self.filters_layout=QHBoxLayout(self.filters_host)
        self.filters_layout.setContentsMargins(0,0,0,0)
        self.filters_layout.setSpacing(8)
        root.addWidget(self.filters_host)
        self.splitter=QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        root.addWidget(self.splitter,1)
        left=QWidget()
        left_layout=QVBoxLayout(left)
        left_layout.setContentsMargins(0,0,0,0)
        self.suche=QLineEdit()
        self.suche.setProperty("glasSuchfeld", True)
        self.suche.setPlaceholderText('Datensätze durchsuchen …')
        self.suche.setMinimumHeight(31)
        self.suche.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.filters_layout.addWidget(self.suche, 1)
        self.tree=QTreeWidget()
        self.tree.setHeaderLabels(['Datensatz'])
        self.tree.setToolTip('Rechtsklick auf eine Spaltenüberschrift: Spalten ein-/ausblenden')
        self.tree.setSortingEnabled(True)
        self.tree.setAlternatingRowColors(True)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.tree, mindestbreite=95)
        # Die responsive Berechnung bezieht bereits die letzte Spalte ein.
        # Qt-StretchLastSection würde ihre Breite unabhängig nachziehen.
        self.tree.header().setStretchLastSection(False)
        installiere_spaltenwahl(self.tree, 'stammdaten.'+ident)
        self.tree.setRootIsDecorated(False)
        self.tree.viewport().installEventFilter(self)
        self.empty_label=QLabel('Noch keine Datensätze vorhanden.\n'
            'Erstelle über „Neu“ im Ribbon deinen ersten Eintrag.')
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setStyleSheet('color:#a8a8a8; padding:16px;')
        left_layout.addWidget(self.empty_label)
        left_layout.addWidget(self.tree,1)
        self.record_count=QLabel('0 Datensätze')
        self.record_count.setStyleSheet('color:#919191;')
        left_layout.addWidget(self.record_count)
        self.splitter.addWidget(left)
        self.detail_host=QWidget()
        detail_layout=QVBoxLayout(self.detail_host)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.editor_tabs=QTabWidget()
        self.editor_tabs.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        self.detail_stack=QStackedWidget()
        self.detail_stack.addWidget(self.editor_tabs)
        self.intro=QWidget()
        intro_layout=QVBoxLayout(self.intro)
        intro_layout.addStretch(2)
        intro_title=QLabel('Stammdaten verwalten')
        intro_title.setAlignment(Qt.AlignCenter)
        intro_title.setStyleSheet('font-size:17px;font-weight:600;')
        intro_layout.addWidget(intro_title)
        intro_info=QLabel('Wähle links einen Eintrag aus.\n'
            'Über „Neu“ im Ribbon kannst du einen Datensatz anlegen.\n'
            'Register und Felder werden unter Einstellungen → Daten verwaltet.')
        intro_info.setAlignment(Qt.AlignCenter)
        intro_info.setWordWrap(True)
        intro_info.setStyleSheet('color:#989898;line-height:150%;')
        intro_layout.addWidget(intro_info)
        intro_layout.addStretch(3)
        self.detail_stack.addWidget(self.intro)
        self.detail_stack.setCurrentWidget(self.intro)
        self.edit_mode=DetailEditMode(self.editor_tabs, direkt=True,on_save=self.speichern,on_cancel=self._auswahl_oder_leeren)
        # Der Bearbeitungszustand ist an den deaktivierten Feldern und
        # der Bearbeiten-Aktion erkennbar. Keine redundante Textzeile.
        self.editor_hint=QLabel('', self.detail_host)
        self.editor_hint.hide()
        self.edit_mode.in_tab_leiste(self.editor_tabs)
        from ui.flat_detail_tabs import ohne_register_trennlinie
        ohne_register_trennlinie(self.editor_tabs)
        detail_layout.addWidget(self.detail_stack,1)
        from ui.stammdaten_splitview import abschlussleiste
        bottom, self.bottom_save, self.bottom_delete = abschlussleiste(
            self.detail_host, speichern=self.speichern, loeschen=self.loeschen)
        detail_layout.addLayout(bottom)
        self.splitter.addWidget(self.detail_host)
        splitter_absichern(self.splitter)
        self.splitter.setStretchFactor(0,2)
        self.splitter.setStretchFactor(1,3)
        self.splitter.setSizes([420,630])
        from ui.stammdaten_splitview import installiere_detailfenster
        self.detail_manager = installiere_detailfenster(
            self.splitter, self.tree, self.detail_host, titel=titel,
            edit_mode=self.edit_mode,
            can_edit=lambda: not bool(self._rec and self._rec.get('quelle_bereich')))
        self.neu_btn.clicked.connect(self.neu)
        self.save_btn.clicked.connect(self.speichern)
        self.delete_btn.clicked.connect(self.loeschen)
        self.reload_btn.clicked.connect(self.refresh)
        self.suche.textChanged.connect(self._filtern)
        self.tree.itemSelectionChanged.connect(self._auswahl)
        self.refresh()
        self.edit_mode.reset(bearbeitbar=not bool(self._rec and self._rec.get('quelle_bereich')))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.splitter.setOrientation(Qt.Horizontal)
        self.detail_manager.aktualisieren()

    def eventFilter(self, obj, event):
        from shiboken6 import isValid
        tree = getattr(self, 'tree', None)
        if (tree is not None and isValid(tree) and obj is tree.viewport()
                and event.type() == QEvent.MouseButtonPress
                and tree.itemAt(event.position().toPoint()) is None):
            tree.clearSelection()
            host = getattr(self, 'detail_host', None)
            if host is not None and isValid(host):
                host.hide()
        return super().eventFilter(obj, event)

    def _feld_widget(self, f):
        typ=f.get('typ','Text')
        if typ=='Verknüpfung':
            from core.stammdaten_verknuepfungen import auswahl
            combo=QComboBox()
            combo.setProperty('verknuepfung',True)
            combo.addItem('— nicht verknüpft —','')
            for ref,name,_ in auswahl(f.get('quelle')):
                combo.addItem(name,ref)
            return combo
        if typ=='Ja/Nein':
            return QCheckBox()
        if typ=='Auswahl':
            w=QComboBox()
            w.setEditable(False)
            w.addItem('')
            w.addItems([t.strip() for t in f.get('optionen','').split(',') if t.strip()])
            return w
        if typ=='Mehrzeilig':
            w=QTextEdit()
            w.setMaximumHeight(100)
            return w
        if typ=='Datum':
            w=QLineEdit()
            w.setPlaceholderText('JJJJ-MM-TT')
            return w
        w=QLineEdit()
        w.setPlaceholderText(str(f.get('standard','')))
        return w

    def _lesen(self,w):
        if isinstance(w,QCheckBox): return w.isChecked()
        if isinstance(w,QComboBox):
            return w.currentData() if w.property('verknuepfung') else w.currentText()
        if isinstance(w,QTextEdit): return w.toPlainText()
        return w.text()

    def _setzen(self,w,value):
        if isinstance(w,QCheckBox): w.setChecked(bool(value));return
        if isinstance(w,QComboBox):
            i=(w.findData(str(value or '')) if w.property('verknuepfung')
               else w.findText(str(value or '')))
            w.setCurrentIndex(max(0,i));return
        if isinstance(w,QTextEdit): w.setPlainText(str(value or ''));return
        w.setText(str(value or ''))

    def _struktur(self):
        self._cfg=laden(self.ident)
        self.editor_tabs.clear()
        self._widgets={}
        for name in self._cfg['tabs']:
            contents=QWidget()
            form=QFormLayout(contents)
            form.setContentsMargins(8,8,8,0)
            form.setSpacing(9)
            for f in self._cfg['felder']:
                if f['tab']!=name or not modus_sichtbar(f.get('modus'),'erweitert'):
                    continue
                wd=self._feld_widget(f)
                form.addRow(f['label']+(' *' if f.get('pflicht') else '')+':',wd)
                self._widgets[f['key']]=wd
                if f.get('typ') == 'Verknüpfung':
                    wd.currentIndexChanged.connect(
                        lambda _idx, feld=f, widget=wd: self._mapping_uebernehmen(feld,widget))
            if not form.rowCount():
                form.addRow(QLabel('Dieses Register enthält noch keine Felder.'))
            from ui.responsive_forms import form_scroll
            self.editor_tabs.addTab(form_scroll(contents, rahmen=False, detail=True), name)
        while self.filters_layout.count():
            it=self.filters_layout.takeAt(0)
            widget=it.widget()
            if widget is not None and widget is not self.suche:
                widget.deleteLater()
        self.filters_layout.addWidget(self.suche, 1)
        self._filter_widgets={}
        mapping={f['key']:f for f in self._cfg['felder']}
        for key in self._cfg.get('filter',[]):
            f=mapping.get(key)
            if f is None: continue
            label=QLabel(f['label']+':')
            combo=QComboBox()
            combo.setMinimumWidth(105)
            combo.setMinimumHeight(31)
            combo.currentIndexChanged.connect(self._filtern)
            self.filters_layout.addWidget(label)
            self.filters_layout.addWidget(combo)
            self._filter_widgets[key]=combo
        self.filters_layout.addStretch()
        self.filters_host.show()  # die Suche bleibt auch ohne Filter sichtbar

    def _mapping_uebernehmen(self, feld, combo):
        if self._building or not self.edit_mode.editing or not combo.currentData():
            return
        from core.stammdaten_verknuepfungen import hole, mapping_anwenden
        source=hole(feld.get('quelle'),combo.currentData())
        if source is None:
            return
        for target, value in mapping_anwenden(source,feld.get('zuordnungen') or {}).items():
            if target in self._widgets:
                self._setzen(self._widgets[target],value)

    def refresh(self):
        prev=self._rec.get('id') if self._rec else None
        self._building=True
        self._records=datensaetze(self.ident)
        # Freigaben erscheinen in diesem Bereich als LIVE-Referenz,
        # ohne einen zweiten bearbeitbaren Datensatz zu erzeugen.
        from core.stammdaten_freigaben import virtuelle_datensaetze
        self._records += virtuelle_datensaetze(self.ident,vorhanden=self._records)
        self._struktur()
        for key,combo in self._filter_widgets.items():
            combo.addItem('Alle')
            values={str(x.get('formular_werte',{}).get(key,'') or '') for x in self._records}
            combo.addItems(sorted(v for v in values if v))
        self._building=False
        self._filtern()
        self.edit_mode.reset(bearbeitbar=not bool(self._rec and self._rec.get('quelle_bereich')))
        self.bottom_delete.setEnabled(self._rec is not None)
        if prev:
            for i in range(self.tree.topLevelItemCount()):
                item=self.tree.topLevelItem(i)
                if item.data(0,Qt.UserRole)==prev:
                    self.tree.setCurrentItem(item);break
        if self.tree.currentItem() is None and self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        if self.tree.currentItem() is None:
            self.detail_stack.setCurrentWidget(self.intro)

    def _titel(self,rec):
        werte=rec.get('formular_werte',{})
        if not werte:return rec['id'][:8]
        for f in self._cfg['felder']:
            value=werte.get(f['key'])
            if value and isinstance(value,str):return value[:90]
        return rec['id'][:8]

    def _filtern(self,*_):
        if self._building:return
        current=self._rec.get('id') if self._rec else None
        self.tree.blockSignals(True)
        self.tree.clear()
        fields=self._cfg.get('felder',[])
        labels=['Datensatz']+[f['label'] for f in fields]
        self.tree.setColumnCount(len(labels))
        self.tree.setHeaderLabels(labels)
        text=self.suche.text().strip().casefold()
        for rec in self._records:
            werte=rec.get('formular_werte',{})
            if text and text not in ' '.join(str(v) for v in werte.values()).casefold():continue
            if any(combo.currentIndex()>0 and str(werte.get(key,'') or '')!=combo.currentText()
                   for key,combo in self._filter_widgets.items()):continue
            item=QTreeWidgetItem([self._titel(rec)]+[str(werte.get(f['key'],'') or '') for f in fields])
            item.setData(0,Qt.UserRole,rec['id'])
            self.tree.addTopLevelItem(item)
            if rec['id']==current:self.tree.setCurrentItem(item)
        self.tree.blockSignals(False)
        visible=self.tree.topLevelItemCount()
        self.record_count.setText(f'{visible} von {len(self._records)} Datensätzen')
        self.empty_label.setVisible(visible==0)
        wende_zustand_an(self.tree, "stammdaten."+self.ident)
        self.tree._dynamische_spalten.schedule()

    def _auswahl(self):
        item=self.tree.currentItem()
        if item is None:return
        self.detail_host.show()
        self.detail_manager.aktualisieren()
        key=item.data(0,Qt.UserRole)
        rec=next((x for x in self._records if x['id']==key),None)
        if rec is None:return
        self._rec=rec
        self.detail_stack.setCurrentWidget(self.editor_tabs)
        for f in self._cfg['felder']:
            if f['key'] in self._widgets:
                self._setzen(self._widgets[f['key']],rec.get('formular_werte',{}).get(f['key'],f.get('standard','')))
        verknuepft = bool(rec.get('quelle_bereich'))
        self.edit_mode.reset(bearbeitbar=not verknuepft)
        self.bottom_save.setEnabled(not verknuepft)
        self.bottom_delete.setEnabled(not verknuepft)
        if verknuepft:
            self.editor_tabs.setToolTip('Verknüpfter Datensatz: Änderungen bitte im Quellbereich vornehmen.')
        else:
            self.editor_tabs.setToolTip('')

    def _auswahl_oder_leeren(self):
        if self._rec:
            self._auswahl()
        else:
            self.neu()

    def neu(self):
        self.tree.clearSelection()
        self.detail_stack.setCurrentWidget(self.editor_tabs)
        self._rec=None
        self.bottom_save.setEnabled(True)
        self.bottom_delete.setEnabled(False)
        self.editor_tabs.setToolTip('')
        for f in self._cfg['felder']:
            if f['key'] in self._widgets:
                self._setzen(self._widgets[f['key']],f.get('standard',''))
        self.editor_tabs.setCurrentIndex(0)
        self.edit_mode.reset()
        self.edit_mode.set_editing(True)
        self.detail_manager.oeffnen()

    def speichern(self):
        if self._rec and self._rec.get('quelle_bereich'):
            QMessageBox.information(self,'Verknüpfter Datensatz',
                'Dieser Datensatz wird im Quellbereich bearbeitet.')
            return False
        werte={key:self._lesen(w) for key,w in self._widgets.items()}
        for f in self._cfg['felder']:
            if f.get('pflicht') and f['key'] in werte and not str(werte[f['key']]).strip():
                QMessageBox.warning(self,'Pflichtfeld',f'Bitte {f["label"]} ausfüllen.')
                return False
        rec=dict(self._rec or {})
        # Invisible fields retain old stored data.
        rec['formular_werte']={**rec.get('formular_werte',{}),**werte}
        try:
            gespeichert=schreiben(self.ident,rec,rec.get('version'))
        except (ValueError,OSError) as error:
            QMessageBox.warning(self,'Speichern fehlgeschlagen',str(error))
            return False
        self._rec=gespeichert
        self.refresh()
        self.edit_mode.reset()
        return True

    def loeschen(self):
        rec=self._rec
        if rec is None:return
        if rec.get('quelle_bereich'):
            QMessageBox.information(self,'Verknüpfter Datensatz',
                'Die Verknüpfung wird im Quellbereich über das Ja/Nein-Feld gesteuert.')
            return
        if QMessageBox.question(self,'Datensatz löschen','Diesen Datensatz endgültig löschen?')!=QMessageBox.Yes:
            return
        try:
            entfernen(self.ident,rec['id'],rec.get('version',1))
        except (ValueError,OSError) as error:
            QMessageBox.warning(self,'Löschen fehlgeschlagen',str(error))
            return
        self._rec=None
        self.refresh()
        self.neu()

    def bearbeiten(self):
        """Ausgewählten Datensatz bearbeiten, ohne selbst zu speichern."""
        if self._rec is None or self._rec.get('quelle_bereich'):
            return False
        self.edit_mode.set_editing(True)
        return self.detail_manager.oeffnen()

    def spalten_oeffnen(self):
        from ui.spalten_wahl import SpaltenAuswahlDialog, anwenden_und_speichern
        dlg=SpaltenAuswahlDialog(self.tree,self)
        if dlg.exec()==dlg.Accepted:
            sichtbar,reihenfolge=dlg.ergebnis()
            anwenden_und_speichern(self.tree,'stammdaten.'+self.ident,
                                   sichtbar,reihenfolge)
