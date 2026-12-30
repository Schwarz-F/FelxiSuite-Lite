"""Lifecycle and write guards for independent native document-editor windows."""
from copy import deepcopy
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QDialog, QMessageBox
from shiboken6 import isValid


def _profile(app):
    picker = getattr(getattr(app, "tabs", None), "company_pick", None)
    return picker.currentText() if picker is not None else None


def _identity(record):
    if not record:
        return None
    if record.get("id"):
        return ("id", str(record["id"]))
    return ("number", str(record.get("rechnungsnummer") or ""),
            str(record.get("typ") or ""))


def _find(app, identity):
    if identity is None:
        return None
    return next((r for r in getattr(app, "belege_records", [])
                 if _identity(r) == identity), None)


def capture_editor_context(editor, record):
    from core.storage import data_dir
    app = editor.app
    editor._designer_profile = _profile(app)
    editor._designer_data_dir = str(data_dir())
    editor._designer_user_session = getattr(app, "session", None)
    found = _find(app, _identity(record))
    editor._designer_record_identity = _identity(found)
    editor._designer_record_baseline = deepcopy(found)


def active_designers(app):
    return [w for w in tuple(getattr(app, "_open_document_designers", ())) if isValid(w)]


def register_designer(editor):
    app = editor.app
    if not hasattr(editor, "_designer_profile"):
        capture_editor_context(editor, getattr(editor, "rec", None))
    if not hasattr(app, "_open_document_designers"):
        app._open_document_designers = set()
    app._open_document_designers.add(editor)
    editor.finished.connect(lambda *_: app._open_document_designers.discard(editor))
    editor.destroyed.connect(lambda *_: app._open_document_designers.discard(editor))


def designer_access_allowed(editor):
    if not getattr(editor, "_embedded_designer", False):
        return True
    from core.storage import data_dir
    app = editor.app
    if getattr(app, "_gesperrt", False) or getattr(app, "_logged_out", False):
        return False
    if getattr(editor,"_designer_suspended",False):
        return False
    if getattr(editor,"_designer_data_dir",str(data_dir())) != str(data_dir()):
        return False
    if getattr(editor,"_designer_user_session",getattr(app,"session",None)) is not getattr(app,"session",None):
        return False
    name = getattr(editor, "_designer_profile", None)
    if name is not None and _profile(app) != name:
        return False
    if getattr(editor, "_vertragsmodus", False):
        rights = getattr(editor, "_vertragsanlage_erlaubt", None)
        return bool(rights()) if rights is not None else True
    if getattr(app, "session", None) is not None and hasattr(app, "_aktion_erlaubt"):
        return bool(app._aktion_erlaubt("auftraege.bearbeiten" if getattr(editor,"rec",None)
                                       else "auftraege.neues_dokument"))
    return True


def validate_editor_write(editor, *, draft=False):
    app = getattr(editor, "app", None)
    if app is None:
        return True
    # Keep untouched workflows unchanged in the absence of parallel editors.
    if not getattr(editor, "_embedded_designer", False) and not active_designers(app):
        return True
    if not designer_access_allowed(editor) or getattr(app, "_gesperrt", False) or getattr(app, "_logged_out", False):
        QMessageBox.warning(editor, "Dokumenteditor",
            "Die Anmeldung, Berechtigung oder das Unternehmen hat gewechselt. Bitte öffnen Sie den Editor erneut.")
        return False
    identity = getattr(editor, "_designer_record_identity", None)
    baseline = getattr(editor, "_designer_record_baseline", None)
    if identity and _find(app, identity) != baseline:
        QMessageBox.warning(editor, "Dokument inzwischen geändert",
            "Dieser Beleg wurde in einem anderen Vorgang geändert oder gelöscht. "
            "Bitte schließen Sie den Editor und öffnen Sie die aktuelle Fassung erneut.")
        return False
    if not getattr(editor, "rec", None):
        records = getattr(app, "belege_records", [])
        mother = getattr(editor, "rechnung_fuer", "")
        if mother and getattr(editor, "typ", "") == "Rechnung":
            if not any(r.get("rechnungsnummer") == mother for r in records):
                QMessageBox.warning(editor, "Verknüpfung geändert",
                    "Das Bezugsdokument existiert nicht mehr.")
                return False
            if any(r.get("typ") == "Rechnung" and r.get("rechnung_fuer") == mother
                   and r.get("status") != "storniert" for r in records):
                QMessageBox.warning(editor, "Rechnung bereits vorhanden",
                    "Für dieses Bezugsdokument wurde inzwischen eine Rechnung erstellt.")
                return False
        offer = getattr(editor, "_angebot_fuer", "")
        if offer and getattr(editor, "typ", "") == "Bestellung":
            source = next((r for r in records if r.get("typ") == "Angebot"
                           and r.get("rechnungsnummer") == offer), None)
            if source is None or source.get("angebots_status") == "abgelehnt":
                QMessageBox.warning(editor, "Angebot geändert",
                    "Das Bezugsangebot ist inzwischen gelöscht oder abgelehnt worden.")
                return False
            if source.get("bestellung_fuer") and any(
                    r.get("typ") == "Bestellung" and r.get("status") != "storniert"
                    and r.get("rechnungsnummer") == source["bestellung_fuer"] for r in records):
                QMessageBox.warning(editor, "Auftrag bereits vorhanden",
                    "Für dieses Angebot wurde inzwischen ein Auftrag erstellt.")
                return False
    # Contracts have optimistic revision checks and duplicate numbers in
    # vertragsakte.entwurf_speichern itself.
    if getattr(editor,"_vertragsmodus",False):
        return True
    field = getattr(editor, "e_nummer", None)
    if field is None:
        return True
    number = field.text().strip()
    if not number:
        return True
    from core.entwurfsablage import ohne_entwurfsmarker, entwurfsnummer, ist_entwurf
    raw_numbers = {number}
    if ist_entwurf(getattr(editor, "rec", None)):
        raw_numbers.add(ohne_entwurfsmarker(number))
    if draft or getattr(editor,"typ",None) == "Bestellung":
        raw_numbers.add(entwurfsnummer(number))
    for record in getattr(app, "belege_records", []):
        if _identity(record) == identity:
            continue
        if str(record.get("rechnungsnummer") or "") in raw_numbers:
            QMessageBox.warning(editor, "Belegnummer bereits vergeben",
                "Diese Nummer wurde inzwischen benutzt. Bitte wählen Sie unter Dokumentdaten eine freie Belegnummer.")
            return False
    return True


def company_change_allowed(app, name):
    for editor in active_designers(app):
        old = getattr(editor, "_designer_profile", None)
        if old is not None and name != old:
            picker = getattr(getattr(app, "tabs", None), "company_pick", None)
            if picker is not None:
                with QSignalBlocker(picker):
                    picker.setCurrentText(old)
            QMessageBox.information(app, "Unternehmen wechseln",
                "Bitte schließen Sie zuvor die offenen Dokumenteditoren. "
                "Sie können Sortware für das aktuelle Unternehmen weiterhin verwenden.")
            return False
    return True


def suspend_designers(app):
    """Hide all independent workspaces and their dialogs before the PIN overlay."""
    state = []
    for editor in active_designers(app):
        dialogs = [d for d in editor.findChildren(QDialog) if d.isWindow() and d.isVisible()]
        state.append((editor, editor.isVisible(), editor.isEnabled(),
                      [(d, d.isEnabled()) for d in dialogs]))
        editor._designer_suspended = True
        for dialog in dialogs:
            dialog.hide()
            dialog.setEnabled(False)
        editor.hide()
        editor.setEnabled(False)
    return state


def resume_designers(state):
    for editor, was_visible, enabled, dialogs in state:
        if not isValid(editor) or editor not in active_designers(editor.app):
            continue
        editor._designer_suspended = False
        editor.setEnabled(enabled)
        if not designer_access_allowed(editor):
            continue
        if was_visible:
            editor.show()
        for dialog, old_enabled in dialogs:
            if isValid(dialog):
                dialog.setEnabled(old_enabled)
                dialog.show()


def close_designers(app, *, locked_discard=False):
    """Normal close uses the existing draft decision; locked discard reveals no data."""
    for editor in active_designers(app):
        if locked_discard:
            editor.done(QDialog.Rejected)
        else:
            editor.reject()
        if editor in active_designers(app):
            return False
    return True
