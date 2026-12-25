"""Gemeinsamer, dokumenttypgesteuerter Nach-Erstellung-Dialog.

Die Einstellungen unter Dokumente & Vorlagen -> Dokumenttypen ->
Nach-Erstellung steuern Mahnungen und reguläre Belege identisch.
"""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QCheckBox, QPushButton, QWidget, QScrollArea)


def auswahl_nach_erstellung(parent, dokumente, cfg, *, brief=False,
                            ohne_fenster=False, alle_druckbar=False):
    """Gibt ausgewählte Aktionen als [(record, options), ...] zurück.

    None bedeutet übersprungen / abgebrochen. Der Dialog speichert
    selbst keine PDFs und verändert keine Datensätze.
    """
    from settings import load_settings
    from core.mailentwurf import gemeinsamer_entwurf_aktiv, regeln_fuer
    settings = load_settings(include_secrets=False)
    ne = (cfg or {}).get('nach_erstellung') or {}
    if ne.get('ueberspringen', settings.get('nach_erstellung_ueberspringen', False)):
        return None
    start = {
        'email': bool(ne.get('email', settings.get('nach_erstellung_email', True))),
        'pdf': bool(ne.get('pdf', settings.get('nach_erstellung_pdf', False))),
        'druck': bool(ne.get('druck', settings.get('nach_erstellung_druck', False))),
        'speichern': bool(ne.get('speichern', False)),
    }
    dlg = QDialog(parent)
    dlg.setWindowTitle('Dokumente ausgeben')
    dlg.setModal(True)
    dlg.setMinimumWidth(530)
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel('Es wurden erstellt: ' + ', '.join(
        f"{d.get('typ', '')} {d.get('rechnungsnummer', '')}" for d in dokumente)))
    layout.addWidget(QLabel('Was soll damit passieren?'))

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.NoFrame)
    host = QWidget()
    content = QVBoxLayout(host)
    content.setContentsMargins(0, 0, 0, 0)
    zeilen = []
    for d in dokumente:
        typ = d.get("typ", "")
        mail_nur_manuell = False
        if gemeinsamer_entwurf_aktiv(typ):
            regeln, _ = regeln_fuer(typ, firma=d.get("firma_snapshot"),
                                    auftragsart=d.get("auftragsart") or "")
            mail_nur_manuell = regeln["ausloeser"] == "manuell"
        content.addWidget(QLabel(f"{typ} {d.get('rechnungsnummer', '')}:"))
        line = QHBoxLayout()
        cbs = {}
        for key, label in (('email', 'E-Mail-Entwurf'),
                           ('pdf', 'PDF öffnen'),
                           ('druck', 'Jetzt drucken'),
                           ('speichern', 'PDF speichern unter …')):
            if key == 'druck' and not (brief or alle_druckbar):
                continue
            if key == "email" and mail_nur_manuell:
                continue
            cb = QCheckBox(label)
            cb.setChecked(start[key])
            cbs[key] = cb
            line.addWidget(cb)
        etikett = None
        if ohne_fenster and 'druck' in cbs:
            etikett = QCheckBox('Adressetikett drucken')
            etikett.setChecked(True)
            etikett.setEnabled(cbs['druck'].isChecked())
            cbs['druck'].toggled.connect(etikett.setEnabled)
        content.addLayout(line)
        if etikett is not None:
            content.addWidget(etikett)
        zeilen.append((d, cbs, etikett))
    content.addStretch(1)
    scroll.setWidget(host)
    layout.addWidget(scroll)
    actions = QHBoxLayout()
    no = QPushButton('Nichts tun')
    no.setProperty('class', 'secondary')
    no.clicked.connect(dlg.reject)
    yes = QPushButton('Ausführen')
    yes.clicked.connect(dlg.accept)
    actions.addWidget(no)
    actions.addStretch(1)
    actions.addWidget(yes)
    layout.addLayout(actions)
    dlg.adjustSize()
    if dlg.exec() != QDialog.Accepted:
        return None
    return [(record, {**{key: cb.isChecked() for key, cb in cbs.items()},
                      'etikett': bool(etikett and etikett.isChecked())})
            for record, cbs, etikett in zeilen]
