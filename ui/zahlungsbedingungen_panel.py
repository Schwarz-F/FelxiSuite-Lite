"""Originale native Zahlungsbedingungen; lokal oder zentraler Firmenscope."""
from datetime import datetime
from uuid import uuid4
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QGroupBox,QCheckBox,QLineEdit,QLabel,QPushButton,QMessageBox
from core.payment_terms import DEFAULT_TERMS,checked_terms,decimal_text,day_text
from services.server_payment_terms import PaymentTermsClient,allowed


def load_settings(*args,**kwargs):
    from settings import load_settings as fn
    return fn(*args,**kwargs)


def save_settings(*args,**kwargs):
    from settings import save_settings as fn
    return fn(*args,**kwargs)

class ZahlungsbedingungenPanel(QWidget):
    """NEU: Untertab 'Zahlungsbedingungen' – Standard-Skonto für neue
    Rechnungen sowie Standardwerte für Mahnfrist und Mahngebühr. Die
    Werte sind Vorbelegungen und bleiben pro Vorgang änderbar."""

    def __init__(self, app, *, server_mode=False):
        super().__init__()
        self.app = app
        self._server_mode=bool(server_mode)
        self.registry=None;self._serial=0;self._busy=False;self._base=None;self._pending=None;self._loading=False
        s = DEFAULT_TERMS if self._server_mode else load_settings(include_secrets=False)
        outer = QVBoxLayout(self)

        gb_sk = QGroupBox("Skonto (Vorbelegung neuer Rechnungen)")
        fsk = QFormLayout(gb_sk)
        self.cb_skonto = QCheckBox("Bei neuen Rechnungen vorausgewählt")
        self.cb_skonto.setChecked(bool(s.get("skonto_aktiv")))
        self.e_skonto_prozent = QLineEdit(
            f"{float(s.get('skonto_prozent', 2) or 0):g}")
        self.e_skonto_prozent.setFixedWidth(80)
        self.e_skonto_tage = QLineEdit(
            str(int(s.get("skonto_tage", 14) or 14)))
        self.e_skonto_tage.setFixedWidth(80)
        fsk.addRow("", self.cb_skonto)
        fsk.addRow("Skonto (%):", self.e_skonto_prozent)
        fsk.addRow("Zahlbar innerhalb (Tage):", self.e_skonto_tage)
        outer.addWidget(gb_sk)

        gb_m = QGroupBox("Mahnwesen (Vorbelegung je Mahnstufe)")
        fm = QFormLayout(gb_m)
        self.e_mahn_frist = QLineEdit(
            str(int(s.get("mahn_frist_tage", 7) or 7)))
        self.e_mahn_frist.setFixedWidth(80)
        self.e_mahn_gebuehr = QLineEdit(
            f"{float(s.get('mahn_gebuehr', 5) or 0):.2f}")
        self.e_mahn_gebuehr.setFixedWidth(80)
        fm.addRow("Basis – Zahlungsfrist (Tage):", self.e_mahn_frist)
        fm.addRow("Basis – Mahngebühr (EUR):", self.e_mahn_gebuehr)

        # ---- Per-Stufe: Frist + Gebühr für 1./2./3. Mahnung ----
        self.mahn_stufen_felder = {}
        labels = {1: "1. Mahnung (Zahlungserinnerung)",
                  2: "2. Mahnung",
                  3: "3. Mahnung (Letzte Mahnung)"}
        for stufe in (1, 2, 3):
            frist_key = f"mahn_frist_tage_{stufe}"
            geb_key = f"mahn_gebuehr_{stufe}"
            e_frist = QLineEdit(str(int(
                s.get(frist_key, s.get("mahn_frist_tage", 7) or 7))))
            e_frist.setFixedWidth(80)
            geb_basis = float(s.get("mahn_gebuehr", 5) or 0)
            e_geb = QLineEdit(f"{float(s.get(geb_key, geb_basis)):.2f}")
            e_geb.setFixedWidth(80)
            hbox = QHBoxLayout()
            hbox.addWidget(QLabel("Frist (Tage):"))
            hbox.addWidget(e_frist)
            hbox.addWidget(QLabel("Gebühr (EUR):"))
            hbox.addWidget(e_geb)
            holder = QWidget()
            holder.setLayout(hbox)
            fm.addRow(labels[stufe] + ":", holder)
            self.mahn_stufen_felder[stufe] = (e_frist, e_geb)
        outer.addWidget(gb_m)

        row = QHBoxLayout()
        b = QPushButton("Speichern")
        b.clicked.connect(self._speichern)
        self.b_save=b
        row.addWidget(b)
        if self._server_mode:
            self.b_refresh=QPushButton("Aktualisieren");self.b_refresh.setProperty("class","ghost");self.b_refresh.clicked.connect(self.refresh);row.addWidget(self.b_refresh)
            self.b_discard=QPushButton("Verwerfen");self.b_discard.setProperty("class","secondary");self.b_discard.clicked.connect(self.discard);row.addWidget(self.b_discard)
            self.status=QLabel("");self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True)
            row.addWidget(self.status,1)
        row.addStretch()
        outer.addLayout(row)
        from ui.bedienhinweise import als_kurzinfo
        for feld in (self.cb_skonto, self.e_skonto_prozent, self.e_skonto_tage,
                     self.e_mahn_frist, self.e_mahn_gebuehr,
                     *(feld for paar in self.mahn_stufen_felder.values() for feld in paar)):
            als_kurzinfo(feld, "Nur eine Vorbelegung. Der Wert kann pro Vorgang geändert werden.")
        outer.addStretch()
        if self._server_mode:
            for field in self._line_fields():field.textChanged.connect(self._controls)
            self.cb_skonto.toggled.connect(self._controls)
            self.clear_scope()

    def _speichern(self):
        if self._server_mode:return self.save()
        try:
            prozent = float(self.e_skonto_prozent.text()
                            .replace(",", "."))
            tage = int(self.e_skonto_tage.text())
            frist = int(self.e_mahn_frist.text())
            gebuehr = float(self.e_mahn_gebuehr.text()
                            .replace(",", "."))
        except ValueError:
            return QMessageBox.warning(self, "Zahlungsbedingungen",
                                       "Bitte gültige Zahlen eingeben.")
        if not 0 <= prozent <= 100:
            return QMessageBox.warning(self, "Zahlungsbedingungen",
                                       "Skonto: 0–100 % erlaubt.")
        if tage < 1 or frist < 1:
            return QMessageBox.warning(
                self, "Zahlungsbedingungen",
                "Tage müssen mindestens 1 sein.")
        if gebuehr < 0:
            return QMessageBox.warning(self, "Zahlungsbedingungen",
                                       "Mahngebühr darf nicht negativ "
                                       "sein.")
        stufen = {}
        for stufe, (e_frist, e_geb) in self.mahn_stufen_felder.items():
            try:
                s_frist = int(e_frist.text())
                s_geb = float(e_geb.text().replace(",", "."))
            except ValueError:
                return QMessageBox.warning(
                    self, "Zahlungsbedingungen",
                    f"Bitte gültige Werte für die {stufe}. Mahnung "
                    "eingeben.")
            if s_frist < 1 or s_geb < 0:
                return QMessageBox.warning(
                    self, "Zahlungsbedingungen",
                    f"{stufe}. Mahnung: Frist ≥ 1 Tag, Gebühr ≥ 0 EUR.")
            stufen[stufe] = (s_frist, s_geb)
        s = load_settings()
        s.update({"skonto_aktiv": self.cb_skonto.isChecked(),
                  "skonto_prozent": prozent, "skonto_tage": tage,
                  "mahn_frist_tage": frist,
                  "mahn_gebuehr": round(gebuehr, 2)})
        for stufe, (s_frist, s_geb) in stufen.items():
            s[f"mahn_frist_tage_{stufe}"] = s_frist
            s[f"mahn_gebuehr_{stufe}"] = round(s_geb, 2)
        save_settings(s)
        QMessageBox.information(self, "Zahlungsbedingungen",
                                "Standardwerte gespeichert.")

    def _line_fields(self):
        return (self.e_skonto_prozent,self.e_skonto_tage,self.e_mahn_frist,self.e_mahn_gebuehr,*(field for pair in self.mahn_stufen_felder.values() for field in pair))

    def _values(self):
        data={'skonto_aktiv':self.cb_skonto.isChecked(),'skonto_prozent':decimal_text(self.e_skonto_prozent.text()),
              'skonto_tage':day_text(self.e_skonto_tage.text()),'mahn_frist_tage':day_text(self.e_mahn_frist.text()),'mahn_gebuehr':decimal_text(self.e_mahn_gebuehr.text())}
        for stage,(fr,fee) in self.mahn_stufen_felder.items():
            data[f'mahn_frist_tage_{stage}']=day_text(fr.text());data[f'mahn_gebuehr_{stage}']=decimal_text(fee.text())
        return checked_terms(data)

    def active(self):
        r=self.registry
        return bool(self._server_mode and r and self.app.session is r.session and allowed(r.client,r.session))

    def writable(self):
        return bool(self.active() and allowed(self.registry.client,self.registry.session,write=True))

    def dirty(self):
        if not self._base or not self.writable():return False
        try:return self._values()!= (self._base['data'] or DEFAULT_TERMS)
        except ValueError:return True

    def blocking(self):return bool(self._pending or self.dirty())

    def can_refresh(self):return bool(self.active() and not self._busy and not self.app._busy and not self.blocking())
    def can_save(self):return bool(self.writable() and self._base is not None and not self._busy and not self.app._busy and (self._pending or self._base['revision']==0 or self.dirty()))

    def _controls(self,*_):
        if not self._server_mode or self._loading:return
        edit=bool(self.writable() and self._base is not None and not self._busy and not self._pending)
        self.cb_skonto.setEnabled(edit)
        for field in self._line_fields():field.setEnabled(edit)
        self.b_save.setEnabled(self.can_save())
        self.b_save.setText("Speichern erneut" if self._pending else "Speichern")
        self.b_refresh.setEnabled(self.can_refresh());self.b_discard.setEnabled(edit and self.dirty())

    def clear_scope(self):
        if not self._server_mode:return
        self._serial+=1;self.registry=None;self._base=None;self._pending=None;self._busy=False;self._loading=True
        self.cb_skonto.setChecked(False)
        for field in self._line_fields():field.clear()
        self._loading=False;self.status.clear();self._controls()

    def bind(self,client,session):
        self.clear_scope()
        if allowed(client,session):self.registry=PaymentTermsClient(client,session)
        self._controls()

    def _matches(self,r,serial):return self.registry is r and self._serial==serial and self.active()

    def _apply(self,data):
        self._base=data;values=data['data'] or DEFAULT_TERMS
        self._loading=True
        self.cb_skonto.setChecked(values['skonto_aktiv'])
        self.e_skonto_prozent.setText(str(values['skonto_prozent']));self.e_skonto_tage.setText(str(values['skonto_tage']))
        self.e_mahn_frist.setText(str(values['mahn_frist_tage']));self.e_mahn_gebuehr.setText(str(values['mahn_gebuehr']))
        for stage,(fr,fee) in self.mahn_stufen_felder.items():
            fr.setText(str(values[f'mahn_frist_tage_{stage}']));fee.setText(str(values[f'mahn_gebuehr_{stage}']))
        self._loading=False
        if data['revision']==0:self.status.setText("Noch nicht zentral gespeichert (ursprüngliche Vorschlagswerte).")
        else:self.status.setText(f"Revision {data['revision']} · Definition gespeichert (noch nicht automatisch angewendet)")
        tooltip="Zentrale Definition; automatische Anwendung in zentralen Rechnungs-/Mahnabläufen noch nicht angebunden. Keine Zahlung oder Mahngebühr wird hier ausgelöst."
        if data['updated_at']:tooltip += " Gespeichert: "+datetime.fromisoformat(data['updated_at']).astimezone().strftime('%d.%m.%Y %H:%M')
        self.status.setToolTip(tooltip)
        self._controls()

    def discard(self):
        if self.writable() and self._base is not None and not self._busy and not self._pending:self._apply(self._base)

    def showEvent(self,event):
        super().showEvent(event)
        if self._server_mode and self.can_refresh():QTimer.singleShot(0,self,self.refresh)

    def refresh(self):
        if not self.can_refresh():return
        r=self.registry;serial=self._serial;self._busy=True;self.status.setText("Zahlungskonditionen werden geladen …");self._controls()
        def done(data):
            if not self._matches(r,serial):return
            self._busy=False;self._apply(data)
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False;self._base=None;self.status.setText("Zentrale Zahlungskonditionen konnten nicht geladen werden: "+str(error));self._controls()
        self.app._submit(r.read,done,on_error=failed,foreground=False)

    def save(self):
        if not self.can_save():return
        r=self.registry;serial=self._serial
        if not self._pending:
            try:values=self._values()
            except ValueError as exc:
                self.status.setText(str(exc));return
            self._pending=(self._base['revision'],values,str(uuid4()))
        payload=self._pending;self._busy=True;self.status.setText("Zahlungskonditionen werden gespeichert …");self._controls()
        def done(data):
            if not self._matches(r,serial):return
            self._busy=False;self._pending=None;self._apply(data)
        def failed(error):
            if not self._matches(r,serial):return
            self._busy=False
            if not getattr(error,'uncertain',False):self._pending=None
            self.status.setText("Speicherung nicht bestätigt. Nur exakt dieselbe Änderung kann wiederholt werden." if self._pending else str(error));self._controls()
        self.app._submit(lambda:r.save(*payload),done,on_error=failed)
