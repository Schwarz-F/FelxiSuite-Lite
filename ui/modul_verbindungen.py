"""Mandanten- und rechtegeprüfte Übergänge zwischen bestehenden Modulen."""
from services import aerion_mail as mail
from core import storage
from core.beleg_regeln import ist_finanzbeleg

def modul_sichtbar(app,titel):
    tabs=getattr(app,"tabs",None)
    if tabs is None or getattr(app,"_gesperrt",False) or getattr(app,"_logged_out",False):return False
    return any(tabs.tabText(i).replace("&&","&")==titel and
               getattr(tabs,"_pages",[{}]*tabs.count())[i].get("visible",True)
               for i in range(tabs.count()))

def zugelassener_vorgang(app, record_id, firma, *, current_only=True):
    if not firma or not record_id:return None
    scope=mail.scope(app) if current_only else mail.scope_for_company(app,firma)
    if scope is None or scope.firma!=firma or not mail.darf(app,"akt_mail_lesen"):return None
    session=getattr(app,"session",None)
    if session is not None and not session.darf("tab_uebersicht"):return None
    return next((r for r in storage.load_belege() if str(r.get("id"))==str(record_id)
                 and mail.beleg_firma(r)==firma),None)

def vorgang_oeffnen(app, record_id, firma):
    rec=zugelassener_vorgang(app,record_id,firma)
    if rec is None:return False
    tab=getattr(app,"uebersicht_tab",None)
    if tab is None:return False
    titel=app.tabs.tabText(app.tabs.indexOf(tab)).replace("&&","&")
    if tab._getrennte_ansicht() and not ist_finanzbeleg(rec):
        titel="Dokumente";tab=getattr(app,"beleg_dokumente_tab",None)
    if tab is None or not modul_sichtbar(app,titel):return False
    app._tab_aktiv_setzen(titel)
    if app.tabs.currentWidget() is not tab:return False
    tab.refresh()
    return bool(tab.neu_erstellten_beleg_auswaehlen(rec))

def korrespondenz_oeffnen(app, record):
    rec=zugelassener_vorgang(app,record.get("id"),mail.beleg_firma(record))
    if rec is None or not modul_sichtbar(app,"Kommunikation"):return False
    tab=getattr(getattr(app,"kommunikation_tab",None),"mail",None)
    if tab is None:return False
    tab.refresh()
    if not tab.vorgangspost_anzeigen(rec):return False
    app._tab_aktiv_setzen("Kommunikation")
    return True

def kunde_am_vorgang(app, record):
    """Stammdaten nur über gespeicherte eindeutige Kundennummer auflösen."""
    if not modul_sichtbar(app,"Kunden"):return None
    session=getattr(app,"session",None)
    if session is not None and not session.darf("tab_kunden"):return None
    pick=getattr(getattr(app,"tabs",None),"company_pick",None)
    firma=pick.currentText().strip() if pick else ""
    if not firma or mail.beleg_firma(record)!=firma:return None
    nr=str((record.get("empfaenger") or {}).get("kundennr") or record.get("kundennr") or "")
    if not nr:return None
    kunden=[k for k in storage.load_kunden() if str(k.get("kundennr"))==nr and
            (k.get("unternehmen_profil")==firma or k.get("unternehmensuebergreifend")) and not k.get("archiviert")]
    return kunden[0] if len(kunden)==1 else None

def kunde_oeffnen(app,record):
    kunde=kunde_am_vorgang(app,record)
    if kunde is None:return False
    tab=app.kunden_tab
    app._tab_aktiv_setzen("Kunden")
    if app.tabs.currentWidget() is not tab:return False
    nr=str(kunde["kundennr"])
    tab.refresh()
    def suche():
        for i in range(tab.tree.topLevelItemCount()):
            item=tab.tree.topLevelItem(i)
            if item.text(0)==nr:
                tab.tree.clearSelection();tab.tree.setCurrentItem(item);tab.tree.scrollToItem(item);return True
        return False
    if suche():return True
    tab.e_search.setText(nr);tab.archiv_filter.setCurrentIndex(tab.archiv_filter.findData("aktiv"))
    tab.firmen_filter.setCurrentIndex(0)
    tab.refresh()
    return suche()

def kundenpost_oeffnen(app,kunde):
    if not kunde or not modul_sichtbar(app,"Kommunikation") or not mail.darf(app,"akt_mail_lesen"):return False
    tab=getattr(getattr(app,"kommunikation_tab",None),"mail",None)
    if tab is None:return False
    tab.refresh();tab.legacy.refresh()
    if not tab._customer_address(kunde):return False
    if not tab._open_customer_messages(kunde):return False
    app._tab_aktiv_setzen("Kommunikation")
    return True
