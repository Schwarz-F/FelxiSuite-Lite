"""Authorized native document field catalogue and typed host routing."""
from __future__ import annotations
import re
from PySide6.QtWidgets import QLineEdit, QComboBox, QCheckBox, QMessageBox, QInputDialog
from PySide6.QtCore import QTimer

_FIXED = {
    "beleg.nummer": ("Nummer","e_nummer"),
    "beleg.betreff": ("Betreff","e_betreff"),
    "beleg.bemerkung": ("Bemerkung","t_bemerkung"),
    "beleg.footer_notes": ("Fußnotizen","t_bemerkung"),
    "beleg.titel": ("Dokumenttitel","e_betreff"),
    "beleg.faellig": ("Fälligkeit","e_zahlungsziel"),
    "kunde.name": ("Empfänger","name_combo"),
    "kunde.kundennr": ("Kundennummer","e_kundennr"),
    "kunde.lieferantennr": ("Lieferantennummer","e_kundennr"),
    "kunde.adresse": ("Empfängeranschrift","t_adresse"),
    "kunde.email": ("E-Mail","e_email"),
    "kunde.telefon": ("Telefon","e_telefon"),
    "rabatt.wert": ("Rabattwert","e_rabatt_wert"),
    "rabatt.einheit": ("Rabatteinheit","rabatt_einheit"),
    "abo.intervall": ("Abonnement-Intervall","abo_intervall"),
    "gutschein.wert": ("Gutscheinwert","e_summe"),
    "beleg.originalbelegnummer":("Original-Rechnungsnummer","rechnung_originalnr"),
    "beleg.originalbelegdatum":("Original-Rechnungsdatum","rechnung_originaldatum"),
    "beleg.eingangsdatum":("Eingangsdatum","rechnung_eingangsdatum"),
    "beleg.kostenkategorie":("Kostenkategorie","rechnung_kostenkategorie"),
    "beleg.zahlungsreferenz":("Zahlungsreferenz","rechnung_zahlungsreferenz"),
}
_CALC = {
    "beleg.gesamt":"Gesamtsumme", "summe_brutto":"Bruttosumme",
    "summe_netto":"Nettosumme", "mwst_summe":"Umsatzsteuer",
    "summe_bezahlt":"Bereits bezahlt", "saldo":"Offener Betrag",
    "mwst_zeilen":"Steueraufschlüsselung", "reise.gesamtpreis":"Reisegesamtpreis",
    "beleg.faellig":"Fälligkeit",
    "beleg.eingang_gesamt":"Kreditoren-Brutto", "beleg.eingang_netto":"Kreditoren-Netto",
    "beleg.eingang_mwst":"Kreditoren-MwSt.", "beleg.eingang_offen":"Offene Verbindlichkeit",
}
_COLUMNS={"name":0,"beschreibung":1,"menge":2,"preis":3,"mwst":4,"leistungsdatum":6,"rabatt":7}
_POSITION_LABEL={"name":"Bezeichnung","beschreibung":"Beschreibung","menge":"Menge",
                 "preis":"Einzelpreis","mwst":"MwSt.","leistungsdatum":"Leistungsdatum",
                 "gesamt":"Positionssumme","nr":"Positionsnummer","pos":"Positionsnummer",
                 "artikelnr":"Artikelnummer","einheit":"Einheit","rabatt":"Positionsrabatt"}

def _canonical(key):
    if key.startswith("empfaenger."):
        key="kunde."+key.partition(".")[2]
    if key in {"nummer","betreff","bemerkung","titel","faellig","datum","bearbeiter","typ",
               "bestellnr","footer_notes","intro_text","referenz","nummer_label"}:
        key="beleg."+key
    if key.startswith("custom."):
        key=key[len("custom."):]
    if key.startswith("formular."):
        key=key[len("formular."):]
    if key.startswith("position."):
        key="item."+key[len("position."):]
    if key in ("kunde.strasse","kunde.plz","kunde.ort","kunde.land"):
        key="kunde.adresse"
    return key


def _tab_for(editor, widget, fallback="Allgemein"):
    if widget is not None:
        for i in range(editor.form_tabs.count()):
            page=editor.form_tabs.widget(i)
            if page is widget or page.isAncestorOf(widget):
                return editor.form_tabs.tabText(i)
    return fallback


def _editable(widget):
    if widget is None or not widget.isEnabled() or widget.isHidden():
        return False
    return not (hasattr(widget,"isReadOnly") and widget.isReadOnly())


def _context_value(key, ctx, record):
    canonical=_canonical(key)
    word=ctx.get("word_values") or {}
    if key in word and not key.startswith(("item.","position.")):
        value=word[key]
    elif canonical in record.get("formular_werte",{}):
        value=record["formular_werte"][canonical]
    elif canonical.startswith(("kunde.","beleg.","firma.")):
        group,_,name=canonical.partition(".")
        value=(ctx.get(group) or {}).get(name,"")
    elif canonical in word:
        value=word[canonical]
    else:
        value=""
    if isinstance(value,(list,dict,bytes)) or str(value).startswith("data:"):
        return ""
    return str(value if value is not None else "")[:350]


def _position_source(editor,key,record):
    match=re.fullmatch(r"item\.([A-Za-z_]+):(\d+)",key)
    if not match:
        return None
    col,row=match[1],int(match[2])
    if col.endswith("_fmt"):
        col=col[:-4]
    items=record.get("items") or []
    live=getattr(editor,"items",[])
    from core.dokument_rabatt import rabattgruppen
    hidden={i for rows in rabattgruppen(items).values() for i in rows}
    visible=[i for i in range(len(items)) if i not in hidden]
    if row >= len(visible):return None
    row=visible[row]
    # Binding rows can include computed/filtered lines; edit a specific
    # row only if current draft and rendered row actually correspond.
    same=False
    if row < len(live):
        a,b=live[row],items[row]
        stable=a.get("id") or a.get("position_id")
        if stable and stable == (b.get("id") or b.get("position_id")):
            same=True
        else:
            def fingerprint(item):
                def numeric(value):
                    try: return float(value or 0)
                    except (TypeError, ValueError): return None
                return (str(item.get("name") or ""),str(item.get("beschreibung") or ""),
                        numeric(item.get("menge")),numeric(item.get("preis")),numeric(item.get("mwst")),
                        str(item.get("leistungsdatum") or ""))
            # If any prior rendered row shifts, or rows have differing count,
            # refuse exact index mapping. Offer only the standard positions form.
            same=(len(live)==len(items) and all(fingerprint(x)==fingerprint(y)
                    for x,y in zip(live,items)))
    return (col,row,same,items[row])


def _route(editor,key,ctx,record):
    canonical=_canonical(key)
    widgets=getattr(editor,"_formular_widgets",{})
    definitions={f.get("key"):f for f in getattr(editor,"_formular_felder",[])}
    value=_context_value(key,ctx,record)
    source=_position_source(editor,canonical,record)
    if source:
        col,row,same,item=source
        display_row=int(canonical.rsplit(":",1)[1])
        label=f"Position {display_row+1}: "+_POSITION_LABEL.get(col,col)
        calc=col in ("gesamt","nr","pos")
        rows = ctx.get("word_rows") or []
        displayed = rows[display_row].get("item."+col, value) if display_row<len(rows) else value
        return {"key":key,"label":label,"value":str(item.get(col,displayed))[:350],
                "section":"Positionen","editable":col in _COLUMNS,"type":"position",
                "calculated":calc,"kind":"position","row":row,"column":_COLUMNS.get(col, 3 if col=="gesamt" else None),
                "source":same,"widget":getattr(editor,"table",None)}
    if canonical == "reise.gesamtpreis" and getattr(editor,"typ","") != "Reiseplanung":
        return None
    if canonical in _CALC and canonical=="beleg.gesamt" and getattr(editor,"typ","")=="Gutschein":
        widget=getattr(editor,"e_summe",None)
        return {"key":key,"label":"Gutscheinwert","value":value,"editable":_editable(widget),
                "calculated":False,"type":"money","section":_tab_for(editor,widget),
                "kind":"widget","widget":widget}
    if canonical=="beleg.faellig" and getattr(editor,"_rechnung_ist_eingang",lambda:False)():
        widget=getattr(editor,"rechnung_faelligdatum",None)
        return {"key":key,"label":"Fällig am (Original)","value":value,"editable":_editable(widget),"calculated":False,"type":"Datum","section":_tab_for(editor,widget),"kind":"widget","widget":widget}
    if canonical in _CALC:
        widget=getattr(editor,"e_zahlungsziel",None) if canonical=="beleg.faellig" else getattr(editor,"table",None)
        if canonical=="reise.gesamtpreis":
            widget=getattr(editor,"_hotel_panel",None) or getattr(editor,"_leistung_panel",None)
            try:
                from core.reisegesamtpreis import gesamtkalkulation
                value=gesamtkalkulation(record.get("formular_werte") or {})["gesamtpreis"]
            except (TypeError,KeyError,ValueError):
                pass
        return {"key":key,"label":_CALC[canonical],"value":value,"editable":False,
                "calculated":True,"type":"money","section":_tab_for(editor,widget),
                "kind":"calculated","widget":widget}
    hotel=re.fullmatch(r"(hotel\d+)\.(preis_pro_nacht|gesamtpreis|naechte)",canonical)
    if hotel:
        prefix,which=hotel[1]+".",hotel[2]
        price=widgets.get(prefix+"preis_wert")
        basis=widgets.get(prefix+"preis_typ")
        if which in ("preis_pro_nacht","gesamtpreis") and _editable(price) and basis is not None:
            wanted="Preis pro Nacht" if which=="preis_pro_nacht" else "Gesamtpreis"
            calculated=basis.currentText()!=wanted
            if calculated:
                try:
                    from core.reisevergleich import hotelangebote
                    from core.reisegesamtpreis import hotelgesamtpreis,hotelnachtpreis_anzeige
                    offers=hotelangebote(record.get("formular_werte") or {})
                    h=next(h for h in offers if "hotel"+str(h["id"])+"."==prefix)
                    value=(hotelnachtpreis_anzeige(record["formular_werte"],h) if which=="preis_pro_nacht"
                           else hotelgesamtpreis(record["formular_werte"],h)["anzeige"])
                except (StopIteration,KeyError,TypeError,ValueError):
                    pass
            return {"key":key,"label":hotel[1]+" "+wanted,"value":value,
                    "section":_tab_for(editor,price),"editable":True,"calculated":calculated,
                    "type":"money","kind":"hotel-price","widget":price,"basis":basis,
                    "wanted":wanted}
        if which=="naechte":
            from core.reiseoptionen import hotel_preisansicht
            dates,number,_=hotel_preisansicht(record.get("formular_werte") or {},int(hotel[1][5:]))
            if dates:
                widget=widgets.get(prefix+"anreise")
                return {"key":key,"label":hotel[1]+" Nächte","value":str(number),
                        "section":_tab_for(editor,widget),"editable":False,"calculated":True,
                        "type":"number","kind":"calculated","widget":widget}
    if canonical in definitions and canonical in widgets:
        definition=definitions[canonical]
        widget=widgets[canonical]
        typ=definition.get("typ","Text")
        calculated=typ=="Summe"
        return {"key":key,"label":definition.get("label") or canonical,"value":value,
                "editable":not calculated and _editable(widget),"calculated":calculated,
                "type":typ,"section":_tab_for(editor,widget,definition.get("tab","Allgemein")),
                "kind":"calculated" if calculated else "widget","widget":widget}
    if canonical in _FIXED:
        label,attr=_FIXED[canonical]
        widget=getattr(editor,attr,None)
        if canonical=="kunde.lieferantennr" and not getattr(editor,"_rechnung_ist_eingang",lambda:False)():return None
        return {"key":key,"label":label,"value":value,"editable":_editable(widget),
                "calculated":False,"type":"Datum" if canonical in ("beleg.originalbelegdatum","beleg.eingangsdatum") else "Text","section":_tab_for(editor,widget),
                "kind":"widget","widget":widget}
    # Read-only metadata only for known document-context tokens; avoid arbitrary paths.
    if canonical.startswith(("firma.","beleg.","kunde.")) or key in (ctx.get("word_values") or {}):
        if "logo" in canonical or "bilder" in canonical or key=="zahlung.qr":
            return None
        return {"key":key,"label":"Issuer" if canonical == "beleg.bearbeiter" else canonical,"value":value,"editable":False,
                "calculated":False,"type":"readonly","section":"Dokumentdaten","kind":"readonly"}
    return None


def route_catalog(editor,spec):
    from integrations.reportlab_designer.beleg_context import context_fuer_beleg
    record=editor._pseudo_record()
    ctx=context_fuer_beleg(editor.app,record)
    bindings=spec.get("_sortwareDocumentBindings") or {}
    keys={str(k) for slots in bindings.values() if isinstance(slots,dict)
                 for vals in slots.values() if isinstance(vals,list) for k in vals}
    keys.update(_FIXED)
    keys.update(_CALC)
    keys.update(getattr(editor,"_formular_widgets",{}))
    # Header data supplied automatically by managed letterhead has actual
    # recipient/company fields despite no literal placeholder in the spec.
    keys.update(("firma.name","firma.adresse","beleg.datum","beleg.bearbeiter"))
    fields={}
    for key in sorted(keys):
        if len(key)>128:
            continue
        route=_route(editor,key,ctx,record)
        if route:
            fields[key]=route
    valid_bindings={}
    for ident,slots in bindings.items():
        if isinstance(slots,dict):
            hit={slot:[key for key in keys if key in fields] for slot,keys in slots.items() if isinstance(keys,list)}
            hit={slot:keys for slot,keys in hit.items() if keys}
            if hit: valid_bindings[ident]=hit
    for nodes in (spec.get("decorations") or {}).values():
        for node in nodes:
            if node.get("type") == "document_header":
                valid_bindings.setdefault(node["id"],{}).update({
                    "recipient_text":["kunde.name","kunde.adresse","kunde.kundennr"],
                    "company_text":["firma.name","firma.adresse"],
                    "sender_text":["firma.name","firma.adresse"],
                    "details_text":["beleg.nummer","beleg.datum"]})
    return fields,valid_bindings


def configure_document_host(editor,path,spec=None):
    from integrations.reportlab_designer.vendor.document_session import host_configure,laden
    spec=spec if spec is not None else laden(path)["spec"]
    fields,bindings=route_catalog(editor,spec)
    private={"widget","basis","kind","wanted","source","row","column"}
    exported=[{k:v for k,v in entry.items() if k not in private} for entry in fields.values()]
    host_configure(path,editor.e_nummer.text(),
        [editor.form_tabs.tabText(i) for i in range(editor.form_tabs.count()) if editor.form_tabs.isTabVisible(i)],
        embedded=True,document_fields=exported,document_bindings=bindings)


def open_document_field(editor,key):
    from ui.embedded_designer import open_data_dialog,sync_designer,refresh_designer
    from integrations.reportlab_designer.vendor.document_session import laden,host_info
    path=editor._reportlab_dokument_session
    host=host_info(path) or {}
    # Revalidate against authorized session AND actual current form; never
    # dispatch arbitrary attributes from a template or client-provided value.
    if not any(f.get("key")==key for f in host.get("documentFields",[])):
        return False
    fields,_=route_catalog(editor,laden(path)["spec"])
    route=fields.get(key)
    if not route:
        return False
    widget=route.get("widget")
    canonical=_canonical(key)
    match=re.match(r"(hotel|leistung)(\d+)\.",canonical)
    if match:
        panel=getattr(editor,"_hotel_panel" if match[1]=="hotel" else "_leistung_panel",None)
        if panel is not None and int(match[2]) in panel.ids:
            panel.combo.setCurrentIndex(panel.ids.index(int(match[2])))
    if route["kind"]=="hotel-price" and route["calculated"]:
        if QMessageBox.question(editor,"Berechneten Preis überschreiben",
                "Dieser Preis wird automatisch berechnet oder stammt aus einer anderen Preisart. "
                "Eine manuelle Eingabe ändert die Preisbasis der Hoteloption zu "
                +route["wanted"]+". Dadurch ändern sich auch die Reisekosten. Fortfahren?",
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return False
        amount,ok=QInputDialog.getDouble(editor,"Preisangabe",route["wanted"],0.0,0.0,1e9,2)
        if not ok:
            return False
        route["basis"].setCurrentText(route["wanted"])
        widget.setText(f"{amount:.2f}".replace(".",","))
        editor._mark_dirty()
        editor._formular_geaendert()
        sync_designer(editor)
        refresh_designer(editor)
        return True
    if route["calculated"] and not route["editable"]:
        if widget is None:
            QMessageBox.information(editor,route["label"],"Dieser Wert ist automatisch berechnet und schreibgeschützt. "
                                     "Eine manuelle Überschreibung ist für diesen Dokumenttyp nicht vorgesehen.")
            return False
        if QMessageBox.question(editor,route["label"],
                "Dieser Wert wird automatisch berechnet. Eine direkte Überschreibung ist nicht vorgesehen; "
                "die Berechnungsgrundlage kann in den Dokumentdaten bearbeitet werden. Öffnen?",
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return False
    elif not route["editable"]:
        QMessageBox.information(editor,route["label"],"Dieses Feld ist schreibgeschützt. "
                                 "Es stammt aus dem Dokumenttyp, Unternehmensprofil oder einem anderen Datensatz.")
        return False
    if route["kind"]=="position":
        dialog=open_data_dialog(editor,"Positionen",focus_widget=editor.table)
        if dialog is None:
            return False
        row,col=route["row"],route.get("column")
        if route.get("source") and col is not None and row<editor.table.rowCount() and col<editor.table.columnCount():
            editor.table.setCurrentCell(row,col)
            item=editor.table.item(row,col)
            if item is not None:
                editor.table.scrollToItem(item)
                if route["editable"]:
                    editor.table.editItem(item)
        return True
    dialog=open_data_dialog(editor,route["section"],focus_widget=widget)
    if dialog is None:
        return False
    if route["editable"] and canonical in ("kunde.name","kunde.kundennr","kunde.lieferantennr"):
        choose=getattr(editor,"_kunde_waehlen",None)
        if callable(choose):
            QTimer.singleShot(0,dialog,lambda: choose(parent=dialog))
    elif widget is not None and route["type"]=="Datum" and callable(getattr(widget,"_dialog",None)):
        QTimer.singleShot(0,dialog,widget._dialog)
    return True
