"""Export dialog for a selected outgoing invoice."""
from pathlib import Path
import re

from PySide6.QtCore import QIODevice, QSaveFile
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QScrollArea,
                               QVBoxLayout, QWidget)

from core.firmen_snapshot import beleg_profilname, firmenprofil_index
from core.storage import load_kunden, load_profiles
from services.e_rechnung import (LEISTUNGSFELDER, export_vorbelegung, offene_exportfelder,
                                 rechnungsdaten, xrechnung_xml, zugferd_mit_rechnungsvorlage)
from ui.sizing import fit_to_screen


def exportieren(parent, record, *, render_pdf):
    profiles = load_profiles()
    profile_name = beleg_profilname(record, firmenprofil_index(profiles))
    if not profile_name and not (record.get("unternehmen_profil") or record.get("firma_snapshot")):
        names = [p["profil_name"] for p in profiles if p.get("profil_name")]
        if names:
            profile_name, ok = QInputDialog.getItem(
                parent, "Aussteller für den Export",
                "In diesem Beleg ist kein Aussteller gespeichert. Firmenprofil für diesen Export auswählen:",
                names, 0, False)
            if not ok:
                return QDialog.Rejected
            record = {**record, "unternehmen_profil": profile_name}
    company, defaults = export_vorbelegung(record, profiles, load_kunden())
    dialog = QDialog(parent)
    dialog.setWindowTitle("E-Rechnung exportieren")
    layout = QVBoxLayout(dialog)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    form = QFormLayout(content)
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    scroll.setWidget(content)
    layout.addWidget(scroll, 1)
    formatwahl = QComboBox()
    formatwahl.addItem("XRechnung für Behörden · UBL XML (3.0.2)", "xml")
    formatwahl.addItem("ZUGFeRD · PDF mit EN-16931-XML", "pdf")
    form.addRow("Format", formatwahl)
    fehlend_xml = offene_exportfelder(record, company, xrechnung=True, angaben=defaults)
    fehlend_pdf = offene_exportfelder(record, company, xrechnung=False, angaben=defaults)
    fehlend = {**fehlend_xml, **fehlend_pdf}
    info = QLabel(
        f"Fehlende Ausstellerdaten werden aus dem Firmenprofil „{profile_name}“ ergänzt."
        if profile_name else "Für den Beleg wurde kein zugeordnetes Firmenprofil gefunden."
    )
    info.setWordWrap(True)
    form.addRow(info)
    leistungsmodus = QComboBox()
    leistungsmodus.setObjectName("leistungsmodus")
    leistungsmodus.addItem("Einzelnes Liefer-/Leistungsdatum", "datum")
    leistungsmodus.addItem("Leistungszeitraum", "zeitraum")
    form.addRow("Lieferung oder Leistung", leistungsmodus)
    if "leistungsmodus" in fehlend:
        fehlend.update(LEISTUNGSFELDER)
    fields = {}
    for key, label in fehlend.items():
        if key in ("nullsteuer", "befreiungsgrund", "leistungsmodus"):
            continue
        value = "" if key == "seller_vat" else defaults.get(key, "")
        field = fields[key] = QLineEdit(value)
        field.setObjectName(key)
        form.addRow(label, field)
        if key in LEISTUNGSFELDER and key != "lieferland":
            field.setPlaceholderText("TT.MM.JJJJ")
        if key == "seller_vat":
            field.setPlaceholderText("Deutschland: DE und neun Ziffern")
            field.setToolTip("Im Beleg oder Firmenprofil fehlt eine USt-IdNr. im passenden Format. "
                             "Alternativ kannst du die Steuernummer des Ausstellers angeben.")
            tax = fields["seller_tax"] = QLineEdit()
            tax.setObjectName("seller_tax")
            form.addRow("Steuernummer (alternativ)", tax)

    nullsteuer = QComboBox()
    nullsteuer.setObjectName("nullsteuer")
    nullsteuer.addItem("Bitte auswählen", "")
    nullsteuer.addItem("Nullsteuersatz", "Z")
    nullsteuer.addItem("Steuerbefreiung", "E")
    form.addRow("Steuerkategorie für 0 %", nullsteuer)
    exemption = fields["befreiungsgrund"] = QLineEdit(defaults.get("befreiungsgrund", ""))
    exemption.setObjectName("befreiungsgrund")
    form.addRow("Grund der Steuerbefreiung", exemption)

    def sichtbarkeit():
        xrechnung = formatwahl.currentData() == "xml"
        needed = dict(fehlend_xml if xrechnung else fehlend_pdf)
        modus_sichtbar = "leistungsmodus" in needed
        form.setRowVisible(leistungsmodus, modus_sichtbar)
        if modus_sichtbar:
            if leistungsmodus.currentData() == "datum":
                needed["leistungsdatum"] = LEISTUNGSFELDER["leistungsdatum"]
            else:
                for key in ("leistungszeitraum_von", "leistungszeitraum_bis"):
                    needed[key] = LEISTUNGSFELDER[key]
                if not defaults["lieferland"]:
                    needed["lieferland"] = LEISTUNGSFELDER["lieferland"]
        for key, field in fields.items():
            form.setRowVisible(field, key in needed or (key == "seller_tax" and "seller_vat" in needed))
        form.setRowVisible(nullsteuer, "nullsteuer" in needed)
        if "nullsteuer" in needed:
            current = {**defaults, "nullsteuer": nullsteuer.currentData()}
            missing = offene_exportfelder(record, company, xrechnung=xrechnung, angaben=current)
            form.setRowVisible(exemption, "befreiungsgrund" in missing)

    formatwahl.currentIndexChanged.connect(sichtbarkeit)
    leistungsmodus.currentIndexChanged.connect(sichtbarkeit)
    nullsteuer.currentIndexChanged.connect(sichtbarkeit)
    sichtbarkeit()
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Save).setText("Speichern")
    buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
    layout.addWidget(buttons)
    buttons.rejected.connect(dialog.reject)
    def groesse_anpassen():
        # Bei vollständig vorbelegten Rechnungen gibt es nur 2-3 sichtbare
        # Zeilen. Keine feste 720-Pixel-Leerfläche erzeugen.
        sichtbar = sum(form.isRowVisible(i) for i in range(form.rowCount()))
        felder_h = max(100, min(570, sichtbar * 38 + 18))
        scroll.setMinimumHeight(0)
        scroll.setMaximumHeight(felder_h)
        fit_to_screen(dialog, 610, min(710, felder_h + 102),
                      min_w=500, min_h=220)

    from PySide6.QtCore import QTimer
    formatwahl.currentIndexChanged.connect(
        lambda _: QTimer.singleShot(0, groesse_anpassen))
    leistungsmodus.currentIndexChanged.connect(
        lambda _: QTimer.singleShot(0, groesse_anpassen))
    nullsteuer.currentIndexChanged.connect(
        lambda _: QTimer.singleShot(0, groesse_anpassen))
    groesse_anpassen()

    def speichern():
        ext = formatwahl.currentData()
        try:
            angaben = {**defaults, **{key: field.text().strip() for key, field in fields.items()
                                     if form.isRowVisible(field)}}
            if form.isRowVisible(nullsteuer):
                angaben["nullsteuer"] = nullsteuer.currentData()
            data = rechnungsdaten(record, company, xrechnung=ext == "xml", angaben=angaben)
            content = (xrechnung_xml(data) if ext == "xml"
                       else zugferd_mit_rechnungsvorlage(record, company, data, render_pdf))
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(dialog, "E-Rechnung nicht erstellt", str(exc))
            return
        name = re.sub(r'[^\w.-]+', '_', data["number"])
        dest, _ = QFileDialog.getSaveFileName(dialog, "E-Rechnung speichern", f"{name}.{ext}",
                                            "XRechnung für Behörden (*.xml)" if ext == "xml" else "ZUGFeRD (*.pdf)")
        if not dest:
            return
        if Path(dest).suffix.lower() != "." + ext:
            dest += "." + ext
        file = QSaveFile(dest)
        if not file.open(QIODevice.WriteOnly) or file.write(content) != len(content) or not file.commit():
            QMessageBox.warning(dialog, "Speichern fehlgeschlagen", file.errorString())
            return
        dialog.accept()
    buttons.accepted.connect(speichern)
    return dialog.exec()
