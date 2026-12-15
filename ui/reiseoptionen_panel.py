"""One visible hotel option at a time, unlimited additions using existing form schemas."""
from copy import deepcopy
import json
import re
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QStackedWidget,
                               QComboBox,QPushButton,QMessageBox)
from core.reiseoptionen import hotel_ids


class HoteloptionenPanel(QWidget):
    def __init__(self, editor, definitions, values, parent=None):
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
        bar.setStretch(1,1);layout.addLayout(bar)
        self.stack=QStackedWidget();layout.addWidget(self.stack)
        self.combo.currentIndexChanged.connect(self.stack.setCurrentIndex)
        self.previous.clicked.connect(lambda:self.cycle(-1))
        self.next.clicked.connect(lambda:self.cycle(1))
        self.add.clicked.connect(lambda:self.add_option())
        self.remove.clicked.connect(self.remove_option)
        for i in hotel_ids(values,include_empty=True) or [1]: self.add_option(i,notify=False)
        self._loading=False
        self.combo.setCurrentIndex(0)

    def cycle(self, step):
        if self.ids:self.combo.setCurrentIndex((self.combo.currentIndex()+step)%len(self.ids))

    def add_option(self, ident=None, notify=True):
        ident=ident or self._next_ident
        self._next_ident=max(self._next_ident, ident+1)
        page=QWidget();form=QFormLayout(page);form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        exact=[f for f in self.definitions if f['key'].startswith(f'hotel{ident}.')]
        primary=[f for f in self.definitions if f['key'].startswith('hotel1.')]
        if not primary and self.definitions:
            prefix=self.definitions[0]['key'].split('.')[0]+'.'
            primary=[f for f in self.definitions if f['key'].startswith(prefix)]
        prototypes=deepcopy(exact or primary)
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
            widget=self.editor._formular_feld_widget(field)
            if field['key'].endswith('.foto') and hasattr(widget,'setPreviewSize'):
                widget.setPreviewSize(480,140)
                widget.changed.connect(lambda ident=ident:self._manual_photo(ident))
            self.editor._formular_widgets[field['key']]=widget
            self.editor._formular_felder.append(field)
            form.addRow(field['label']+(' *' if field.get('pflicht') else '')+':',widget)
            if field['key'].endswith('.name'):
                signal=getattr(widget,'textChanged',None) or getattr(widget,'changed',None)
                if signal is not None:signal.connect(self.refresh_titles)
            if field.get('sichtbar_wenn'):
                self.editor._bedingte_form_rows[field['key']]=(form,widget)
        self.ids.append(ident);self.pages[ident]=page
        self.stack.addWidget(page);self.combo.addItem(f'Option {len(self.ids)}',ident)
        self.combo.setCurrentIndex(len(self.ids)-1)
        if notify and not self._loading:self.editor._formular_geaendert()
        return ident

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
        self.ids.pop(pos);self.stack.removeWidget(page);self.combo.removeItem(pos);page.deleteLater()
        self.refresh_titles();self.editor._formular_geaendert()

    def state(self):
        return json.dumps(self.ids)
