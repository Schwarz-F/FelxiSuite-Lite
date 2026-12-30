"""Original POS widgets, scoped centrally read catalog and unbooked memory cart.

The operational Kasse path is never connected or invoked. No local profile,
stock, fiscal, terminal, payment, document, ledger or persistence operations.
"""
from copy import deepcopy
from decimal import Decimal
from uuid import uuid4
from PySide6.QtCore import Qt,QSignalBlocker,QTimer
from PySide6.QtWidgets import QDialog,QLabel,QLineEdit,QSizePolicy,QPushButton,QMessageBox
from core.cash_cart_prepare import MAX_LINES,MAX_COUNT,MAX_GROSS
from core.berechnung import brutto_summe,nachlass_positionen
from pos.kasse_tab import KasseTab,ArtikelKachel
from pos.rabatt_verteilung import rabattfaehig,positionsrabatt_setzen,positionsnachlaesse,neu_verteilen
from pos.rabatt_dialog import RabattDialog,rabatt_betrag
from services.server_cash_cart_prepare import CashCartCatalog,allowed
from services.server_cash_cart_drafts import CashCartDraft,allowed as draft_allowed
from core.cash_cart_snapshot import snapshot,command_from_snapshot,MAX_RECEIPT_DISCOUNTS


class ServerKasseTab(KasseTab):
    def __init__(self,app):
        self.registry=None;self._serial=0;self._cards_epoch=0;self._loaded=False;self._busy=False;self._stale=False
        self._catalog={};self._excluded=0;self._tile_key=None;self._discount_dialog=None;self._ratio=None
        self._draft=None;self._draft_revision=None;self._draft_raw=None;self._draft_base=None;self._draft_pending=None;self._draft_stale_ids=set()
        self._tender_service=None;self._tender_dialog=None
        self._rehearsal_dialog=None;self._rehearsal_scope=False
        super().__init__(app,initial_refresh=False,server_preparation=True)
        self.lbl_gruppe.setText('Ungebuchter Warenkorb – nur Vorbereitung')
        self.lbl_gruppe.setToolTip('Der Warenkorb ist nur in dieser Sitzung vorhanden. Kein Bestand, keine Kassenöffnung, Zahlung, Rechnung oder Quittung.')
        self.lbl_kasse.setText('Kassenvorbereitung – keine Buchung')
        self.btn_open.clicked.disconnect();self.btn_open.setText('ARTIKELSTAND PRÜFEN')
        self.btn_open.setToolTip('Zentrale Preise und Artikelrevisionen neu prüfen; keine Reservierung oder Buchung.')
        self.btn_open.clicked.connect(self.revalidate)
        self.b_kassenoptionen.clicked.disconnect()
        self.b_kassenoptionen.clicked.connect(self._open_cash_rehearsal)
        self._unsupported_buttons=(self.b_gload,self.b_belege,self.b_gs_neu,self.b_gs_ein,self.b_kassenoptionen,
                                   self.btn_bar,self.btn_karte,self.btn_rechnung,self.btn_split,self.b_gclose,self.b_inhaus,self.b_ausserhaus)
        for button in self._unsupported_buttons:
            button.setEnabled(False);button.setToolTip('Operative Funktion im zentralen Vorbereitungsmodus nicht freigegeben.')
        self._preview_buttons=((self.btn_bar,"cash","BAR"),(self.btn_karte,"card","KARTE"),
                               (self.btn_rechnung,"on_account","RECHNUNG"),(self.btn_split,"split","AUFTEILEN"))
        for button,mode,_ in self._preview_buttons:
            button.clicked.disconnect();button.clicked.connect(lambda _checked=False,mode=mode:self._open_tender_preview(mode))
        self.verzehrgruppe.hide();self.b_gclose.hide()
        self.b_gload.clicked.disconnect();self.b_gload.clicked.connect(self.load_draft)
        self.b_belege.clicked.disconnect();self.b_belege.clicked.connect(self.save_draft)
        from pos.server_cash_shortcut_dispatch import ServerShortcutDispatch
        self._server_shortcut_dispatch=ServerShortcutDispatch(self)
        self.clear_scope()

    def _active(self):
        r=self.registry
        return bool(r and self.app.session is r.session and self.app._shared_write_preview and allowed(r.client,r.session))

    def active(self):return self._active()

    def _context(self):
        return bool(self._active() and self.app.tabs is not None and self.app.tabs.currentWidget() is self)

    def has_cart(self):return bool(self._active() and (self.cart or self._draft_pending is not None))

    def _can_change(self):return bool(self._context() and not self._busy and not self.app._busy and not self.app._modal_depth and self._discount_dialog is None and self._draft_pending is None)
    def _can_edit(self):return bool(self._can_change() and self._loaded and not self._stale and (not self._draft or self._draft_revision is not None))

    def _update_controls(self):
        if not hasattr(self,'_unsupported_buttons'):return
        ready=self._can_edit();change=self._can_change()
        self.btn_open.setEnabled(change)
        for key,b in self._cart_controls.items():
            b.setEnabled(bool(self.cart) and (change if key in ('Entfernen','Leeren') else ready))
        for i in range(self.grid.count()):
            w=self.grid.itemAt(i).widget()
            if isinstance(w,QPushButton):w.setEnabled(ready)
        for b in self._unsupported_buttons:b.setEnabled(False)
        from services.server_cash_lifecycle_rehearsal import allowed as rehearsal_allowed
        rehearsal=bool(change and self._rehearsal_scope and rehearsal_allowed(self.app.client,self.app.session))
        self.b_kassenoptionen.setEnabled(rehearsal)
        if rehearsal:self.b_kassenoptionen.setToolTip('TESTKASSE - KEINE BUCHUNG: ausschließlich synthetische Probe.')
        else:self.b_kassenoptionen.setToolTip('Operative Funktion im zentralen Vorbereitungsmodus nicht freigegeben.')

        for button,_,label in self._preview_buttons:
            button.setText(label+"\nVORSCHAU" if self._tender_service else label)
            button.setEnabled(self._can_preview_tender())
            button.setToolTip("Nur unverbindliche zentrale Berechnung – keine Zahlung, kein Bon." if self._tender_service else "Operative Funktion im zentralen Vorbereitungsmodus nicht freigegeben.")
        if self._draft:
            enabled=self._context() and not self._busy and not self.app._busy and not self.app._modal_depth and self._discount_dialog is None
            self.b_gload.setEnabled(enabled and self._draft_pending is None)
            self.b_belege.setEnabled(enabled and (self._draft_pending is not None or (self._can_edit() and self._draft_raw!=self._draft_base)))
            self.b_belege.setText('Speicherung erneut prüfen' if self._draft_pending else 'Entwurf speichern')
            if self._draft_pending:self.lbl_gruppe.setText('Speicherstatus unklar - identischen Vorgang erneut prüfen')
            elif self._draft_revision is None:self.lbl_gruppe.setText('Privater Entwurf - bitte laden')
            else:self.lbl_gruppe.setText(('Ungespeicherte Änderungen' if self._draft_raw!=self._draft_base else 'Privater Entwurf')+f' (Revision {self._draft_revision}) - ungebucht')
        self.e_search.setEnabled(self._loaded and self._context())

    def _clear_grid(self):
        while self.grid.count():
            item=self.grid.takeAt(0);w=item.widget()
            if w is not None:
                w.hide()
                if isinstance(w,(QPushButton,QLabel)):w.setText('')
                w.deleteLater()

    def clear_scope(self):
        self._rehearsal_scope=False
        if self._rehearsal_dialog is not None:self._rehearsal_dialog.clear_scope()
        self._server_shortcut_dispatch.clear()
        self._tender_service=None
        if self._tender_dialog is not None:self._tender_dialog.clear_scope()
        self.lbl_kasse.setToolTip('Kassenvorbereitung - keine Buchung')
        self._serial+=1;self._cards_epoch+=1;self.registry=None;self._busy=False;self._loaded=False;self._stale=False
        self._ratio=None;self._catalog={};self._excluded=0;self._tile_key=None;self.cart.clear()
        self._draft=None;self._draft_revision=None;self._draft_raw=None;self._draft_base=None;self._draft_pending=None;self._draft_stale_ids=set()
        self.lbl_gruppe.setText('Ungebuchter Warenkorb - nur Vorbereitung')
        self.lbl_gruppe.setToolTip('Der Warenkorb ist nur in dieser Sitzung vorhanden. Kein Bestand, keine Kassenöffnung, Zahlung, Rechnung oder Quittung.')
        self.b_gload.setText('Gruppe laden...');self.b_belege.setText('Belege...')
        self.b_gload.setToolTip('Operative Funktion im zentralen Vorbereitungsmodus nicht freigegeben.');self.b_belege.setToolTip('Operative Funktion im zentralen Vorbereitungsmodus nicht freigegeben.')
        if self._discount_dialog is not None:
            d=self._discount_dialog
            for widget in d.findChildren(QLabel)+d.findChildren(QLineEdit):
                with QSignalBlocker(widget):widget.clear()
            d.reject()
        self._clear_grid()
        with QSignalBlocker(self.e_search):self.e_search.clear()
        self._cat_tabs=None;self._categories();self._render();self.setEnabled(False)

    def bind(self,client,session):
        self.clear_scope()
        if self.app._shared_write_preview and allowed(client,session):self.registry=CashCartCatalog(client,session);self.setEnabled(True)
        if self.registry and draft_allowed(client,session,write=True):
            self._draft=CashCartDraft(client,session)
            self.b_gload.setText('Entwurf laden');self.b_gload.setToolTip('Privaten zentralen, ungebuchten Warenkorb dieser Firma explizit laden')
            self.b_belege.setToolTip('Nur privaten ungebuchten Entwurf speichern - keine Buchung')
            self.lbl_gruppe.setToolTip('Keine automatische Speicherung. Leeren ändert nur den aktuellen Warenkorb, danach explizit speichern.')
        from services.server_cash_tender_preview import CashTenderPreview,allowed as tender_allowed
        if self._draft and tender_allowed(client,session):self._tender_service=CashTenderPreview(client,session)
        self._server_shortcut_dispatch.bind(client,session)
        from services.server_cash_lifecycle_rehearsal import allowed as rehearsal_allowed,eligibility
        if self.registry and rehearsal_allowed(client,session):
            r=self.registry;serial=self._serial
            def ready(result):
                if self._matches(r,serial):
                    self._rehearsal_scope=result is True;self._update_controls()
            self.app._submit(lambda:eligibility(client,session),ready,on_error=lambda _error:ready(False),foreground=False)
        self._update_controls()

    def _open_cash_rehearsal(self):
        from pos.server_cash_lifecycle_rehearsal import open_dialog
        open_dialog(self)

    def _can_preview_tender(self):
        from services.server_cash_tender_preview import allowed as tender_allowed
        service=self._tender_service
        return bool(service and self._can_edit() and tender_allowed(service.client,service.session)
                    and self._draft_revision and self._draft_raw==self._draft_base
                    and self._draft_raw["lines"] and self._tender_dialog is None)

    def _open_tender_preview(self,mode):
        if not self._can_preview_tender():return
        from pos.server_tender_preview_dialog import TenderPreviewDialog
        service=self._tender_service;r=self.registry;serial=self._serial;revision=self._draft_revision
        try:data=snapshot(self._draft_raw,self._catalog)
        except (ValueError,TypeError,KeyError):return
        self._busy=True;self._update_controls()
        def current():
            return (self._matches(r,serial) and self._context() and self._tender_service is service
                    and self._draft_revision==revision and self._draft_raw==self._draft_base
                    and self._draft_raw==command_from_snapshot(data))
        def ready(initial):
            if not current():
                if self._matches(r,serial):self._busy=False;self._update_controls()
                return
            self._busy=False;holder=[None]
            def valid():return self._tender_dialog is holder[0] and current()
            def submit(rows,done,failed):
                def checked_failure(error):
                    if valid():
                        if getattr(error,"status",None) in (409,412):self._stale=True
                        failed(error)
                if valid():self.app._submit(lambda:service.calculate(revision,data,mode,rows),done,on_error=checked_failure,foreground=False)
            dialog=TenderPreviewDialog(self,mode,data,initial,submit,valid)
            holder[0]=dialog;self._tender_dialog=dialog;dialog._controls();self.app._modal_depth+=1;self._update_controls()
            try:dialog.exec()
            finally:
                dialog._closed=True;self._tender_dialog=None;self.app._modal_depth-=1;dialog.deleteLater();self._update_controls()
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False
            if getattr(error,"status",None) in (409,412):self._stale=True
            self.app.status.setText("Zahlvorschau nicht bestätigt: "+str(error));self._update_controls()
        self.app._submit(lambda:service.calculate(revision,data,mode,[]),ready,on_error=failed,foreground=True)

    def activate(self):
        if self._context():self.revalidate()

    def _matches(self,r,serial):return self.registry is r and self._serial==serial and self._active()

    def _cart_matches(self):
        return all(self._catalog.get(it.get('artikel_id'))==it.get('_server_product') for it in self.cart if not it.get('pos_rabatt_id'))

    def revalidate(self):
        if not self._can_change():return
        self._server_shortcut_dispatch.reload()
        r=self.registry;serial=self._serial;self._busy=True;self._update_controls()
        self.app.status.setText('Zentraler Artikelstand wird geprüft …')
        def done(result):
            if not self._matches(r,serial):return
            cards,excluded=result;self._catalog={p['id']:p for p in cards};self._excluded=excluded
            self._cards_epoch+=1;self._loaded=True;self._busy=False;self._draft_stale_ids.clear();self._stale=not self._cart_matches();self._tile_key=None
            self.refresh_produkte()
            if self._stale:self.app.status.setText('Artikelstand geändert. Warenkorb enthält alte Preise; betroffene Positionen entfernen oder leeren und neu wählen.')
            else:self.app.status.setText(f'{len(cards)} zentrale Kassenartikel geprüft, {excluded} nicht unterstützt. Kein Bestand oder Zahlung bestätigt.')
        def failed(error):
            if not self._matches(r,serial):return
            self._loaded=False;self._busy=False;self._stale=True;self._catalog={};self._cards_epoch+=1;self._tile_key=None
            self.refresh_produkte();self.app.status.setText('Artikelstand nicht bestätigt: '+str(error))
        self.app._submit(r.read,done,on_error=failed,foreground=False)

    def _draft_apply(self,data):
        """Project validated exact central snapshot to original native cart rows."""
        raw=command_from_snapshot(data);items=[]
        for row in data['lines']:
            card=row['product'];items.append({'artikel_id':card['id'],'name':card['name'],'beschreibung':card['description'],'menge':row['quantity'],'preis':float(card['price']),'mwst':float(card['tax']),'steuer_umschaltbar':False,'_server_product':deepcopy(card),'pos_position_id':row['id']})
        for row,item in zip(data['lines'],list(items)):
            if row['effective_discount_cents']:
                items.extend(nachlass_positionen([item],row['effective_discount_cents']/100,'Rabatt '+item['name'],pos_rabatt_id=row['id'],pos_rabatt_ziel=row['id'],pos_rabatt_betrag=row['discount_cents']/100))
        for discount in data['receipt_discounts']:
            if discount['effective_cents']:
                items.extend(nachlass_positionen(items,discount['effective_cents']/100,'Rabatt',pos_rabatt_id=discount['id'],pos_rabatt_betrag=discount['amount_cents']/100))
        self._draft_raw=raw;self.cart[:]=items;self._stale=not self._loaded or not self._cart_matches() or bool(self._draft_stale_ids.intersection(row['product_id'] for row in raw['lines']));self._render()

    def _draft_update(self,raw,card=None,keep=None):
        cards={it['artikel_id']:it['_server_product'] for it in self.cart if not it.get('pos_rabatt_id')}
        if card is not None:cards[card['id']]=card
        try:data=snapshot(raw,cards)
        except (ValueError,TypeError,KeyError):self.app.status.setText('Begrenzung des ungebuchten Warenkorbs oder ungültiger Rabatt.');return
        self._keep_row_next=keep;self._draft_apply(data)

    def load_draft(self):
        if not self._draft or not self._can_change():return
        r=self.registry;serial=self._serial;draft=self._draft
        if self._draft_raw is not None and self._draft_raw!=self._draft_base:
            self.app._modal_depth+=1
            try:confirmed=QMessageBox.question(self,'Privater Entwurf','Ungespeicherte Änderungen verwerfen und aktuellen zentralen Entwurf laden?')==QMessageBox.Yes
            finally:self.app._modal_depth-=1
            if not confirmed or not self._matches(r,serial) or not self._can_change():return
        self._busy=True;self._update_controls();self.app.status.setText('Privater zentraler Entwurf wird geladen.')
        def done(result):
            if not self._matches(r,serial):return
            self._busy=False;self._draft_revision=result['revision'];self._draft_stale_ids=set(result['stale_product_ids']);self._draft_base=command_from_snapshot(result['data']);self._draft_apply(result['data'])
            if result['stale_product_ids'] or self._stale:
                self._stale=True;self._update_controls();self.app.status.setText('Entwurf mit alten Artikelrevisionen geladen. Artikelstand prüfen; veraltete Positionen entfernen oder neu auswählen.')
            else:self.app.status.setText('Privater ungebuchter Entwurf geladen.')
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False;self._update_controls();self.app.status.setText('Entwurf nicht bestaetigt: '+str(error))
        self.app._submit(draft.read,done,on_error=failed,foreground=False)

    def save_draft(self):
        if not self._draft or not self._context() or self._busy or self.app._busy or self.app._modal_depth or self._discount_dialog is not None:return
        if self._draft_pending is None:
            if not self._can_edit() or self._draft_raw==self._draft_base:return
            self._draft_pending=(self._draft_revision,deepcopy(self._draft_raw),str(uuid4()))
        revision,raw,operation=self._draft_pending;r=self.registry;serial=self._serial;draft=self._draft
        self._busy=True;self._update_controls();self.app.status.setText('Privater ungebuchter Entwurf wird gespeichert.')
        def done(result):
            if not self._matches(r,serial):return
            self._busy=False;self._draft_pending=None;self._draft_stale_ids.clear();self._draft_revision=result['revision'];self._draft_base=deepcopy(raw);self._draft_apply(result['data']);self.app.status.setText('Privater Entwurf gespeichert - keine Buchung.')
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False
            if not getattr(error,'uncertain',False):
                self._draft_pending=None
                if getattr(error,'status',None)==412:self._draft_revision=None
                elif getattr(error,'status',None)==409:self._stale=True;self._draft_stale_ids={row['product_id'] for row in raw['lines']}
                self._update_controls();self.app.status.setText('Entwurf nicht gespeichert: '+str(error)+' Bitte aktuellen Entwurf oder Artikelstand prüfen.')
            else:
                self._update_controls();self.app.status.setText('Speicherung nicht eindeutig bestaetigt. Identischen Vorgang erneut prüfen; keine neuen Änderungen.')
        self.app._submit(lambda:draft.save(revision,raw,operation),done,on_error=failed,foreground=False)
    def _categories(self):
        labels=[('Alle',None)]+[(s or 'Ohne Kategorie',s) for s in sorted({p['category'] for p in self._catalog.values()})]
        if len({label for label,_ in labels})!=len(labels):
            labels=[(label+' (Kategorie)' if category not in (None,'') and label in ('Alle','Ohne Kategorie') else label,category) for label,category in labels]
        if self._cat_tabs==labels:return
        previous=self.cat_bar.tabData(self.cat_bar.currentIndex())
        with QSignalBlocker(self.cat_bar):
            while self.cat_bar.count():self.cat_bar.removeTab(self.cat_bar.count()-1)
            for i,(label,category) in enumerate(labels):
                self.cat_bar.addTab(label);self.cat_bar.setTabData(i,category)
                if category==previous:self.cat_bar.setCurrentIndex(i)
            self.cat_bar.setVisible(len(labels)>1)
        self._cat_tabs=labels;self._cat_minbreite_aktualisieren()

    def _refresh_produkte_spaeter(self):
        if self._refresh_produkte_geplant:return
        self._refresh_produkte_geplant=True;QTimer.singleShot(0,self,self.refresh_produkte)

    def refresh_produkte(self,*_):
        self._refresh_produkte_geplant=False
        if not self._active():return
        self._categories();query=self.e_search.text().strip().casefold();category=self.cat_bar.tabData(self.cat_bar.currentIndex())
        key=(self._cards_epoch,query,category,self._loaded)
        if key!=self._tile_key:
            self._tile_key=key;self._clear_grid()
            cards=[p for p in self._catalog.values() if (category is None or category==p['category']) and (not query or query in ' '.join((p['number'],p['name'],p['description'])).casefold())]
            for row,card in enumerate(cards):
                tile=ArtikelKachel(f"{card['name']}\n{Decimal(card['price']):.2f} EUR",None)
                tile.setProperty('posTextKachel',True);tile.setMinimumHeight(110);tile.setMinimumWidth(150);tile.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
                tile.setToolTip(f"{card['number']} | Revision {card['revision']} | MwSt. {Decimal(card['tax']):g} %\nBestand nicht geprüft; nur Warenkorbvorbereitung.")
                tile.clicked.connect(lambda _=False,p=deepcopy(card),epoch=self._cards_epoch:self._add(p,epoch))
                self.grid.addWidget(tile,row//3,row%3)
            if not cards:
                lbl=QLabel('Keine geeigneten zentralen Kassenartikel' if self._loaded else 'Artikelstand nicht bestätigt. Bitte prüfen.')
                lbl.setAlignment(Qt.AlignCenter);lbl.setWordWrap(True);self.grid.addWidget(lbl,0,0,1,3)
        self._render();self._cat_minbreite_aktualisieren()

    def _items_view(self):return self.cart,None
    def _get_active_group(self):return None
    def _aktueller_verkaufsort(self):return None
    def _splitter_speichern(self):
        sizes=self.splitter.sizes()
        if self._active() and sum(sizes)>0:self._ratio=sizes[0]/sum(sizes)
    def _splitter_nutzerstand(self):return self._ratio
    def _splitter_wiederherstellen(self):return False
    def _splitter_anwenden(self,versuch=0):
        if self.splitter.width()<=0:
            if self._active() and versuch<10:QTimer.singleShot(0 if versuch<2 else 40,self,lambda:self._splitter_anwenden(versuch+1))
            return
        super()._splitter_anwenden(versuch)
    def _kassenoptionen_bauen(self):pass
    def _update_status(self):self.lbl_kasse.setText('Kassenvorbereitung – keine Buchung')

    def _gross_valid(self,items):
        ordinary=[it for it in items if not it.get('pos_rabatt_id')]
        return len(ordinary)<=MAX_LINES and all(type(it.get('menge')) is int and 1<=it['menge']<=MAX_COUNT for it in ordinary) and sum(Decimal(it['_server_product']['price'])*it['menge'] for it in ordinary)<=MAX_GROSS

    def _add(self,art,epoch=None):
        if not self._can_edit() or epoch is not None and epoch!=self._cards_epoch or type(art) is not dict or self._catalog.get(art.get('id'))!=art:return
        if self._draft:
            raw=deepcopy(self._draft_raw);existing=next((it for it in raw['lines'] if it['product_id']==art['id']),None)
            if existing:existing['quantity']+=1
            else:raw['lines'].append(dict(id=str(uuid4()),product_id=art['id'],product_revision=art['revision'],quantity=1,discount_cents=0))
            self._draft_update(raw,art);return
        items=deepcopy(self.cart)
        existing=next((it for it in items if it.get('_server_product')==art),None)
        if existing:existing['menge']+=1
        else:items.append({'artikel_id':art['id'],'name':art['name'],'beschreibung':art['description'],'menge':1,'preis':float(art['price']),'mwst':float(art['tax']),'steuer_umschaltbar':False,'_server_product':deepcopy(art)})
        if not self._gross_valid(items):self.app.status.setText('Begrenzung des ungebuchten Warenkorbs erreicht.');return
        self.cart[:]=items;self._render()

    def _change_qty(self,delta):
        if not self._can_edit() or delta not in (-1,1):return
        row=self._sel_row();items=deepcopy(self.cart)
        if row is None or row>=len(items) or not self._auswahl_aktuell(items,None):return
        it=items[row]
        if self._draft:
            if it.get('pos_rabatt_id'):
                if delta<0:self._remove()
                return
            raw=deepcopy(self._draft_raw);line=next(x for x in raw['lines'] if x['id']==it['pos_position_id']);line['quantity']+=delta
            if not line['quantity']:raw['lines'].remove(line)
            if not raw['lines']:raw['receipt_discounts']=[]
            self._draft_update(raw,keep=row);return
        if it.get('pos_rabatt_id'):
            if delta<0:self._remove()
            return
        it['menge']+=delta
        if not it['menge']:del items[row]
        if not self._gross_valid(items):self.app.status.setText('Begrenzung des ungebuchten Warenkorbs erreicht.');return
        self.cart[:]=items;self._keep_row_next=min(row,len(items)-1) if items else None;self._render()

    def _remove(self):
        if not self._can_change():return
        row=self._sel_row()
        if row is None or row>=len(self.cart) or not self._auswahl_aktuell(self.cart,None):return
        if self._draft and self._draft_raw is not None:
            raw=deepcopy(self._draft_raw);item=self.cart[row]
            if item.get('pos_rabatt_id'):raw['receipt_discounts']=[x for x in raw['receipt_discounts'] if x['id']!=item['pos_rabatt_id']]
            else:raw['lines']=[x for x in raw['lines'] if x['id']!=item['pos_position_id']]
            if not raw['lines']:raw['receipt_discounts']=[]
            self._draft_update(raw,keep=row);return
        it=self.cart.pop(row)
        if it.get('pos_rabatt_id'):self.cart[:]=[e for e in self.cart if e.get('pos_rabatt_id')!=it['pos_rabatt_id']]
        self._keep_row_next=min(row,len(self.cart)-1) if self.cart else None
        old_stale=self._stale;self._stale=not self._cart_matches();self._render()
        if old_stale and self._loaded and not self._stale:self.app.status.setText('Veraltete Position entfernt. Verbleibender Artikelstand geprüft; kein Bestand reserviert.')

    def _clear(self):
        if not self._can_change():return
        if self._draft and self._draft_raw is not None:self._draft_update({'lines':[],'receipt_discounts':[]})
        else:self.cart.clear();self._stale=not self._loaded;self._render()
        self.app.status.setText('Ungebuchter Warenkorb geleert.' if self._loaded else 'Warenkorb geleert. Bitte Artikelstand prüfen.')

    def _rabattzelle_oeffnen(self,row,column):
        if self._can_edit():super()._rabattzelle_oeffnen(row,column)

    def _rabatt(self):
        if not self._can_edit() or not self.cart:return
        snapshot=deepcopy(self.cart);r=self._sel_row();pos=None;value=None
        if r is not None and r<len(snapshot) and rabattfaehig(snapshot[r]):
            if not self._auswahl_aktuell(snapshot,None):return
            pos=(snapshot[r]['name'],brutto_summe([snapshot[r]]));value=-brutto_summe(positionsnachlaesse(snapshot,snapshot[r]))
        registry=self.registry;serial=self._serial
        dialog=RabattDialog(brutto_summe(snapshot),self,position=pos,positionswert=value)
        self._discount_dialog=dialog;self.app._modal_depth+=1;self._update_controls()
        try:result=dialog.rabatt if dialog.exec()==QDialog.Accepted else None;position=dialog.positionsrabatt
        finally:self._discount_dialog=None;self.app._modal_depth-=1;dialog.deleteLater();self._update_controls()
        if result is None or not self._matches(registry,serial) or not self._can_edit() or snapshot!=self.cart:return
        amount,unit=result;items=deepcopy(snapshot)
        if self._draft:
            raw=deepcopy(self._draft_raw)
            try:
                if position:
                    line=next(x for x in raw['lines'] if x['id']==items[r]['pos_position_id'])
                    line['discount_cents']=int(Decimal(str(rabatt_betrag(brutto_summe([items[r]]),amount,unit)))*100) if amount else 0
                else:
                    discount=int(Decimal(str(rabatt_betrag(brutto_summe(items),amount,unit)))*100)
                    if len(raw['receipt_discounts'])>=MAX_RECEIPT_DISCOUNTS:raise ValueError
                    if discount:raw['receipt_discounts'].append(dict(id=str(uuid4()),amount_cents=discount))
            except (ValueError,TypeError,KeyError):self.app.status.setText('Rabatt nicht gültig.');return
            self._draft_update(raw,keep=r);return
        try:
            if position:positionsrabatt_setzen(items,r,amount,unit)
            else:
                discount=rabatt_betrag(brutto_summe(items),amount,unit)
                items.extend(nachlass_positionen(items,discount,f'Rabatt ({amount:g}%)' if unit=='%' else 'Rabatt',pos_rabatt_id=uuid4().hex,pos_rabatt_betrag=discount))
            neu_verteilen(items)
        except (ValueError,TypeError):self.app.status.setText('Rabatt nicht gültig.');return
        self.cart[:]=items;self._keep_row_next=r;self._render()

    def _render(self):
        super()._render()
        if not self._active():self.lbl_netto.clear();self.lbl_total.clear()
        self._update_controls()

    def _unsupported(self,*_,**__):return False
    # Explicitly fence every operational action even if an old shortcut or
    # direct callback is invoked. No local Kasse methods may cross this port.
    _gutschein_verkaufen=_gutschein_einloesen=_belege_oeffnen=_terminal_waehlen=_oeffnungs_terminal=_verbundene_terminals=_unsupported
    _kassenoptionen_oeffnen=_optionen_verwaltung=_belegmail_aus_kassenoptionen=_belegmail_oeffnen=_belegmail_nach_verkauf=_unsupported
    _belegmail_modus=_belegmail_kontext=_letzter_mailbeleg_aktuell=_darf_belegmail=_unsupported
    _kasse_toggle=_kasse_oeffnen=_gruppe_laden=_gruppe_schliessen=_gruppe_aus_warenkorb_erweitern=_gruppen_aenderung=_save_group_items=_gruppen_reservierungsort=_unsupported
    _verzehrmodus_setzen=_stock_ok=_current_terminal=_bar_verbuchen=_trinkgeld_verbuchen=_offene_buchungen_speichern=_frage_trinkgeld=_unsupported
    _kassieren=_kassieren_rechnung=gruppe_abrechnen=_kartenzahlung_registrieren=_finalisieren=_unsupported
