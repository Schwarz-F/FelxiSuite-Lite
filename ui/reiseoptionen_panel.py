"""One visible hotel option at a time, unlimited additions using existing form schemas."""
from copy import deepcopy
import json
import re
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QGridLayout,QStackedWidget,
                               QComboBox,QPushButton,QMessageBox,QLabel,QLineEdit,QCheckBox,QSizePolicy)
from core.reiseoptionen import hotel_ids


class _HotelOptionSeite(QWidget):
    """Dieselbe Bildmaske neben den Feldern oder kompakt oberhalb."""
    _seitenleiste_ab = 620

    def __init__(self):
        super().__init__()
        self.raster = QGridLayout(self)
        self.raster.setContentsMargins(0, 0, 0, 0)
        self.raster.setHorizontalSpacing(12)
        self.raster.setVerticalSpacing(8)
        self.raster.setColumnStretch(0, 1)
        self.eingaben = QWidget()
        self.form = QFormLayout(self.eingaben)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setVerticalSpacing(10)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.foto = None
        self._foto_rechts = None
        self.raster.addWidget(self.eingaben, 0, 0)

    def foto_formular(self):
        self.foto = QWidget()
        self.foto.setObjectName("hoteloptionFoto")
        self.foto.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        form = QFormLayout(self.foto)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        # Die feste Bildgröße und ihre integrierten Aktionen bleiben ein Block.
        self._anordnen()
        return form

    def _anordnen(self):
        if self.foto is None:
            return
        rechts = self.width() >= self._seitenleiste_ab
        if rechts == self._foto_rechts:
            return
        self._foto_rechts = rechts
        self.raster.removeWidget(self.eingaben)
        self.raster.removeWidget(self.foto)
        if rechts:
            self.raster.addWidget(self.eingaben, 0, 0)
            self.raster.addWidget(self.foto, 0, 1, Qt.AlignTop | Qt.AlignRight)
        else:
            self.raster.addWidget(self.foto, 0, 0, Qt.AlignLeft | Qt.AlignTop)
            self.raster.addWidget(self.eingaben, 1, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._anordnen()


class HoteloptionenPanel(QWidget):
    def __init__(self, editor, definitions, values, parent=None, *, allow_empty=False):
        super().__init__(parent)
        self.editor=editor
        self.definitions=deepcopy(definitions)
        self.ids=[]
        self._next_ident=1
        self.pages={}
        self._loading=True
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        bar=QHBoxLayout()
        self.previous=QPushButton('‹');self.previous.setToolTip('Vorherige Hoteloption')
        self.next=QPushButton('›');self.next.setToolTip('Nächste Hoteloption')
        self.combo=QComboBox();self.combo.setMinimumWidth(180)
        self.add=QPushButton('+ Option');self.add.setToolTip('Weitere Hoteloption hinzufügen')
        self.remove=QPushButton('−');self.remove.setToolTip('Aktuelle Hoteloption entfernen')
        for w in (self.previous,self.combo,self.next,self.add,self.remove):bar.addWidget(w)
        self.empfehlungen=QStackedWidget(); bar.addWidget(self.empfehlungen)
        self._nightly={}
        bar.setStretch(1,1);layout.addLayout(bar)
        self.combo.currentIndexChanged.connect(self.empfehlungen.setCurrentIndex)
        self.stack=QStackedWidget();layout.addWidget(self.stack)
        self.combo.currentIndexChanged.connect(self.stack.setCurrentIndex)
        self.previous.clicked.connect(lambda:self.cycle(-1))
        self.next.clicked.connect(lambda:self.cycle(1))
        self.add.clicked.connect(lambda:self.add_option())
        self.remove.clicked.connect(self.remove_option)
        for i in hotel_ids(values,include_empty=True) or ([] if allow_empty else [1]): self.add_option(i,notify=False)
        self._loading=False
        self.combo.setCurrentIndex(0)

    def cycle(self, step):
        if self.ids:self.combo.setCurrentIndex((self.combo.currentIndex()+step)%len(self.ids))

    def add_option(self, ident=None, notify=True):
        ident=ident or self._next_ident
        self._next_ident=max(self._next_ident, ident+1)
        page = _HotelOptionSeite()
        form = page.form
        exact=[f for f in self.definitions if f['key'].startswith(f'hotel{ident}.')]
        primary=[f for f in self.definitions if f['key'].startswith('hotel1.')]
        if not primary and self.definitions:
            prefix=self.definitions[0]['key'].split('.')[0]+'.'
            primary=[f for f in self.definitions if f['key'].startswith(prefix)]
        empfehlung=QWidget(); empfehlung_row=QHBoxLayout(empfehlung)
        empfehlung_row.setContentsMargins(0,0,0,0)
        prototypes=deepcopy(exact or primary)
        for standard in primary:
            if standard['key'].endswith(('.stornierbar_bis', '.empfehlung')) and not any(
                    f['key'].split('.',1)[1] == standard['key'].split('.',1)[1] for f in prototypes):
                index = next((i+1 for i,f in enumerate(prototypes)
                              if f['key'].endswith('.kostenlose_stornierung')), len(prototypes))
                prototypes.insert(index, deepcopy(standard))
        # Legacy options use photo fields from the editable prototype; deliberately
        # removed fields stay removed after saving in the form designer.
        for photo in primary:
            suffix=photo['key'].split('.',1)[1]
            if suffix in ('foto','foto_url','foto_quelle') and not any(f['key'].endswith('.'+suffix) for f in prototypes):
                prototypes.append(deepcopy(photo))
        for field in prototypes:
            prefix=field['key'].split('.',1)[0]+'.'
            def target(key):
                return f'hotel{ident}.'+key[len(prefix):] if isinstance(key,str) and key.startswith(prefix) else key
            condition=field.get('sichtbar_wenn')
            if condition:condition['feld']=target(condition['feld'])
            if field.get('typ')=='Summe':
                field['optionen']=','.join(target(key.strip()) for key in field.get('optionen','').split(','))
            for mapping in ('zuordnungen','formular_zuordnungen'):
                if isinstance(field.get(mapping),dict):
                    field[mapping]={key:target(value) for key,value in field[mapping].items()}
            field['key']=re.sub(r'^hotel[0-9]+\.',f'hotel{ident}.',field['key'])
            field['label']=re.sub(r'^Option [0-9]+:\s*','',field['label'])
            if field['key'].endswith('.anbieter'):
                from ui.reise_anbieter_feld import anbieter_feld, anbieter_aktualisieren
                widget = anbieter_feld(self.editor, field)
                anbieter_aktualisieren(self.editor, widget, "Hotel")
            else:
                widget=self.editor._formular_feld_widget(field)
            if field['key'].endswith('.foto') and hasattr(widget,'setPreviewSize'):
                widget.changed.connect(lambda ident=ident:self._manual_photo(ident))
            self.editor._formular_widgets[field['key']]=widget
            self.editor._formular_felder.append(field)
            if not field.get('sichtbar_wenn') and isinstance(widget, QCheckBox) and ('empfehl' in field['label'].casefold()
                                                   or field['key'].endswith('.empfehlung')):
                widget.setText(field['label'])
                empfehlung_row.addWidget(widget)
                row_layout=empfehlung_row
            else:
                row_layout = (page.foto_formular() if field['key'].endswith('.foto')
                              and getattr(widget, 'bild_aktionen', None) is not None else form)
                row_layout.addRow(field['label']+(' *' if field.get('pflicht') else '')+':',widget)
            if field['key'].endswith('.preis_wert'):
                label=QLabel("Preis pro Nacht (berechnet)")
                wert=QLineEdit(); wert.setReadOnly(True); wert.setAccessibleName(label.text())
                form.addRow(label,wert); form.setRowVisible(wert,False)
                self._nightly[ident]=(form,wert)
            if field['key'].endswith('.name'):
                signal=getattr(widget,'textChanged',None) or getattr(widget,'changed',None)
                if signal is not None:signal.connect(self.refresh_titles)
            if field.get('sichtbar_wenn') and isinstance(row_layout, QFormLayout):
                self.editor._bedingte_form_rows[field['key']]=(row_layout,widget)
        self.ids.append(ident);self.pages[ident]=page
        self.stack.addWidget(page);self.empfehlungen.addWidget(empfehlung)
        self.combo.addItem(f'Option {len(self.ids)}',ident)
        self.combo.setCurrentIndex(len(self.ids)-1)
        link_registrieren = getattr(self, "_reise_link_feld", None)
        if link_registrieren:
            link_registrieren(ident)
        if notify and not self._loading:self.editor._formular_geaendert()
        return ident

    def refresh_prices(self, values):
        from core.reiseoptionen import hotel_preisansicht

        for ident in self.ids:
            date_nights, _, nightly = hotel_preisansicht(values, ident)
            naechte=self.editor._formular_widgets.get(f'hotel{ident}.naechte')
            if isinstance(naechte,QLineEdit):
                naechte.setPlaceholderText(f'{date_nights} (aus Reisedaten)' if date_nights else '')
                naechte.setToolTip(f'{date_nights} Nächte aus An- und Abreise' if date_nights
                                   else 'Ohne vollständigen Zeitraum ist die Anzahl manuell verwendbar.')
            if ident in self._nightly:
                form, widget=self._nightly[ident]
                widget.setText(nightly)
                form.setRowVisible(widget,bool(nightly))

    def _manual_photo(self, ident):
        # A locally selected/replaced photo no longer has the old web attribution.
        self.editor._ziel_setzen(f'hotel{ident}.foto_quelle', '')
        self.editor._ziel_setzen(f'hotel{ident}.foto_url', '')

    def refresh_titles(self,*_):
        for pos,ident in enumerate(self.ids):
            widget=self.editor._formular_widgets.get(f'hotel{ident}.name')
            name=widget.text().strip() if widget is not None and hasattr(widget,'text') else ''
            self.combo.setItemText(pos,f'Option {pos+1}'+(' · '+name[:60] if name else ''))

    def remove_option(self):
        if not self.ids:return
        pos=self.combo.currentIndex();ident=self.ids[pos]
        answer=QMessageBox.question(self,'Hoteloption entfernen','Diese Hoteloption einschließlich Foto entfernen?',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
        if answer!=QMessageBox.Yes:return
        page=self.pages.pop(ident)
        prefix=f'hotel{ident}.'
        for key in list(self.editor._formular_widgets):
            if key.startswith(prefix):
                del self.editor._formular_widgets[key]
                self.editor._bedingte_form_rows.pop(key,None)
        self.editor._formular_felder[:]=[f for f in self.editor._formular_felder if not f['key'].startswith(prefix)]
        checkbox_page=self.empfehlungen.widget(pos)
        self.empfehlungen.removeWidget(checkbox_page); checkbox_page.deleteLater()
        self._nightly.pop(ident,None)
        self.ids.pop(pos);self.stack.removeWidget(page);self.combo.removeItem(pos);page.deleteLater()
        self.refresh_titles();self.editor._formular_geaendert()

    def state(self):
        return json.dumps(self.ids)
