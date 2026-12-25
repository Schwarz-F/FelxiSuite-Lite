"""Standard-Mailentwurf aus gespeicherten Stammdaten, ohne Versand."""
from PySide6.QtWidgets import QMessageBox
from services import aerion_mail as mail
from core.mailer import open_outlook_mail

def kontakt_scope(app, record, bereich):
    s=mail.scope(app)
    if not s or not mail.darf(app,"akt_mail_senden"):
        return None
    if bereich=="kunden":
        if not mail.darf(app,"tab_kunden"):return None
        owner=str(record.get("unternehmen_profil") or "").strip()
        if owner!=s.firma and not record.get("unternehmensuebergreifend"):return None
    elif bereich=="lieferanten":
        if not mail.darf(app,"tab_warenwirtschaft") or not mail.darf(app,"akt_wws_lieferanten"):return None
        owner=str(record.get("unternehmen_profil") or "").strip()
        if owner and owner!=s.firma and not record.get("unternehmensuebergreifend"):return None
    else:return None
    return s

def kontaktieren(parent,app,record,bereich):
    if not record:
        QMessageBox.information(parent,"Kontaktieren","Bitte genau einen gespeicherten Datensatz auswählen.")
        return False
    s=kontakt_scope(app,record,bereich)
    if not s:
        QMessageBox.warning(parent,"Kontaktieren","Dieser Kontakt ist im aktuellen Unternehmen nicht zur Mailverwendung freigegeben.")
        return False
    adresse=str(record.get("email") or "").strip()
    if not mail.valid_address(adresse):
        QMessageBox.warning(parent,"Kontaktieren","Für diesen Kontakt ist keine gültige E-Mail-Adresse gespeichert.")
        return False
    # Den konfigurierten Entwurfsweg verwenden (Aerion/Outlook). Der Nutzer
    # bestimmt Betreff und Inhalt selbst und löst den Versand ausdrücklich aus.
    ok,hinweis=mail.route_draft(app,open_outlook_mail,adresse,"","",scope_firma=s.firma)
    if not ok:
        QMessageBox.warning(parent,"Kontaktieren",hinweis or "Der Mailentwurf konnte nicht geöffnet werden.")
    return bool(ok)
