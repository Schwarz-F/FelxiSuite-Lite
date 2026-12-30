"""Gemeinsame Ausgabe einer geprüften Reisevertrags-PDF aus gespeicherter Reiseplanung."""
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QMessageBox, QVBoxLayout


def _vorschau_bestaetigen(parent, version):
    from core import reisevertrag
    from ui.pdf_render import PdfPreviewWidget

    dialog = QDialog(parent)
    dialog.setWindowTitle("Reisevertrag aus Reiseplanung")
    dialog.resize(780, 760)
    layout = QVBoxLayout(dialog)
    hinweis = QLabel("Die Reiseplanung bleibt unverändert. Die geprüfte Fassung wird in der "
                     "Vertragsakte abgelegt. Es wird keine E-Mail gesendet und keine Annahme erfasst.")
    if version.get("pauschalreise"):
        hinweis.setText(hinweis.text() + "\nPauschalreise: Formblatt, Insolvenzschutz und die rechtzeitige "
                        "Bereitstellung der vorvertraglichen Informationen separat prüfen. "
                        "Die PDF-Vorschau bescheinigt keine rechtliche Vollständigkeit.")
    hinweis.setWordWrap(True)
    layout.addWidget(hinweis)
    ansicht = PdfPreviewWidget()
    layout.addWidget(ansicht, 1)
    ansicht.load(reisevertrag.angebot_pdf_bytes(version))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    buttons.rejected.connect(dialog.reject)
    ausgeben = buttons.addButton("Geprüfte Reisefassung ausgeben", QDialogButtonBox.ButtonRole.AcceptRole)
    ausgeben.setAutoDefault(False)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
    ausgeben.clicked.connect(dialog.accept)
    layout.addWidget(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted

def reisevertrag_aus_planung(app, record, parent):
    from sqlite3 import Error as SQLiteError
    from core import reisevertrag, storage
    from core.firmen_snapshot import beleg_profilname, firmenprofil_index
    ursprungssitzung = getattr(app, "session", None)

    def berechtigt():
        session = getattr(app, "session", None)
        return (not getattr(app, "_gesperrt", False) and
                not getattr(app, "_logged_out", False) and session is ursprungssitzung
                and (session is None or all(session.darf(recht) for recht in (
            "tab_vertraege", "akt_vertraege_ausgabe"))))
    title = "Reisevertrag aus Reiseplanung"
    if not berechtigt():
        QMessageBox.warning(parent, title, "Dir fehlt das Recht, Vertragsfassungen auszugeben.")
        return None
    if not record or record.get("typ") != "Reiseplanung" or not record.get("id"):
        QMessageBox.information(parent, title, "Bitte genau eine gespeicherte Reiseplanung auswählen.")
        return None
    ident, datenprofil = record["id"], storage.data_dir()

    def firmenstand(rec):
        profile=storage.load_profiles()
        name=beleg_profilname(rec,firmenprofil_index(profile))
        profil=next((p for p in profile if p.get("profil_name")==name),None)
        if profil is None:
            raise ValueError("Das Unternehmen der Reiseplanung ist nicht eindeutig verfügbar.")
        freigabe=getattr(app,"firmenprofile",None)
        if freigabe is not None and name not in freigabe:
            raise ValueError("Die Reiseplanung gehört zu einem nicht freigegebenen Unternehmen.")
        return reisevertrag.firmen_id(profil)

    def gespeicherte_planung():
        if storage.data_dir() != datenprofil or not berechtigt():
            raise ValueError("Datenprofil oder Berechtigung haben sich geändert.")
        record = next((r for r in storage.load_belege(firmenmigration=False)
                       if r.get("id") == ident and r.get("typ") == "Reiseplanung"), None)
        if not record:
            raise ValueError("Die ausgewählte Reiseplanung ist nicht mehr vorhanden.")
        if firmenstand(record)!=firma:
            raise ValueError("Die Unternehmenszuordnung der Reiseplanung wurde geändert.")
        return record

    try:
        firma=firmenstand(record)
        from integrations.reportlab_designer.vendor.issuer import session_issuer
        issuer = session_issuer(ursprungssitzung)
        autor = {"issuer": issuer} if issuer else {}
        vorschau = reisevertrag.vorschau_aus_planung(gespeicherte_planung(), **autor)
        if not _vorschau_bestaetigen(parent, vorschau):
            return
        with storage.transaction():
            planung=gespeicherte_planung()
            from services.aerion_mail import require_reiseantwortkonto
            require_reiseantwortkonto(app,planung)
            version = reisevertrag.bereitstellen(planung, vorschau=vorschau, **autor)
    except (ValueError, RuntimeError, OSError, SQLiteError) as exc:
        QMessageBox.warning(parent, title, str(exc))
        return
    QMessageBox.information(parent, title, "Die geprüfte Fassung ist unter Aufträge → Verträge verfügbar."
                                         " Es wurde keine E-Mail gesendet.")
    return version
