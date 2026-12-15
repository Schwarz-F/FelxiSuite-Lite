"""DATEV-Abrechnungsposten: Aus der Lauf-Abrechnung die Postenzeilen des
DATEV-Formates LOGN16 ableiten (Muster: offizielle DATEV-Beispielabrechnung
'Abrechnung der Brutto/Netto-Bezüge').

Postenzeile (dict):
    lnr     DATEV-Lohnart (3-stellig: 001 Festbezug, 027 Sachbezug …)
    titel   Bezeichnung
    einheit 1=Stunden, 2=Tage, 3=EUR (Km/Stück), sonst leer
    menge   Menge (2 Nachkommastellen)
    faktor  Faktor (z. B. Zuschlags-Faktor 25 %)
    st      St-Flag: L=Laufender Bezug, F=Frei, P=Pauschal steuer (Sonstiger
            Bezug bleibt ohne St-Flag und wird über SS umgesetzt)
    sv      SV-Flag: L=Laufender, F=Frei, Z=SV-frei beitragsfrei (Z = Bestand-
            teil des Gesamt-Bruttos), SS=Beitragssatz zus. KV (Sonst. Bezug)
    gb      GB-Flag: J=Bestandteil des Gesamt-Bruttos
    betrag  Betrag in EUR
    sonstiger_bezug True -> sonstiger Bezug nach §38b (PAP sonstb, faellt
             nicht in das laufende Steuer-/SV-Brutto). Pauschalbesteuerung
             nach §40 (St=P) ist davon unabh\u00e4ngig und wird ueber die
             St-Kennung abgebildet.

Lohnart-Konventionen: DATEV-Standardlohnarten wie im Vordruck
'Muster Auswertungen Lohn und Gehalt' / LOGN16:
    2000  Gehalt, laufende Grundverg\u00fctung (St L, SV L, GB J)
    2410  Privatfahrten (St L, SV L)
    2420  Fahrten Wohnung/Arbeit (St L, SV L)
    2440  Fahrten Wohnung/Arbeit, p. St. (St P, SV F)
    024   Zuschläge (mit Faktor, steuer-/sv-frei, GB J)
    027   Sachbezug / geldwerter Vorteil (steuer-/sv-pflichtig)
    028   Sonstiger steuer-/sv-freier Bezug
    029   Sonstiger Bezug mit pauschaler Lohnsteuer
    9020  Netto-Abzug (Vorschl\u00e4ge, Firmenwagen/Privatnutzung)
    9850  AG-Anteil freiw. Krankenversicherung
    9851  Gesamtbeitrag freiw. Krankenversicherung
    9856  AG-Anteil Pflegeversicherung b. freiw. KV
    9857  Gesamtbeitrag Pflegeversicherung b. freiw. KV
"""
import calendar
import re
from datetime import date

from core.payroll import entgeltarten as _arten
from core.payroll import zuschlaege as _zuschlaege

_MONATE = ("", "Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
           "August", "September", "Oktober", "November", "Dezember")

# ------------------------------------------------------------------
# DATEV-Standardlohnarten (Katalog 'Lohn und Gehalt').
#
# In DATEV wird die Lohnart nach ihrer Bezeichnung gefuehrt, deshalb
# wird hier ueber die Bezeichnung des Postens zugeordnet - genau wie
# im Muster 'Abrechnung der Brutto/Netto-Bezüge' (LOGN16), dessen
# Fahrten-Posten 2410/2420/2440 unterschiedlich laufen, obwohl sie
# dieselbe Entgeltart haben.
#
# Reihenfolge = speziellste Bedingung zuerst. Suchbegriffe werden auf
# dem normalisierten Kleinschreibungs-Text geprueft (ohne Satz- und
# Leerzeichen), z. B. 'Fahrten Wohnung/Arbeit, p. St.' ->
# 'fahrtenwohnungarbeitpst'.
# ------------------------------------------------------------------
_LNR_BRUTTO = (
    # (Suchbegriffe, Lohnart, St, SV, sonstiger Bezug nach §38b)
    (("privatfahrten",), "2410", "L", "L", False),
    (("wohnungarbeitpst",), "2440", "P", "F", False),
    (("wohnungarbeit",), "2420", "L", "L", False),
)

_LNR_NETTO = (
    (("agant", "pflegev"), "9856"),
    (("gesamt", "pflegev"), "9857"),
    (("agant", "krankenvers"), "9850"),
    (("gesamt", "krankenvers"), "9851"),
    (("privatnutzung",), "9020"),
    (("firmenwagen",), "9020"),
)
_LNR_NETTO_FALLBACK = "9020"


def _norm(s):
    """Bezeichnung normalisieren: kleinschriftlich, nur Buchstaben/Ziffern."""
    return re.sub(r"[^a-z0-9\u00e4\u00f6\u00fc\u00df]", "",
                  str(s or "").lower())


def _lnr_brutto(titel):
    """DATEV-Lohnart + St/SV/GB-Kennungen fuer einen Bruttoposten."""
    n = _norm(titel)
    for such, lnr, st, sv, sonstig in _LNR_BRUTTO:
        if n and all(b in n for b in such):
            return lnr, st, sv, sonstig
    return None


def _lnr_netto(titel):
    """DATEV-Netto-Lohnart fuer einen Netto-Bezug/-Abzug."""
    n = _norm(titel)
    for such, lnr in _LNR_NETTO:
        if n and all(b in n for b in such):
            return lnr
    return _LNR_NETTO_FALLBACK


def _konfession(konf):
    """Konfessionskuerzel wie auf dem Vordruck: ev / rk / st (ohne Punkt)."""
    k = str(konf or "").strip().lower()
    if k.startswith(("rk", "ka", "r\u00f6m", "roem")):
        return "rk"
    if k.startswith(("ev", "evang")):
        return "ev"
    if k.startswith(("st", "freikirch")):
        return "st"
    return ""


def _r2(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _datum_kurz(iso):
    s = str(iso or "")[:10]
    try:
        d = date.fromisoformat(s)
        return f"{d.day:02d}.{d.month:02d}.{d.year}"
    except ValueError:
        return s


def _faktor_text(v):
    """Lohnsteuer-Faktor (Steuerklasse IV mit Faktor) als Vordrucktext.

    Das Formular speichert den Faktor numerisch (QDoubleSpinBox), der
    Vordruck erwartet deutsche Schreibweise ohne Nullen ('0,7') und
    leer, wenn kein Faktor gefuehrt wird."""
    if v in (None, ""):
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if not f:
        return ""
    s = f"{f:.3f}".rstrip("0").rstrip(".")
    return s.replace(".", ",") if s else ""


def _betrag_text(v):
    """Freibetrag als Vordrucktext (deutsch, ohne erzwungene Nachkommastellen:
    840 -> '840', 70,5 -> '70,5'). 0 bleibt leer wie im Muster."""
    if not _r2(v):
        return ""
    s = f"{abs(float(v)):.2f}".replace(",", "\u00a7").replace(".", ",") \
        .replace("\u00a7", ".")
    return s.rstrip("0").rstrip(",")


def _stamm(m, key):
    """Stammdatenwert mit Default aus ``MITARBEITER_STANDARD``.

    ``load_mitarbeiter`` liefert die Rohdaten aus der Ablage, ohne die
    Standards einzutragen — fuer die Kopffelder des Vordrucks werden sie
    hier trotzdem gesetzt, damit z. B. der Personengruppenschluessel
    nicht leer bleibt."""
    wert = m.get(key)
    if wert not in (None, ""):
        return str(wert).strip()
    try:
        from core.payroll.daten import MITARBEITER_STANDARD
        return str(MITARBEITER_STANDARD.get(key, "")).strip()
    except Exception:
        return ""


def _wert_feld(a, m, key, default=""):
    """Wert eines Kopf-/Entgeltbescheinigungs-Feldes: zuerst aus der
    Abrechnung, sonst aus den Stammdaten, sonst der Default.

    Ein bewusst geleertes Feld (leerer String) bleibt leer — nur ein
    **fehlender** Key faellt auf die naechste Quelle zurueck."""
    for quelle in (a, m):
        if isinstance(quelle, dict) and quelle.get(key) is not None:
            return quelle.get(key)
    return default


def _kvz_prozent(m, jahr_params):
    """Zusatzbeitragssatz des Mitarbeiters in Prozent (SS-Flag, 1 Stelle)."""
    try:
        from core.payroll import parameter as _param
        from core.payroll import daten as _daten
        eigen = _daten.kv_zusatzbeitrag(m)
        if eigen is not None:
            return eigen
        return float(_param.wert(jahr_params or {},
                                 "beitragssaetze.kv_zusatz_durchschnitt", 2.9))
    except Exception:
        return 0.0


def _kv_prozent_gesamt(m, jahr_params):
    """Krankenkassen-Prozentsatz (Grund- + Zusatzbeitrag) fuer das Feld
    'KK %' des Vordrucks - dort steht der tatsaechlich angewandte Satz
    (z. B. 17,05), nicht nur der Zusatzbeitrag."""
    try:
        from core.payroll import parameter as _param
        p = jahr_params or {}
        grund = float(_param.wert(p, "beitragssaetze.kv_allgemein", 14.6))
        if int(m.get("kv_ermaessigt") or 0) == 1:
            grund = float(_param.wert(p, "beitragssaetze.kv_ermaessigt", 14.0))
        return round(grund + _kvz_prozent(m, jahr_params), 2)
    except Exception:
        return _kvz_prozent(m, jahr_params)


def _pv_marker(m):
    """PV-Kennung der Sozialversicherungs-Spalte (Vordruck-Spalte
    'PV-Beitrag'): 1-5 = Anzahl der Kinder unter 25, 'E' = Elterneigenschaft
    nachgewiesen (ohne Anzahl), leer wenn kein Zuschlag entfaellt.

    Ein im Formular abgelegtes ``pv_marker`` schlaegt die Ableitung vor —
    auch der bewusst leere String (None dagegen = 'automatisch')."""
    if m.get("pv_marker") is not None:
        return str(m.get("pv_marker")).strip()
    pva = _r2(m.get("pva"))
    if 1 <= pva <= 5:
        return str(int(pva))
    pvz = m.get("pvz")
    if pvz is not None and int(pvz or 0) == 0:
        return "E"
    return ""


def _ziffern_ohne_komma(v, nk=2):
    """Zahl als reine Zifferngruppe; der Vordruck trennt mit einem
    2,4-pt-Strich statt mit Komma ('1705' + Tick = 17,05)."""
    try:
        f = abs(float(v or 0))
    except (TypeError, ValueError):
        return str(v or "")
    s = f"{f:,.{nk}f}".replace(",", "\u00a7").replace(".", ",") \
        .replace("\u00a7", ".")
    return s.replace(",", "")


def datev_zeilen(a, m, jahr_params=None):
    """Lauf-Abrechnung -> (Brutto-Zeilen, Netto-Zeilen) mit St/SV/GB-Flags."""
    jahr_params = jahr_params or {}
    arten = {e["key"]: e for e in _arten.zusammenfuehren([])}
    zeilen = []

    lohnart = str(a.get("lohnart") or m.get("lohnart") or "Stundenlohn")
    satz = _r2(m.get("satz"))
    ist = _r2(a.get("ist_stunden"))

    # ---- Grundvergütung (DATEV 2000 Gehalt, laufend) ----
    for p in a.get("positionen", []):
        art = p.get("art") or ""
        betrag = _r2(p.get("betrag"))
        titel_pos = str(p.get("bezeichnung") or "").strip()
        if art in ("stundenlohn", "grundgehalt"):
            laufend = lohnart == "Monatsgehalt"
            zeilen.append({
                "lnr": "2000",
                "titel": titel_pos or ("Festbezug Lohn/Gehalt" if laufend
                                       else "Zeitlohn"),
                "einheit": "" if laufend else "1",
                "menge": "" if laufend else round(ist, 2),
                "faktor": "" if laufend else f"{satz:.2f}",
                "st": "L", "sv": "L", "gb": "J", "betrag": betrag,
                "sonstiger_bezug": False})
            continue
        if art == "zuschlaege":
            stunden = p.get("stunden") or {}
            nacht = _r2(stunden.get("nacht"))
            samstag = _r2(stunden.get("samstag"))
            so_ft = (_r2(stunden.get("sonntag"))
                     + _r2(stunden.get("feiertag")))
            ges = nacht + samstag + so_ft
            betr_art = _zuschlaege.verteile(betrag, stunden, jahr_params)

            # (Titel, St, SV) -> [Betrag, Stunden]; Zeilen mit gleicher
            # Kennung (z. B. Sonntag + Feiertag) werden zusammengefasst.
            gruppen = {}

            def _eintragen(titel, st, sv, wert, std):
                alt = gruppen.get((titel, st, sv), [0.0, 0.0])
                gruppen[(titel, st, sv)] = [round(alt[0] + wert, 2),
                                            round(alt[1] + std, 2)]

            def _zerlegen(art, titel, std):
                """Zuschlagsart in st/sv-homogene Zeilen aufteilen.

                'F' nur wenn der ganze Teilbetrag steuerfrei (§ 3b EStG)
                beziehungsweise beitragsfrei (SvEV § 1 Abs. 1 Nr. 1) ist.
                Ist nur ein Teil frei (Grundlohn über 25,00 EUR/Std oder
                Zuschlag über dem § 3b-Höchstsatz), wird die Zeile
                gespaltet – nur so addieren sich Steuer- und SV-Brutto der
                Zeilen exakt zu brutto_st bzw. brutto_sv aus lauf.py.
                """
                wert = float(betr_art.get(art, 0.0))
                if wert <= 0:
                    return
                teil = {art: wert}
                st_f = round(_zuschlaege.steuerfreier_betrag(
                    teil, jahr_params), 2)
                sv_f = round(_zuschlaege.beitragsfreier_betrag(teil, satz), 2)
                beide = round(min(st_f, sv_f), 2)
                nur_st = round(st_f - beide, 2)
                nur_sv = round(sv_f - beide, 2)
                rest = round(wert - max(st_f, sv_f), 2)
                if beide > 0:
                    _eintragen(titel, "F", "F", beide, std)
                if nur_st > 0:
                    _eintragen(titel, "F", "L", nur_st, std)
                if nur_sv > 0:
                    _eintragen(titel, "L", "F", nur_sv, std)
                if rest > 0:
                    _eintragen(titel, "L", "L", rest, std)

            if ges:
                _zerlegen("nacht", "Zuschläge Nachtarb. §6 (25 %)", nacht)
                _zerlegen("sonntag", "Zuschläge So/FT (50 %)",
                          _r2(stunden.get("sonntag")))
                _zerlegen("feiertag", "Zuschläge So/FT (50 %)",
                          _r2(stunden.get("feiertag")))
                _zerlegen("samstag", "Zuschläge Samstag (25 %)", samstag)
            else:
                _eintragen("Zuschläge (Sam/So/FT/Nacht)", "L", "L",
                           betrag, 0.0)

            for (titel, st, sv), (wert, std) in gruppen.items():
                faktor = ""
                if std and satz:
                    # Faktor so gewählt, dass menge x faktor x Satz dem
                    # Zeilenbetrag entspricht (Mischsätze exakt abbilden)
                    faktor = f"{round(100.0 * wert / (std * satz), 2):g}"
                zeilen.append({
                    "lnr": "024", "titel": titel,
                    "einheit": "1" if std else "",
                    "menge": round(std, 2) if std else "",
                    "faktor": faktor,
                    "st": st, "sv": sv, "gb": "J",
                    "betrag": round(wert, 2),
                    "sonstiger_bezug": False})
            continue
        # ---- uebrige Bruttoposten ueber die Entgeltarten abbilden ----
        key = art if art in arten else (
            "steuerfrei" if art == "steuerfrei" else "bonus")
        art_cfg = dict(arten.get(key) or {})
        art_cfg.setdefault("key", key)
        sonstiger = bool(p.get("sonstiger_bezug")) or \
            not art_cfg.get("laufend", True)
        steuerfrei = not art_cfg.get("steuerpflichtig", True)
        svfrei = not art_cfg.get("sv_pflichtig", True)
        if key == "sachbezug":
            lnr = "027"
        elif key == "steuerfrei":
            lnr = "028"
        elif sonstiger:
            lnr = "029"
        else:
            lnr = "2000"
        st_flag = "F" if steuerfrei else ("P" if sonstiger else "L")
        if svfrei:
            sv_flag = "F" if steuerfrei else "Z"
        else:
            sv_flag = "SS" if sonstiger else "L"
        # Aus der Bezeichnung eine DATEV-Standardlohnart ableiten (2410/…)
        treffer = _lnr_brutto(titel_pos)
        if treffer:
            lnr, lnr_st, lnr_sv, lnr_sonstig = treffer
            if p.get("sonstiger_bezug"):        # explizit als §38b markiert
                st_flag, sv_flag, sonstiger = "P", "SS", True
            else:
                st_flag, sv_flag, sonstiger = lnr_st, lnr_sv, lnr_sonstig
        zeilen.append({
            "lnr": lnr,
            "titel": titel_pos or art_cfg.get("bezeichnung", key),
            "einheit": "", "menge": "", "faktor": "",
            "st": st_flag, "sv": sv_flag, "gb": "J", "betrag": betrag,
            "sonstiger_bezug": sonstiger})

    # ---- Netto-Bezuege / Netto-Abzuege (DATEV 9020/9850…) ----
    netto_zeilen = []
    for ab in a.get("abzuege", []):
        key = ab.get("art") if ab.get("art") in arten else "abzug_sonst"
        art_cfg = dict(arten.get(key) or {})
        art_cfg.setdefault("key", key)
        titel_ab = str(ab.get("bezeichnung") or "").strip()
        netto_zeilen.append({
            "lnr": _lnr_netto(titel_ab),
            "art": key,
            "titel": titel_ab or art_cfg.get("bezeichnung", "Abzug"),
            "betrag": _r2(ab.get("betrag"))})
    return zeilen, netto_zeilen


def datev_lauf_fuer(a, m=None, jahr_params=None):
    """Vollständiges DATEV-Feldmodell einer Abrechnung für den PDF-Druck
    (alle Felder des LOGN16-Formulars)."""
    m = m or {}
    jahr_params = jahr_params or {}
    jahr = int(a.get("jahr") or 0)
    monat = int(a.get("monat_nr") or 0)
    sv = a.get("sv") or {}

    brutto_zeilen, netto_zeilen = datev_zeilen(a, m, jahr_params)
    sonstb = round(sum(z["betrag"] for z in brutto_zeilen
                       if z.get("sonstiger_bezug")), 2)
    gesamt_brutto = round(sum(z["betrag"] for z in brutto_zeilen
                              if z["gb"] == "J"), 2)
    # Steuer-Brutto = laufend steuerpflichtiges Brutto: pauschal
    # besteuerte (St=P, §40), sonstige (§38b) und steuerfreie (St=F)
    # Posten gehoeren nicht hinein - so wie im DATEV-Muster
    # (5.973,80 Gesamt-Brutto, davon 147,00 pauschal -> 5.826,80).
    steuer_brutto = round(sum(z["betrag"] for z in brutto_zeilen
                              if z["gb"] == "J" and z["st"] == "L"
                              and not z.get("sonstiger_bezug")), 2)
    st_status = "L" if sonstb == 0 else ("P" if steuer_brutto == 0 else "M")
    sv_brutto = round(sum(z["betrag"] for z in brutto_zeilen
                          if z["sv"] == "L"), 2)
    sv_sonder = round(sum(z["betrag"] for z in brutto_zeilen
                          if z["sv"] in ("Z", "SS")), 2)
    sv_status = ("L" if sv_sonder == 0
                 else ("Z" if sv_brutto == 0 else "M"))

    # Steuer- und Sozialversicherungs-Tage: Kalendertage des
    # Abrechnungsmonats (Muster: 30), ueber 'tage' ueberschreibbar.
    tage = _r2(a.get("tage"))
    if not tage and 1 <= monat <= 12 and jahr > 0:
        tage = calendar.monthrange(jahr, monat)[1]
    tage = int(tage) if tage else ""

    lohnart_key = ("Monatsgehalt" if a.get("lohnart") == "Monatsgehalt"
                   else "Zeitlohn")
    kvz = _kv_prozent_gesamt(m, jahr_params)
    urlaub_genommen = _r2(a.get("urlaubstage"))
    urlaub_anspruch = _r2(m.get("urlaubsanspruch"))
    # 'VJ Url. ueb.' = Vorjahres-Resturlaub (Vortrag), nicht Vorjahres-
    # ueberstunden: zuerst die Abrechnung, dann der Altname in alten
    # Ablagen, dann der Stammdatenwert des Mitarbeiters.
    vj = _wert_feld(a, m, "vj_urlaub_uebertrag", None)
    if vj is None:
        vj = a.get("ueberstunden_vj")
    if vj is None:
        vj = m.get("urlaubsuebertrag_vj")
    vj_url = _r2(vj)

    kopf = {
        "personalnr": str(a.get("persnr") or m.get("persnr") or ""),
        "geburtsdatum": _datum_kurz(m.get("geburtsdatum")),
        "stkl": str(m.get("steuerklasse") or ""),
        "faktor": _faktor_text(m.get("steuerfaktor")),
        "kifrbtr": "1" if _r2(m.get("kinderfreibetraege")) else "",
        "konfession": _konfession(m.get("kirchensteuer")),
        # ELStAM-Freibetrag wird als Jahresbetrag gefuehrt; der Vordruck
        # zeigt daneben den Monatsbetrag (Jahr / 12).
        "freibetrag_jahr": _betrag_text(_r2(m.get("elstam_freibetrag"))),
        "freibetrag_mtl": _betrag_text(_r2(m.get("elstam_freibetrag")) / 12.0),
        "dba": "1" if m.get("dba") else "",
        "midijob": "1" if (sv.get("modus") == "midijob") else "",
        "st_tn": tage,
        "sv_nr": m.get("sv_nr") or "",
        "krankenkasse": m.get("krankenkasse") or "",
        "kk_prozent": _ziffern_ohne_komma(kvz) if kvz else "",
        # Personengruppen-/Beitragsgruppenschluessel: zuerst der explizite
        # Vordruck-Key (Altbestand/Tests), sonst die Stammdaten
        # 'personengruppe'/'beitragsgruppe' samt Standardwert.
        "pgers": (str(m.get("pgrs")).strip()
                  if m.get("pgrs") not in (None, "")
                  else _stamm(m, "personengruppe")),
        "bgrs": (str(m.get("bgrs")).strip()
                 if m.get("bgrs") not in (None, "")
                 else _stamm(m, "beitragsgruppe")),
        # Umlage-Kennung der Spalte 'Um.': Abrechnung, dann Mitarbeiter,
        # sonst der Stammdaten-Default '1'.
        "uml": str(_wert_feld(a, m, "uml", "1")).strip(),
        "sv_tg": tage,
        # PV-Kennung der SV-Spalte: Anzahl der Kinder (1-5) oder 'E'
        # (Elterneigenschaft nachgewiesen, ohne Anzahl) – Vordruck 'E'.
        "pv_marker": _pv_marker(m),
        "eintritt": _datum_kurz(m.get("eintritt")),
        "austritt": _datum_kurz(m.get("austritt")),
        "steuer_id": str(m.get("steuer_id") or ""),
        "mfb": str(m.get("mfb") or ""),
    }

    zeiten = {
        "vj_url_ub": vj_url,
        "url_anspr": urlaub_anspruch,
        "url_tg_gen": urlaub_genommen,
        # Resturlaub inkl. Vortrag aus dem Vorjahr
        "rest_urlaub": round(urlaub_anspruch + vj_url - urlaub_genommen, 2),
        "anw_tage": _r2(a.get("anwesenheitstage")),
        "urlaub_tage": urlaub_genommen,
        "krank_tage": _r2(a.get("kranktage")),
        "fehlt_tage": _r2(a.get("fehltage")),
        "anw_std": _r2(a.get("ist_stunden")),
        "urlaub_std": _r2(a.get("urlaubsstunden")),
        "krank_std": _r2(a.get("krankheitsstunden")),
        "fehlt_std": _r2(a.get("fehlstunden")),
        # Zeitlohn-Std.: nie negativ drucken (fehlerhafte Alt-Daten mit
        # ist_stunden < 0 -> Feld leer; negative Stunden existieren nicht)
        "zeitlohn_std": _r2(a.get("ist_stunden"))
        if lohnart_key == "Zeitlohn" and _r2(a.get("ist_stunden")) > 0
        else "",
        "ueberstd": _r2(a.get("ueberstunden")),
        "bez_std": _r2(a.get("bezahltstunden")),
    }

    return {
        "kopf": kopf,
        "zeiten": zeiten,
        "zeilen": brutto_zeilen,
        "netto_zeilen": netto_zeilen,
        "gesamt_brutto": gesamt_brutto,
        "steuer_brutto": steuer_brutto,
        "st_status": st_status,
        "sv_brutto": sv_brutto,
        "sv_sonder": sv_sonder,
        "sv_status": sv_status,
        "sonstb": sonstb,
        "lohnart_key": lohnart_key,
        "monat_name": _MONATE[monat] if 1 <= monat <= 12 else str(monat),
        "jahr": jahr,
    }


def jahreswerte(a, m=None, jahr_params=None, vormonate=()):
    """Kumulierte Jahreswerte der Entgeltbescheinigung.

    Die Entgeltbescheinigung nach § 107 GewO — und so auch die linke
    Spalte des DATEV-Musters ``demo_abrechnung.pdf`` — nennt Jahres-,
    keine Monatswerte: Gesamt-/Steuer-Brutto, Lohnsteuer und die
    SV-Beiträge sind die Summen aller Abrechnungen des Abrechnungs-
    Jahres bis einschließlich des Abrechnungsmonats.

    ``vormonate`` sind die bereits erledigten Abrechnungen desselben
    Jahres (ohne den laufenden Monat). Ohne sie — etwa beim Einzelabruf
    ohne abgelegten Lauf — entsprechen die Werte den Monatswerten,
    weil die laufende Abrechnung stimmig mit eingerechnet wird.
    """
    m = m or {}
    jahr_params = jahr_params or {}
    # Nur strukturell verwertbare Vorlaeufe: ein defekter Datensatz aus
    # alter Ablage darf die Druckvorlage nicht blockieren. Die laufende
    # Abrechnung fliesst immer ein — sie wurde oben schon geprueft.
    brauchbar = [ab for ab in list(vormonate or ())
                 if isinstance(ab, dict)
                 and isinstance(ab.get("positionen", ()), (list, tuple))]
    paare = [(ab, datev_lauf_fuer(ab, m, jahr_params))
             for ab in brauchbar + [a]]

    def _summe(feld):
        return round(sum(feld(ab, mod) for ab, mod in paare), 2)

    def _sv_bmg(ab, mod):
        """Bemessungsgrundlage der SV: reale Bemessung, sonst das
        beitragspflichtige Entgelt der Abrechnung. Die KV/PV-Bemessung
        bleibt unberuehrt — sie ist bei freiwillig Versicherten 0.
        Im Uebergangsbereich (Midijob) ist das die fiktive AN-Einnahme
        nach § 20 Abs. 2a Satz 6 SGB IV — genau die Grundlage, auf der
        auch die ausgewiesenen Arbeitnehmer-Beitraege liegen."""
        wert = (ab.get("sv") or {}).get("bemessung_rv_av")
        return mod["sv_brutto"] if wert is None else wert

    def _steuer(name):
        return round(sum(float((ab.get("steuer") or {}).get(name) or 0.0)
                         for ab, mod in paare), 2)

    def _beitrag(name):
        return round(sum(float((ab.get("sv") or {}).get(name) or 0.0)
                         for ab, mod in paare), 2)

    def _vwl(ab, mod):
        return sum(nz["betrag"] for nz in mod["netto_zeilen"]
                   if nz.get("art") == "vl")

    return {
        "gesamt_brutto": _summe(lambda ab, mod: mod["gesamt_brutto"]),
        "steuer_brutto": _summe(lambda ab, mod: mod["steuer_brutto"]),
        "sonstb": _summe(lambda ab, mod: mod["sonstb"]),
        "sv_brutto": _summe(_sv_bmg),
        "vwl": _summe(_vwl),
        "lohnsteuer": _steuer("lohnsteuer"),
        "kirchensteuer": _steuer("kirchensteuer"),
        "soli": _steuer("soli"),
        "kv_an": _beitrag("kv_an"),
        "rv_an": _beitrag("rv_an"),
        "av_an": _beitrag("av_an"),
        "pv_an": _beitrag("pv_an"),
        # Rest-/Auszahlungsbetraege der Entgeltbescheinigung: keine
        # Kumulation, es sind Kennzahlen der laufenden Verhaeltnisse
        # (Darlehens-/Pfaendungsrest usw.), keine laufenden Bezuege.
        "p_verst_zuk_sich": _r2(_wert_feld(a, m, "p_verst_zuk_sich", 0.0)),
        "pfand_rest": _r2(_wert_feld(a, m, "pfand_rest", 0.0)),
        "darlehen_rest": _r2(_wert_feld(a, m, "darlehen_rest", 0.0)),
        "kug_auszahlung": _r2(_wert_feld(a, m, "kug_auszahlung", 0.0)),
    }
