"""Deklarative Befehle und Seitenschlüssel der Kassenverwaltung."""
KV_SEITEN = {name: "Kassenverwaltung · " + name for name in (
    "Kasse & Abschluss", "Sammelgruppen", "Kartenterminals", "Wechselgeld-Profile",
    "Kassenbuch & Exporte", "Shortcuts",
)}


def kassenverwaltung_abschnitt(titel):
    titel = " ".join(str(titel or "").replace("&", " ").split())
    return next((key for name, key in KV_SEITEN.items()
                 if " ".join(name.replace("&", " ").split()) == titel), None)


# Gruppentitel, stabile Kennung (kv. vorangestellt), Anzeige, SVG-Symbol,
# benötigtes Recht; der Zugriff auf die Kassenverwaltung kommt immer hinzu.
BEFEHLE = {
    "Kasse & Abschluss": (
        ("Kasse", "oeffnen", "Kasse öffnen", "plus", "akt_kv_oeffnen"),
        ("Kasse", "einlage", "Einlage", "box_in", "akt_kv_bewegung"),
        ("Kasse", "entnahme", "Entnahme", "box_out", "akt_kv_bewegung"),
        ("Kasse", "zbericht", "Kassenabschluss", "lock", "akt_kasse_abschluss"),
        ("Z-Berichte", "abschluss_refresh", "Aktualisieren", "refresh", None),
        ("Z-Berichte", "abschluss_drucken", "Drucken", "print", "akt_kv_export"),
        ("Z-Berichte", "abschluss_bondruck", "Bon drucken", "print", "akt_kv_export"),
        ("Z-Berichte", "abschluss_pdf", "PDF exportieren", "export_box", "akt_kv_export"),
        ("Z-Berichte", "abschluss_xlsx", "Excel exportieren", "export_box", "akt_kv_export"),
    ),
    "Sammelgruppen": (
        ("Gruppen", "gruppe_anlegen", "Neue Gruppe", "plus", "akt_kv_gruppen"),
        ("Gruppen", "gruppe_aendern", "Kunde/Zahlung ändern", "edit", "akt_kv_gruppen"),
        ("Gruppen", "gruppe_abrechnen", "Abrechnen", "euro", "akt_kv_gruppen"),
        ("Gruppen", "gruppe_loeschen", "Löschen", "trash", "akt_kv_gruppen"),
        ("Ansicht", "gruppen_refresh", "Aktualisieren", "refresh", None),
    ),
    "Kartenterminals": (
        ("Terminal", "terminal_toggle", "Verbinden/Trennen", "swap", "akt_kv_terminals"),
        ("Terminal", "terminal_log", "Transaktionslog", "history", "akt_kv_terminals"),
        ("Terminal", "terminal_refresh", "Aktualisieren", "refresh", None),
        ("Abgleich", "terminal_abgleich", "Offene Zahlungen prüfen", "list", "akt_kv_terminals"),
        ("Abgleich", "terminal_online", "SumUp-Checkout prüfen", "card", "akt_kv_terminals"),
    ),
    "Wechselgeld-Profile": (
        ("Profile", "profil_neu", "Neues Profil", "plus", "akt_kv_profile"),
        ("Profile", "profil_speichern", "Speichern", "save", "akt_kv_profile"),
        ("Profile", "profil_loeschen", "Löschen", "trash", "akt_kv_profile"),
        ("Profile", "profil_waehlen", "Profil wählen", "list", None),
        ("Ansicht", "profil_refresh", "Aktualisieren", "refresh", None),
    ),
    "Kassenbuch & Exporte": (
        ("Prüfung", "kb_verify", "Integrität prüfen", "check", "akt_kv_export"),
        ("Prüfung", "kb_ausgaben", "Offene Ausgaben", "list", "akt_kv_export"),
        ("Prüfung", "kb_klaeren", "Ausgabe klären", "check", "akt_kv_export"),
        ("Ansicht", "kb_refresh", "Aktualisieren", "refresh", None),
        ("Export", "kb_xlsx", "Excel exportieren", "export_box", "akt_kv_export"),
        ("Export", "kb_csv", "CSV exportieren", "export_box", "akt_kv_export"),
        ("Export", "kb_dsfinvk", "DSFinV-K-Export", "export_box", "akt_kv_export"),
    ),
    "Shortcuts": (
        ("Profile", "shortcut_neu", "Neues Profil", "plus", "akt_kv_profile"),
        ("Profile", "shortcut_speichern", "Speichern und aktivieren", "save", "akt_kv_profile"),
        ("Profile", "shortcut_loeschen", "Löschen", "trash", "akt_kv_profile"),
        ("Profile", "shortcut_waehlen", "Profil wählen", "list", None),
        ("Ansicht", "shortcuts_refresh", "Aktualisieren", "refresh", None),
    ),
}


OPTIONALE_PROFILBEFEHLE = {"profil_refresh", "shortcuts_refresh"}


def kv_ribbon_gruppen():
    result = {}
    for seite, definitionen in BEFEHLE.items():
        gruppen = {}
        for gruppe, key, label, icon, _recht in definitionen:
            ident = "kv." + key
            gruppen.setdefault(gruppe, []).append({
                "key": ident, "label": label, "icon": icon, "size": "small",
                "enabled_key": ident + "_aktiv",
                **({"hidden": True} if key in OPTIONALE_PROFILBEFEHLE else {}),
                **({"menu_key": ident + ".menue"} if key in ("profil_waehlen", "shortcut_waehlen") else {}),
            })
        result[KV_SEITEN[seite]] = [{"titel": gruppe, "aktionen": aktionen}
                                    for gruppe, aktionen in gruppen.items()]
    return result


def _profil_waehlen(panel):
    from PySide6.QtWidgets import QInputDialog

    combo = panel.combo
    if not combo.count():
        return
    texte = [combo.itemText(index) for index in range(combo.count())]
    auswahl, ok = QInputDialog.getItem(panel, "Profil wählen", "Profil:", texte,
                                    max(0, combo.currentIndex()), False)
    if ok:
        index = combo.findText(auswahl)
        if index >= 0:
            combo.setCurrentIndex(index)


def _profil_menue(menu, panel, erlaubt):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QActionGroup

    if not erlaubt():
        return
    combo = panel.combo
    gruppe = QActionGroup(menu)
    gruppe.setExclusive(True)
    for index in range(combo.count()):
        text = combo.itemText(index)
        punkt = menu.addAction(text.replace("&", "&&"))
        punkt.setCheckable(True)
        punkt.setChecked(index == combo.currentIndex())
        punkt.setEnabled(bool(combo.model().flags(combo.model().index(index, combo.modelColumn()))
                              & Qt.ItemFlag.ItemIsEnabled))
        gruppe.addAction(punkt)

        def waehlen(_checked=False, nr=index, name=text):
            if erlaubt() and combo.itemText(nr) == name:
                combo.setCurrentIndex(nr)
        punkt.triggered.connect(waehlen)


def registriere_kassenverwaltung(app, aktionen, bind):
    kv = getattr(app, "kassenverwaltung_tab", None)
    if kv is None:
        return
    ap, gp, tp = kv.abschluss_panel, kv.gruppen_panel, kv.terminals_panel
    pp, kp, sp = kv.profile_panel, kv.kassenbuch_panel, kv.shortcuts_panel
    ja = lambda: True
    gewaehlt = lambda panel: bool(panel.tree.selectedItems())
    profil = lambda panel: bool(panel.combo.currentText().strip())
    offen = lambda: bool(ap._state().get("offen"))
    bargeld = lambda: offen() and not ap._state().get("card_only")
    definitionen = {
        "oeffnen": (ap._oeffnen_aus_toolbar, lambda: not offen()),
        "einlage": (lambda: ap._bewegung("Einlage"), bargeld),
        "entnahme": (lambda: ap._bewegung("Entnahme"), bargeld),
        "zbericht": (ap.kassenabschluss, offen),
        "abschluss_refresh": (ap.refresh, ja),
        "abschluss_drucken": (lambda: ap._bericht_drucken(), ap._bericht_druckbar),
        "abschluss_bondruck": (lambda: ap._bericht_drucken(bon=True), ap._bericht_druckbar),
        "abschluss_pdf": (lambda: ap._export("pdf"), lambda: ap.tree.topLevelItemCount() > 0),
        "abschluss_xlsx": (lambda: ap._export("xlsx"), lambda: ap.tree.topLevelItemCount() > 0),
        "gruppe_anlegen": (gp._neu, ja),
        "gruppe_aendern": (gp._aendern, lambda: gewaehlt(gp)),
        "gruppe_abrechnen": (gp._abrechnen, lambda: gewaehlt(gp)),
        "gruppe_loeschen": (gp._loeschen, lambda: gewaehlt(gp)),
        "gruppen_refresh": (gp.refresh, ja),
        "terminal_toggle": (tp._toggle, lambda: gewaehlt(tp)),
        "terminal_log": (tp._log, lambda: gewaehlt(tp)),
        "terminal_refresh": (tp.refresh, ja),
        "terminal_abgleich": (tp._offene_kartenzahlungen, ja),
        "terminal_online": (tp._sumup_abgleich_anfragen, ja),
        "profil_waehlen": (lambda: _profil_waehlen(pp), lambda: pp.combo.count() > 0),
        "profil_neu": (pp._neu, ja),
        "profil_speichern": (pp._speichern, pp.speicherbar),
        "profil_loeschen": (pp._loeschen, lambda: profil(pp)),
        "profil_refresh": (pp.refresh, ja),
        "kb_verify": (kp._verify, ja),
        "kb_ausgaben": (kp._ausgabestatus, ja),
        "kb_klaeren": (kp._ausgabe_pruefen, ja),
        "kb_refresh": (kp.refresh, ja),
        "kb_xlsx": (lambda: kp._export("xlsx"), ja),
        "kb_csv": (lambda: kp._export("csv"), ja),
        "kb_dsfinvk": (kp._export_dsfinvk, ja),
        "shortcut_waehlen": (lambda: _profil_waehlen(sp), lambda: sp.combo.count() > 0),
        "shortcut_neu": (sp._neu, ja),
        "shortcut_speichern": (sp._speichern, lambda: profil(sp)),
        "shortcut_loeschen": (sp._loeschen, lambda: profil(sp) and sp.combo.currentText() != "Standard"),
        "shortcuts_refresh": (sp.refresh, ja),
    }

    def erlaubt(recht):
        session = getattr(app, "session", None)
        return session is None or (session.darf("tab_kassenverwaltung")
                                   and (recht is None or session.darf(recht)))

    def aktiv(recht, praedikat):
        return erlaubt(recht) and bool(praedikat())

    for befehle in BEFEHLE.values():
        for _gruppe, key, _label, _icon, recht in befehle:
            ident = "kv." + key
            methode, praedikat = definitionen[key]
            aktionen[ident + "_aktiv"] = lambda r=recht, p=praedikat: aktiv(r, p)
            def ausfuehren(_checked=False, m=methode, r=recht, p=praedikat):
                if aktiv(r, p):
                    return m()
            if erlaubt(recht):
                bind(ident, ausfuehren)
                if key in ("profil_waehlen", "shortcut_waehlen"):
                    panel = pp if key == "profil_waehlen" else sp
                    aktionen[ident + ".menue"] = lambda menu, p=panel: _profil_menue(
                        menu, p, lambda: erlaubt(None))
