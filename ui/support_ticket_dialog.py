'''Native preview, explicit private GitHub submission, and local copy.'''
import os
from pathlib import Path
import re
import stat
from queue import Empty, SimpleQueue
from threading import Thread

from PySide6.QtCore import QBuffer, QIODevice, Qt, QTimer, QUrl, qVersion
from PySide6.QtGui import QDesktopServices, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout,
)

from core import fehlerbericht as reports
from core.github_updates import VERSION


_ATTACHMENT_MAX_COUNT = 5
_ATTACHMENT_DOCUMENTS = {'.pdf', '.txt', '.md', '.csv', '.tsv', '.json', '.zip',
                         '.docx', '.xlsx', '.pptx', '.odt', '.ods', '.odp', '.rtf'}
_ATTACHMENT_VIDEOS = {'.mp4', '.mov', '.webm'}
_ATTACHMENT_BLOCKED_SUFFIXES = {'.exe', '.com', '.bat', '.cmd', '.scr', '.msi', '.dll',
                                '.ps1', '.vbs', '.js', '.py', '.sh', '.lnk', '.kdbx',
                                '.pem', '.key', '.p12', '.pfx', '.env'}
_ATTACHMENT_SECRET_NAME = re.compile(
    r'(?:^|[^a-z0-9])(?:passw[oö]rter|passwords?|passwd|credentials?|'
    r'zugangsdaten|secrets?|tokens?|recovery[ _-]?codes?|'
    r'private[ _-]?key)(?:[^a-z0-9]|$)', re.IGNORECASE)


def _local_attachment(name):
    """Check only the explicitly selected path and file metadata, never file contents."""
    path = Path(name)
    suffix = path.suffix.lower()
    if (not path.is_absolute() or str(path).startswith(('\\\\', '//'))
            or suffix not in (_ATTACHMENT_DOCUMENTS | _ATTACHMENT_VIDEOS)
            or any(value.lower() in _ATTACHMENT_BLOCKED_SUFFIXES for value in path.suffixes)
            or path.name.startswith('.') or _ATTACHMENT_SECRET_NAME.search(path.name)):
        raise ValueError('Dateityp oder Dateiname nicht zulässig.')
    info = path.stat(follow_symlinks=False)
    limit = 10_000_000 if suffix in _ATTACHMENT_VIDEOS else 25_000_000
    if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= limit:
        raise ValueError('Keine reguläre Datei innerhalb des Größenlimits.')
    return path


def _read_screenshot(name):
    """Read only explicitly selected still images, and copy pixels without metadata."""
    p = Path(name)
    if p.suffix.lower() not in {'.png', '.jpg', '.jpeg', '.webp'} or p.stat().st_size > 10_000_000:
        raise ValueError('Ungültiger Screenshot')
    reader = QImageReader(str(p))
    reader.setDecideFormatFromContent(True)
    if bytes(reader.format()).lower() not in {b'png', b'jpeg', b'webp'} or (reader.supportsAnimation() and reader.imageCount() != 1):
        raise ValueError('Ungültiger Screenshot')
    size = reader.size()
    if not size.isValid() or size.width() <= 0 or size.height() <= 0 or size.width() * size.height() > 25_000_000:
        raise ValueError('Ungültige Bildgröße')
    reader.setAutoTransform(True)
    source = reader.read()
    if source.isNull():
        raise ValueError('Bild kann nicht gelesen werden')
    image = QImage(source.size(), QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ValueError('Bild kann nicht angezeigt werden')
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.drawImage(0, 0, source)
    return image


class SupportTicketDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('supportTicketDialog')
        self.setWindowTitle('Support-Ticket / Fehler melden')
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(730, 665)
        self._draft = reports.draft(VERSION, qVersion(), include_build=True)
        self._mode = 'bug'
        self._drafts = {'bug': self._draft, 'feature': reports.feature_draft(VERSION, area=self._draft['area'])}
        self._descriptions = {}
        self._last_request = None
        self._sending = False
        self._done = False
        self._uncertain = False
        self._has_token = False
        self._result = SimpleQueue()
        self._screenshots = {}
        self._attachments = {}
        self._attachment_stats = {}
        self._frozen_bundle = None
        self._auto_submission = False
        self._attachment_may_exist = False
        self._next_screenshot = 1
        self._issue_number = None
        self._issue_session = None
        self._submission_session = None
        self._submission_profile = None
        self._retry_session = None
        self._retry_profile = None

        layout = QVBoxLayout(self)
        kind_row = QHBoxLayout()
        label = QLabel('Ticketart')
        self.kind = QComboBox()
        self.kind.setObjectName('supportTicketKind')
        self.kind.setAccessibleName('Ticketart')
        self.kind.addItem('Fehlermeldung', 'bug')
        self.kind.addItem('Funktionswunsch', 'feature')
        label.setBuddy(self.kind)
        kind_row.addWidget(label)
        kind_row.addWidget(self.kind, 1)
        layout.addLayout(kind_row)
        self.description_label = QLabel()
        layout.addWidget(self.description_label)
        self.description = QPlainTextEdit()
        self.description.setObjectName('supportTicketDescription')
        self.description.setMaximumHeight(125)
        layout.addWidget(self.description)
        self.preview_label = QLabel()
        layout.addWidget(self.preview_label)
        self.preview = QPlainTextEdit()
        self.preview.setObjectName('supportTicketPreview')
        self.preview.setReadOnly(True)
        layout.addWidget(self.preview, 1)
        self.kind.currentIndexChanged.connect(self._mode_changed)
        self.description.textChanged.connect(self._update_preview)
        self._mode_changed()

        shots = QGroupBox('Screenshots (optional)')
        area = QVBoxLayout(shots)
        note = QLabel('Entferne sichtbare Kunden- oder Zugangsdaten vor dem Senden. Bilder können '
                      'alternativ lokal kopiert und danach manuell in GitHub eingefügt werden.')
        note.setWordWrap(True)
        area.addWidget(note)
        shot_row = QHBoxLayout()
        self.shot_add = QPushButton('Screenshots auswählen …')
        self.shot_add.setObjectName('supportScreenshotAdd')
        self.shot_add.clicked.connect(self._select_screenshots)
        shot_row.addWidget(self.shot_add)
        self.shot_choice = QComboBox()
        self.shot_choice.setAccessibleName('Ausgewählter Screenshot')
        self.shot_choice.currentIndexChanged.connect(self._show_screenshot)
        shot_row.addWidget(self.shot_choice, 1)
        self.shot_copy = QPushButton('Bild kopieren')
        self.shot_copy.clicked.connect(self._copy_screenshot)
        shot_row.addWidget(self.shot_copy)
        self.shot_remove = QPushButton('Entfernen')
        self.shot_remove.clicked.connect(self._remove_screenshot)
        shot_row.addWidget(self.shot_remove)
        area.addLayout(shot_row)
        self.shot_preview = QLabel()
        self.shot_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shot_preview.setAccessibleName('Vorschau des ausgewählten Screenshots')
        self.shot_preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        area.addWidget(self.shot_preview)
        self.shot_status = QLabel()
        self.shot_status.setWordWrap(True)
        self.shot_status.setTextFormat(Qt.TextFormat.PlainText)
        area.addWidget(self.shot_status)
        for button in (self.shot_add, self.shot_copy, self.shot_remove):
            button.setAutoDefault(False)
        layout.addWidget(shots)

        files = QGroupBox('Dateien (optional)')
        files_layout = QVBoxLayout(files)
        files_note = QLabel(
            'Nur lokal vorgemerkt. Im privaten GitHub-Ticket im Browser „Dateien anhängen“ '
            'wählen und den kopierten Pfad in die Dateiauswahl einfügen. '
            'Dateiinhalte werden nicht geprüft: vor dem Anhängen sensible Daten entfernen.')
        files_note.setWordWrap(True)
        files_layout.addWidget(files_note)
        file_row = QHBoxLayout()
        self.file_add = QPushButton('Dateien auswählen …')
        self.file_add.setObjectName('supportAttachmentAdd')
        self.file_add.clicked.connect(self._select_attachments)
        file_row.addWidget(self.file_add)
        self.file_choice = QComboBox()
        self.file_choice.setObjectName('supportAttachmentSelection')
        self.file_choice.setAccessibleName('Liste der vorgemerkten Dateien')
        self.file_choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.file_choice.setMinimumContentsLength(12)
        self.file_choice.currentIndexChanged.connect(self._update_controls)
        file_row.addWidget(self.file_choice, 1)
        self.file_copy = QPushButton('Dateipfad kopieren')
        self.file_copy.setObjectName('supportAttachmentCopyPath')
        self.file_copy.clicked.connect(self._copy_attachment_path)
        file_row.addWidget(self.file_copy)
        self.file_remove = QPushButton('Entfernen')
        self.file_remove.setAccessibleName('Ausgewählte Datei entfernen')
        self.file_remove.setObjectName('supportAttachmentRemove')
        self.file_remove.clicked.connect(self._remove_attachment)
        file_row.addWidget(self.file_remove)
        files_layout.addLayout(file_row)
        self.file_status = QLabel()
        self.file_status.setTextFormat(Qt.TextFormat.PlainText)
        self.file_status.setWordWrap(True)
        files_layout.addWidget(self.file_status)
        for button in (self.file_add, self.file_copy, self.file_remove):
            button.setAutoDefault(False)
        layout.addWidget(files)

        attachment_row = QHBoxLayout()
        attachment_row.addWidget(QLabel('Anhänge übermitteln'))
        self.attachment_policy = QComboBox()
        self.attachment_policy.setObjectName('supportAttachmentPolicy')
        self.attachment_policy.addItem('Bitte auswählen …', None)
        self.attachment_policy.addItem('Automatisch ins private Fehler-Repo', 'automatic')
        self.attachment_policy.addItem('Nur lokal / später manuell', 'manual')
        attachment_row.addWidget(self.attachment_policy, 1)
        layout.addLayout(attachment_row)
        attachment_hint = QLabel('Automatisch: insgesamt bis 25 MB, dauerhafte private Git-Ablage. '
                                  'Zusätzlich zum Issues-Recht ist Contents: Read and write nötig. '
                                  'Die Dateien werden erst mit dem Senden übertragen.')
        attachment_hint.setWordWrap(True)
        layout.addWidget(attachment_hint)
        self.status = QLabel()
        self.status.setObjectName('supportTicketStatus')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        notice = QLabel('Nur „Privates Ticket senden“ überträgt Daten an GitHub. Kopieren bleibt lokal.')
        notice.setWordWrap(True)
        layout.addWidget(notice)
        row = QHBoxLayout()
        self.copy_button = QPushButton('Bericht kopieren')
        self.copy_button.setObjectName('supportTicketCopy')
        self.copy_button.clicked.connect(self._copy)
        row.addWidget(self.copy_button)
        self.open_issue_button = QPushButton('Ticket in GitHub öffnen')
        self.open_issue_button.setObjectName('supportTicketOpenIssue')
        self.open_issue_button.setAutoDefault(False)
        self.open_issue_button.clicked.connect(self._open_issue)
        row.addWidget(self.open_issue_button)
        row.addStretch(1)
        self.close_button = QPushButton('Schließen')
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button)
        self.submit = QPushButton('Privates Ticket senden')
        self.submit.setObjectName('supportTicketSend')
        self.submit.clicked.connect(self._submit)
        row.addWidget(self.submit)
        for button in (self.copy_button, self.close_button, self.submit):
            button.setAutoDefault(False)
        layout.addLayout(row)
        self._poll = QTimer(self)
        self._poll.setInterval(100)
        self._poll.timeout.connect(self._handle_result)
        self._refresh_token_status()
        self._show_screenshot()

    def _mode_changed(self):
        target = self.kind.currentData()
        if self._last_request is not None:
            return
        if target != self._mode:
            self._descriptions[self._mode] = self.description.toPlainText()
            self._mode = target
            self.description.setPlainText(self._descriptions.get(target, ''))
        self._draft = self._drafts[target]
        if target == 'feature':
            self.setWindowTitle('Support-Ticket / Funktionswunsch')
            self.description_label.setText('Welche Funktion fehlt und wofür brauchst du sie?')
            self.description.setPlaceholderText('Beschreibe dein Ziel und wie die Funktion arbeiten soll. '
                                                'Bitte keine Kunden- oder Zugangsdaten eintragen.')
            self.preview_label.setText('Vorschau: Version und Bereich, ohne Fehlerdiagnose')
        else:
            self.setWindowTitle('Support-Ticket / Fehler melden')
            self.description_label.setText('Was ist passiert? Was hätte passieren sollen?')
            self.description.setPlaceholderText('Optional: Schritte zum Nachstellen. '
                                                'Bitte keine Kunden- oder Zugangsdaten eintragen.')
            self.preview_label.setText('Vorschau: technische Daten, erlaubte Aktionsnamen und Fehlerstelle')
        self._update_preview()
        if hasattr(self, 'status'):
            self._refresh_token_status()

    def _update_preview(self):
        try:
            text = reports.report_text({**self._draft, 'description': self.description.toPlainText()})
        except ValueError:
            text = reports.report_text(self._draft) + '\nDie Beschreibung passt noch nicht in den Bericht.'
        self.preview.setPlainText(text)

    def _select_screenshots(self):
        if self._sending or self._frozen_bundle is not None:
            return
        names, _ = QFileDialog.getOpenFileNames(self, 'Screenshots auswählen', '',
                                               'Bilder (*.png *.jpg *.jpeg *.webp)')
        if not names:
            return
        rejected = 0
        for name in names:
            if len(self._screenshots) >= 3 or name in self._screenshots:
                rejected += 1
                continue
            try:
                image = _read_screenshot(name)
            except (OSError, ValueError):
                rejected += 1
                continue
            self._screenshots[name] = image
            self.shot_choice.addItem('Bild ' + str(self._next_screenshot), name)
            self._next_screenshot += 1
            self.shot_choice.setCurrentIndex(self.shot_choice.count() - 1)
        self.shot_status.setText('Nicht alle Bilder hinzugefügt. Maximal drei PNG-, JPEG- oder '
                                 'WebP-Bilder unter 10 MB, ohne Duplikate.' if rejected else '')
        self._show_screenshot()

    def _show_screenshot(self, *_):
        img = self._screenshots.get(self.shot_choice.currentData())
        if img is not None:
            self.shot_preview.setPixmap(QPixmap.fromImage(img).scaled(520, 132,
                                       Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))
            self.shot_preview.show()
        else:
            self.shot_preview.clear()
            self.shot_preview.hide()
        self._update_controls()

    def _remove_screenshot(self):
        if self._sending or self._frozen_bundle is not None:
            return
        self._screenshots.pop(self.shot_choice.currentData(), None)
        self.shot_choice.removeItem(self.shot_choice.currentIndex())
        self.shot_status.clear()
        self._show_screenshot()

    def _copy_screenshot(self):
        img = self._screenshots.get(self.shot_choice.currentData())
        if img is not None:
            QApplication.clipboard().setImage(img)
            self.shot_status.setText('Bild kopiert. Es wurde nichts hochgeladen.')

    def _select_attachments(self):
        if self._sending or self._frozen_bundle is not None:
            return
        formats = ' '.join('*' + suffix for suffix in sorted(_ATTACHMENT_DOCUMENTS | _ATTACHMENT_VIDEOS))
        names, _ = QFileDialog.getOpenFileNames(self, 'Dateien auswählen', '',
                                               f'Unterstützte Dateien ({formats})')
        if not names:
            return
        rejected = 0
        for name in names:
            key = os.path.normcase(os.path.normpath(name))
            if key in self._attachments or len(self._attachments) >= _ATTACHMENT_MAX_COUNT:
                rejected += 1
                continue
            try:
                path = _local_attachment(name)
                fingerprint = self._attachment_fingerprint(path.stat(follow_symlinks=False))
            except (OSError, ValueError):
                rejected += 1
                continue
            self._attachments[key] = path
            self._attachment_stats[key] = fingerprint
            self.file_choice.addItem(path.name, key)
            self.file_choice.setCurrentIndex(self.file_choice.count() - 1)
        text = f'{len(self._attachments)} von {_ATTACHMENT_MAX_COUNT} Dateien vorgemerkt.'
        if rejected:
            text += (' Nicht alle Dateien wurden übernommen: Duplikate, nicht unterstützte '
                     'Dateien oder Größenlimit (Videos 10 MB, andere 25 MB).')
        self.file_status.setText(text)
        self._update_controls()

    def _remove_attachment(self):
        if self._sending or self._frozen_bundle is not None:
            return
        self._attachment_stats.pop(self.file_choice.currentData(), None)
        self._attachments.pop(self.file_choice.currentData(), None)
        self.file_choice.removeItem(self.file_choice.currentIndex())
        self.file_status.setText(f'{len(self._attachments)} von {_ATTACHMENT_MAX_COUNT} Dateien vorgemerkt.')
        self._update_controls()

    def _copy_attachment_path(self):
        if self._sending:
            return
        path = self._attachments.get(self.file_choice.currentData())
        if path is None:
            return
        try:
            path = _local_attachment(path)
        except (OSError, ValueError):
            self.file_status.setText('Die ausgewählte Datei ist nicht mehr verfügbar oder zulässig.')
            return
        QApplication.clipboard().setText(str(path))
        self.file_status.setText('Dateipfad kopiert. In die Dateiauswahl von GitHub einfügen. '
                                 'Es wurde nichts hochgeladen.')

    def _open_issue(self):
        if self._issue_number is not None and self._session() is self._issue_session:
            if not QDesktopServices.openUrl(QUrl(
                    f'https://github.com/{reports.ISSUE_REPO}/issues/{self._issue_number}')):
                self.status.setText(f'Privates Ticket #{self._issue_number} konnte nicht im Browser geöffnet werden.')

    def _session(self):
        owner = self.parentWidget()
        if getattr(owner, '_gesperrt', False) or getattr(owner, '_logged_out', False):
            return None
        session = getattr(owner, 'session', None)
        login = getattr(session, 'login', '')
        return session if isinstance(login, str) and login.strip() else None

    def _refresh_token_status(self):
        session = self._session()
        self._has_token = False
        hint = 'Ohne aktives FelxiSuite-Konto kannst du den Bericht kopieren.'
        if session is not None:
            try:
                self._has_token = bool(reports.ticket_token(session))
            except (ValueError, RuntimeError, OSError):
                hint = 'Der Fehler-Token ist nicht lesbar. Bitte unter Einstellungen → Zugangsdaten prüfen.'
            else:
                hint = ('' if self._has_token else 'Für private GitHub-Tickets einen Fehler-Token '
                        'unter Einstellungen → Zugangsdaten hinterlegen. Kopieren bleibt möglich.')
        self._update_controls()
        if self._last_request is None:
            self.status.setText(hint)

    def _update_controls(self, *_):
        can_send = self._session() is not None and self._has_token
        self.submit.setEnabled(can_send and not (self._sending or self._done or self._uncertain))
        self.close_button.setEnabled(not self._sending)
        self.copy_button.setEnabled(not self._sending)
        self.kind.setEnabled(self._last_request is None and not self._sending)
        self.open_issue_button.setVisible(self._issue_number is not None
                                          and self._session() is self._issue_session)
        can_edit_attachments = not self._sending and self._frozen_bundle is None
        self.attachment_policy.setEnabled(can_edit_attachments and not self._done and not self._uncertain)
        self.shot_add.setEnabled(can_edit_attachments and len(self._screenshots) < 3)
        has_image = self.shot_choice.currentData() in self._screenshots
        self.shot_choice.setEnabled(bool(self._screenshots) and not self._sending)
        self.shot_copy.setEnabled(has_image and not self._sending)
        self.shot_remove.setEnabled(has_image and can_edit_attachments)
        self.file_add.setEnabled(can_edit_attachments and len(self._attachments) < _ATTACHMENT_MAX_COUNT)
        has_file = self.file_choice.currentData() in self._attachments
        self.file_choice.setEnabled(bool(self._attachments) and not self._sending)
        self.file_copy.setEnabled(has_file and not self._sending)
        self.file_remove.setEnabled(has_file and can_edit_attachments)

    def _copy(self):
        if self._sending:
            return
        try:
            raw = self.description.toPlainText()
            payload = reports.validate_report({**self._draft, 'description': raw})
            text = reports.report_text(payload)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        QApplication.clipboard().setText(text)
        redacted = payload['description'] != raw.strip()
        self.status.setText('Bereinigter Bericht kopiert. Es wurde nichts gesendet.'
                            if redacted else 'Bericht kopiert. Es wurde nichts gesendet.')

    @staticmethod
    def _attachment_fingerprint(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode)

    def _prepare_attachment_bundle(self):
        entries = []
        total = 0
        for index, image in enumerate(self._screenshots.values(), 1):
            buffer = QBuffer()
            if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, 'PNG'):
                raise ValueError('Ein Screenshot konnte nicht für die Übermittlung vorbereitet werden.')
            data = bytes(buffer.data())
            total += len(data)
            if total > reports.ATTACHMENT_TOTAL_LIMIT or len(data) > 10_000_000:
                raise ValueError('Die Screenshot-PNGs überschreiten das Größenlimit.')
            entries.append((f'Screenshot-{index}.png', data))
        for key, selected in self._attachments.items():
            try:
                path = _local_attachment(selected)
                expected = self._attachment_stats[key]
                if self._attachment_fingerprint(path.stat(follow_symlinks=False)) != expected:
                    raise ValueError
                if expected[2] + total > reports.ATTACHMENT_TOTAL_LIMIT:
                    raise ValueError('size')
                with path.open('rb') as stream:
                    if self._attachment_fingerprint(os.fstat(stream.fileno())) != expected:
                        raise ValueError
                    data = stream.read(expected[2] + 1)
                    if len(data) != expected[2] or self._attachment_fingerprint(os.fstat(stream.fileno())) != expected:
                        raise ValueError
                if self._attachment_fingerprint(path.stat(follow_symlinks=False)) != expected:
                    raise ValueError
            except (OSError, ValueError, KeyError) as exc:
                if exc.args == ('size',):
                    raise ValueError('Ticket-Anhänge dürfen zusammen höchstens 25 MB umfassen.') from None
                raise ValueError('Eine ausgewählte Datei ist nicht mehr unverändert verfügbar. Bitte erneut auswählen.') from None
            total += len(data)
            entries.append((path.name, data))
        return reports.attachment_bundle(entries)

    def _submit(self):
        session = self._session()
        if session is None or not self._has_token or self._sending or self._done or self._uncertain:
            return
        from core.storage import data_dir
        if self._retry_session is not None and (session is not self._retry_session or data_dir() != self._retry_profile):
            self.status.setText('Das ursprüngliche Anmeldeprofil ist nicht mehr aktiv. Bitte den Dialog schließen.')
            return
        text = self.description.toPlainText()
        try:
            payload = reports.validate_report({**self._draft, 'description': text})
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if payload['description'] != text.strip():
            self.description.setPlainText(payload['description'])
            self.status.setText('Erkannte sensible Angaben wurden entfernt. '
                                'Bitte die Beschreibung prüfen und erneut auf Senden klicken.')
            return
        if payload.get('kind') == 'feature' and not payload['description']:
            self.status.setText('Bitte beschreibe den gewünschten Funktionswunsch.')
            return
        if self._last_request is not None and payload['description'] != self._last_request:
            self.status.setText('Die Übermittlung wurde nicht bestätigt. Bitte für einen sicheren '
                                'Wiederholversuch die ursprüngliche Beschreibung beibehalten '
                                'oder den Dialog für eine neue Meldung schließen.')
            return
        try:
            token = reports.ticket_token(session)
        except (ValueError, RuntimeError, OSError):
            self._has_token = False
            self._update_controls()
            self.status.setText('Der Fehler-Token konnte nicht gelesen werden. '
                                'Du kannst den Bericht stattdessen kopieren.')
            return
        if not token:
            self._refresh_token_status()
            self.status.setText('Bitte zuerst unter Einstellungen → Zugangsdaten einen Fehler-Token '
                                'hinterlegen oder den Bericht kopieren.')
            return
        policy = 'automatic' if self._frozen_bundle is not None else self.attachment_policy.currentData()
        has_attachments = bool(self._screenshots or self._attachments)
        if has_attachments and policy not in ('automatic', 'manual'):
            self.status.setText('Bitte wähle, wie die Anhänge übertragen werden sollen. Noch kein Ticket gesendet.')
            return
        self._auto_submission = has_attachments and policy == 'automatic'
        if self._auto_submission and self._frozen_bundle is None:
            try:
                self._frozen_bundle = self._prepare_attachment_bundle()
            except (OSError, ValueError) as exc:
                self.status.setText(str(exc) if isinstance(exc, ValueError) else 'Anhang nicht lesbar. Kein Ticket gesendet.')
                return
        bundle = self._frozen_bundle if self._auto_submission else None
        self._submission_session = session
        self._submission_profile = data_dir()
        self._retry_session = session
        self._retry_profile = self._submission_profile
        self._last_request = payload['description']
        self._sending = True
        self._update_controls()
        self.description.setReadOnly(True)
        self.status.setText('Privates Anhangspaket und GitHub-Ticket werden gesendet …' if bundle else 'Privates GitHub-Ticket wird gesendet …')
        results = self._result

        def work():
            try:
                results.put((True, reports.send(payload, token, attachments=bundle) if bundle is not None else reports.send(payload, token)))
            except reports.IssueStatusUnknown:
                results.put((None, 'GitHub konnte das Ticket nicht bestätigen. '
                              'Bitte zuerst im privaten Repository nach dem Bericht suchen. '
                              'Du kannst den Bericht kopieren.' + (' Das private Anhangspaket ist bereits gespeichert.' if bundle else '')))
            except reports.AttachmentAccessDenied as exc:
                results.put((False, exc))
            except RuntimeError as exc:
                results.put((False, str(exc)))
            except Exception:
                results.put((False, 'Die Übermittlung ist fehlgeschlagen.'))

        Thread(target=work, daemon=True).start()
        self._poll.start()

    def _handle_result(self):
        try:
            ok, result = self._result.get_nowait()
        except Empty:
            return
        self._poll.stop()
        self._sending = False
        from core.storage import data_dir
        session = self._submission_session
        same_profile = data_dir() == self._submission_profile
        same_session = same_profile and session is not None and self._session() is session
        self._submission_session = None
        self._submission_profile = None
        self._done = ok is True
        self._uncertain = ok is None
        if self._auto_submission:
            if isinstance(result, reports.AttachmentAccessDenied):
                result = str(result)
                if not self._attachment_may_exist:
                    self._frozen_bundle = None
                    result += ' Du kannst stattdessen ausdrücklich „Nur lokal / später manuell“ wählen.'
                else:
                    result += ' Frühere Übertragung ist nicht abschließend geklärt; bitte nur dieselbe Auswahl erneut senden.'
            else:
                self._attachment_may_exist = True
        remembered = False
        if ok and same_profile and session is not None:
            try:
                from core.ticket_nachrichten import remember_ticket
                remember_ticket(session, result)
                remembered = True
            except Exception:
                # The issue is confirmed even if the local bookmark failed.
                pass
        if not same_session:
            self._issue_number = None
            self._issue_session = None
            self._has_token = False
            self._update_controls()
            self.status.setText('Die ursprüngliche Anmeldung ist nicht mehr aktiv. Bitte den Dialog schließen.')
            return
        if ok:
            self._issue_number = result
            self._issue_session = session
        self._update_controls()
        if ok:
            text = f'Privates Ticket #{result} wurde angelegt.'
            if not remembered:
                text += ' Die lokale Beobachtung konnte nicht gespeichert werden.'
            if self._auto_submission:
                text += ' Alle ausgewählten Anhänge wurden im privaten Repository bestätigt und im Ticket verlinkt.'
            elif self._screenshots:
                text += ' Kopiere die Screenshots und füge sie im GitHub-Kommentar ein.'
            if self._attachments and not self._auto_submission:
                text += ' Öffne das Ticket in GitHub, um die Dateien manuell anzuhängen.'
            self.status.setText(text)
        else:
            self.status.setText(result)

    def reject(self):
        if not self._sending:
            super().reject()

    def closeEvent(self, event):
        if self._sending:
            event.ignore()
        else:
            super().closeEvent(event)


def support_form_oeffnen(parent=None):
    dialog = SupportTicketDialog(parent)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
