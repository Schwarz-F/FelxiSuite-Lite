"""Abrechnungslauf: Statusmaschine + Brutto-/Nettorechnung + Plausi.

Status: entwurf -> berechnet -> geprueft -> freigegeben -> abgeschlossen
(nicht rückwärts; Korrektur erzeugt Status 'korrigiert' bzw. neuen Lauf).
Ein abgeschlossener Lauf ist unveränderbar; Korrekturen laufen über
`korrigiere_lauf` (Differenzen landen im Folgemonat).
"""
from datetime import date, datetime, timedelta
from calendar import monthrange
from decimal import Decimal

from core.payroll import parameter as _param
from core.payroll import sozialversicherung as _sv
from core.payroll import steuer as _steuer
from core.payroll import zuschlaege as _zuschlaege
from core.payroll import zeitregeln as _zeit
from core.payroll import urlaub as _urlaub
from core.payroll import entgeltarten as _arten

STATUS_ENTWURF = "entwurf"
STATUS_BERECHNET = "berechnet"
STATUS_GEPRUEFT = "geprueft"
STATUS_FREIGEGEBEN = "freigegeben"
STATUS_ABGESCHLOSSEN = "abgeschlossen"
STATUS_KORRIGIERT = "korrigiert"
STATUS_STORNIERT = "storniert"

STATUS_FOLGE = {
    STATUS_ENTWURF: {STATUS_BERECHNET},
    STATUS_BERECHNET: {STATUS_GEPRUEFT, STATUS_ENTWURF},
    STATUS_GEPRUEFT: {STATUS_FREIGEGEBEN, STATUS_BERECHNET},
    STATUS_FREIGEGEBEN: {STATUS_ABGESCHLOSSEN},
    STATUS_ABGESCHLOSSEN: set(),
    STATUS_KORRIGIERT: {STATUS_GEPRUEFT, STATUS_FREIGEBEN}
    if False else {STATUS_GEPRUEFT},
    STATUS_STORNIERT: set(),
}


class StatusFehler(ValueError):
    pass


def uebergang_erlaubt(alt, neu):
    erlaubt = STATUS_FOLGE.get(alt, set())
    if neu in erlaubt:
        return True
    # Korrektur an abgeschlossenem Lauf erzeugt korrigiert
    if alt == STATUS_ABGESCHLOSSEN and neu == STATUS_KORRIGIERT:
        return True
    return False


def status_wechseln(lauf, neu):
    alt = lauf.get("status", STATUS_ENTWURF)
    if not uebergang_erlaubt(alt, neu):
        raise StatusFehler(
            f"Statuswechsel {alt} -> {neu} nicht erlaubt")
    lauf["status"] = neu
    lauf["status_geaendert"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _mitarbeiter_aktiv_im_monat(m, jahr, monat):
    e = m.get("eintritt")
    a = m.get("austritt")
    monats_erster = date(jahr, monat, 1)
    if e:
        try:
            ed = datetime.strptime(str(e)[:10], "%Y-%m-%d").date()
            if ed > date(jahr, monat, monthrange(jahr, monat)[1]):
                return False
        except ValueError:
            pass
    if a:
        try:
            ad = datetime.strptime(str(a)[:10], "%Y-%m-%d").date()
            if ad < monats_erster:
                return False
        except ValueError:
            pass
    return True


def _zuschlag_stunden_fuer_monat(zeiten, persnr, jahr, monat, bundesland,
                                 feiertage):
    praefix = f"{jahr:04d}-{monat:02d}"
    summe = {"samstag": 0.0, "sonntag": 0.0, "feiertag": 0.0, "nacht": 0.0}
    for z in zeiten:
        if str(z.get("persnr")) != str(persnr):
            continue
        tag = (z.get("datum") or (z.get("von") or "")[:10] or "")
        if not str(tag).startswith(praefix):
            continue
        if (z.get("typ") or _zeit.TYP_ARBEIT) != _zeit.TYP_ARBEIT:
            continue
        zs = _zuschlaege.zuschlaege_fuer_eintrag(z, bundesland, feiertage)
        for k in summe:
            summe[k] += zs[k]
    return {k: round(v, 2) for k, v in summe.items()}


def _vordruck_zeiten(zeiten, persnr, jahr, monat, wochenstunden, feiertage,
                     ist, soll):
    """Anwesenheits-, Urlaubs-, Krankheits- und Fehlzeiten des Monats.

    Liefert die Kopfwerte des DATEV-Vordrucks LOGN16 — 'Anw. Tage',
    'Fehlz. Tage', 'Urlaub Std.', 'Krankh. Std.', 'Fehlz. Std.' und
    'Bez. Std.'. Diese Keys wurden bisher nirgends geschrieben, die
    Felder blieben im PDF also immer leer.

    Ohne jede Zeitbuchung des Monats bleiben alle Werte 0: ein schlicht
    nicht erfasster Monat darf nicht als 'Fehlzeit' erscheinen.
    """
    praefix = f"{jahr:04d}-{monat:02d}"
    anw = set()                     # Tage mit Arbeits-/Buchungsstunden
    extra_std = 0.0                 # bezahlte Stunden ausserhalb 'arbeit'
    url_tage = {}                   # Tag -> Stunden
    krank_tage = {}
    for z in zeiten:
        if str(z.get("persnr")) != str(persnr) or z.get("pause_block"):
            continue
        tag = _zeit._tag(z)
        if not tag.startswith(praefix):
            continue
        typ = z.get("typ") or _zeit.TYP_ARBEIT
        std = _zeit.netto_stunden(z)
        if typ == _zeit.TYP_URLAUB:
            url_tage[tag] = url_tage.get(tag, 0.0) + std
            continue
        if typ == _zeit.TYP_KRANK:
            krank_tage[tag] = krank_tage.get(tag, 0.0) + std
            continue
        if std <= 0:
            continue
        anw.add(tag)
        if typ != _zeit.TYP_ARBEIT:         # ist-Stunden zaehlen nur 'arbeit'
            extra_std += std

    if not (anw or url_tage or krank_tage):
        return {"anwesenheitstage": 0, "urlaubsstunden": 0.0,
                "krankheitsstunden": 0.0, "fehltage": 0,
                "fehlstunden": 0.0, "bezahlstunden": 0.0}

    # Ganztages-Buchungen ohne Uhrzeiten (von/bis leer) bekommen den
    # taeglichen Soll-Ansatz, sonst bliebe die Urlaubs-/Krankenzeit 0.
    tages_soll = _zeit.sollstunden_pro_tag(wochenstunden)
    url_std = sum(v if v > 0 else tages_soll for v in url_tage.values())
    krank_std = sum(v if v > 0 else tages_soll for v in krank_tage.values())
    bezahlte_std = round(ist + url_std + krank_std + extra_std, 2)

    # Fehltage = Werktage ohne Feiertage abzueglich Anwesenheit, Urlaub
    # und Krankheit; unentgeltliche Fehlstunden = Soll minus bezahlte.
    naechster = date(jahr + 1, 1, 1) if monat == 12 \
        else date(jahr, monat + 1, 1)
    erster = date(jahr, monat, 1)
    werktage = _urlaub.arbeitstage_im_zeitraum(
        erster.isoformat(), (naechster - timedelta(days=1)).isoformat(),
        5, feiertage)
    fehltage = max(0, werktage - len(anw) - len(url_tage) - len(krank_tage))

    return {
        "anwesenheitstage": len(anw),
        "urlaubsstunden": round(url_std, 2),
        "krankheitsstunden": round(krank_std, 2),
        "fehltage": fehltage,
        "fehlstunden": round(max(0.0, soll - bezahlte_std), 2),
        "bezahlstunden": bezahlte_std,
    }


def berechne_mitarbeiter(m, zeiten, jahr_params, jahr, monat, bundesland,
                         feiertage=None, einmalzahlungen=None,
                         sonstige_abzuege=None, zusatz_kv=None):
    """Berechnet einen Mitarbeiter für einen Monat (brutto bis netto)."""
    feiertage = feiertage or []
    einmalzahlungen = einmalzahlungen or []
    sonstige_abzuege = sonstige_abzuege or []
    persnr = m.get("persnr")
    lohnart = m.get("lohnart", "Stundenlohn")
    satz = float(m.get("satz") or 0)
    wochenstunden = float(m.get("wochenstunden") or 0)

    ist = _zeit.ist_stunden_im_monat(zeiten, persnr, jahr, monat)
    urlaubtage_zahl = 0
    kranktage_zahl = 0
    for z in zeiten:
        if str(z.get("persnr")) != str(persnr):
            continue
        tag = (z.get("datum") or (z.get("von") or "")[:10] or "")
        if not tag.startswith(f"{jahr:04d}-{monat:02d}"):
            continue
        if z.get("typ") == _zeit.TYP_URLAUB:
            urlaubtage_zahl += 1
        elif z.get("typ") == _zeit.TYP_KRANK:
            kranktage_zahl += 1

    soll = _zeit.monatssoll_stunden(wochenstunden, jahr, monat, feiertage,
                                    urlaubtage_zahl)
    ueb_stunden = round(ist - soll, 2) if ist > soll else 0.0
    # Abbau negativer Stunden via ueberstundenabbau-Typen ist im Ist enthalten

    # Kopfwerte des DATEV-Vordrucks (Anw./Urlaub/Krankh./Fehlz.)
    vordruck = _vordruck_zeiten(zeiten, persnr, jahr, monat, wochenstunden,
                                feiertage, ist, soll)

    # ---- Entgelt ----
    positionen = []
    if lohnart == "Monatsgehalt":
        brutto_grund = round(satz, 2)
    else:
        brutto_grund = round(ist * satz, 2)
    if brutto_grund:
        positionen.append({"art": "stundenlohn" if lohnart != "Monatsgehalt"
                           else "grundgehalt",
                           "bezeichnung": "Grundvergütung",
                           "betrag": brutto_grund})
    zs_std = _zuschlag_stunden_fuer_monat(zeiten, persnr, jahr, monat,
                                          bundesland, feiertage)
    if lohnart != "Monatsgehalt":
        zs_euro = _zuschlaege.gesamt_zuschlag_euro(zs_std, satz, jahr_params)
    else:
        zs_euro = 0.0
    if zs_euro:
        positionen.append({"art": "zuschlaege",
                           "bezeichnung": "Zuschläge (Sam/So/FT/Nacht)",
                           "betrag": zs_euro,
                           "stunden": zs_std})
    if einmalzahlungen:
        for e in einmalzahlungen:
            positionen.append({"art": e.get("art", "bonus"),
                               "bezeichnung": e.get("bezeichnung",
                                                    "Einmalzahlung"),
                               "betrag": round(float(e.get("betrag") or 0), 2),
                               "sonstiger_bezug": bool(e.get("sonstiger_bezug"))})
    brutto = round(sum(p["betrag"] for p in positionen
                       if p.get("art") != "steuerfrei"), 2)
    brutto_steuerfrei = round(sum(p["betrag"] for p in positionen
                                  if p.get("art") == "steuerfrei"), 2)

    # ---- § 3b EStG / SvEV: Zuschläge raus aus den Bemessungsgrundlagen ----
    # Der DATEV-Vordruck weist die Zuschlagszeilen als St=F / SV=F aus.
    # Rechnete man hier trotzdem mit dem vollen Brutto, würden Ausweis und
    # Beiträge auseinanderlaufen (ausgewiesen 1.596,00, gerechnet
    # 1.606,30). Beide Grenzen sind getrennt zu prüfen: steuerfrei nach
    # § 3b EStG, beitragsfrei nach SvEV § 1 Abs. 1 Nr. 1 (25,00 EUR/Std).
    st_frei = 0.0
    sv_frei = 0.0
    for p in positionen:
        if p.get("art") != "zuschlaege":
            continue
        betr_art = _zuschlaege.verteile(p.get("betrag") or 0.0,
                                        p.get("stunden"), jahr_params)
        st_frei += _zuschlaege.steuerfreier_betrag(betr_art, jahr_params)
        sv_frei += _zuschlaege.beitragsfreier_betrag(betr_art, satz)
    st_frei = round(st_frei, 2)
    sv_frei = round(sv_frei, 2)
    brutto_st = round(min(max(brutto - st_frei, 0.0), brutto), 2)
    brutto_sv = round(min(max(brutto - sv_frei, 0.0), brutto), 2)

    # ---- SV ----
    # § 17a Abs. 1 SGB IV i. V. m. § 20 Abs. 2a SGB IV: Die Grenzen
    # (GFG 603,01 EUR, Obergrenze des Uebergangsbereichs 2.000 EUR)
    # werden VORAUSSCHAUEND anhand des regelmaessig erwarteten
    # Monatsentgelts geprueft — nicht anhand des Einzelmonats. Ein
    # Auszubildender mit 176 Sollstunden zu 24,00 EUR (4.224,00 EUR
    # regulaer), der in einem Monat nur 66,5 Stunden gebucht hat,
    # gehoert nicht in den Uebergangsbereich; dort faellen die
    # Arbeitnehmerbeitraege sonst regelwidrig ab, obwohl die
    # regelmaessige Verguetung weit ueber 2.000 EUR liegt.
    # Festlegbar bleibt der Modus ueber "SV-Modus" in den Stammdaten.
    regulaer = (round(satz, 2) if lohnart == "Monatsgehalt"
                else round(soll * satz, 2))
    sv_modus = ((str(m.get("beschaeftigungsart") or "")).strip()
                or _sv.klassifiziere(regulaer if regulaer > 0 else brutto_sv,
                                     jahr_params))
    sv = {k: (float(v) if isinstance(v, Decimal) else v)
          for k, v in _sv.berechne(brutto_sv, m, jahr_params, zusatz_kv,
                                   modus=sv_modus).items()}

    # ---- Steuer (PAP) ----
    stkl = int(m.get("steuerklasse") or 1)
    from core.payroll import daten as _daten
    kvz_eigen = _daten.kv_zusatzbeitrag(m)      # beide Key-Varianten
    kvz = float(kvz_eigen if kvz_eigen is not None else
                _param.wert(jahr_params, "beitragssaetze.kv_zusatz_durchschnitt", 2.9))
    kinder = float(m.get("kinderfreibetraege") or 0)
    kirche = 1 if (m.get("kirchensteuer") or "").lower() in (
        "ja", "evangelisch", "katholisch", "ja") else 0

    # ---- Sonstige Bezüge nach § 38b EStG ----
    # Dieselbe Feststellung wie im DATEV-Feldmodell
    # (abrechnung.datev_zeilen): ausdrücklich markierte Posten und
    # Entgeltarten ohne "laufend".
    # Diese Beträge gehören NICHT in RE4 — das PAP-Feld JRE4 ist der
    # "voraussichtliche Jahresarbeitslohn OHNE sonstige Bezüge". Wären
    # sie zugleich über RE4/JRE4 und über SONSTB erfasst, würde
    # derselbe Betrag doppelt besteuert.
    arten = {e["key"]: e for e in _arten.zusammenfuehren([])}
    sonstig = round(sum(p["betrag"] for p in positionen
                        if p.get("sonstiger_bezug")
                        or not arten.get(p.get("art"), {}).get("laufend",
                                                               True)), 2)
    re4 = round(max(brutto_st - sonstig, 0.0), 2)
    steuer = _steuer.lohnsteuer(
        jahr_params.get("_meta", {}).get("jahr", jahr),
        re4_euro=re4, stkl=stkl, lzz=_steuer.LZZ_MONAT,
        kvz=kvz, pvs=1 if (m.get("bundesland") == "Sachsen") else 0,
        pvz=1 if (int(m.get("pvz") or 0) == 1) else 0,
        # PVA ist die Zahl der Beitragsabschläge ab dem zweiten Kind
        # (BMF-PAP, Feldtabelle), nicht die Zahl der Kinder.
        pva=(float(_sv.pv_abschlag_stufen(m, jahr_params))
             if not m.get("pvz") else 0.0),
        krv=1 if (m.get("krv") == 1) else 0,
        r=kirche,
        zf=kinder,
        sonstb=sonstig,
        # JRE4 = Jahresarbeitslohn ohne sonstige Bezüge, also das volle
        # Jahr des laufenden Entgelts (MRE4JL addiert RE4 nicht).
        jre4=round(re4 * 12, 2))
    # Auf sonstige Bezüge wird zusätzlich die Jahressteuerdifferenz
    # (STS) nebst Solidaritäts- und Kirchensteuer einbehalten
    # (§ 38b EStG); sonst fällt dieser Teil steuerlich unter den Tisch.
    lst_lauf = steuer["lohnsteuer_cent"] / 100.0
    lst = round(lst_lauf + steuer["bemerkung_sts_cent"] / 100.0, 2)
    soli = round(steuer["soli_cent"] / 100.0
                 + steuer["solz_sts_cent"] / 100.0, 2)
    kist_lauf = round(lst_lauf * (8.0 if (m.get("bundesland") in (
        "Bayern", "Baden-Württemberg")) else 9.0) / 100.0, 2) \
        if kirche else 0.0
    kirchen = round(kist_lauf + steuer["bk_sts_cent"] / 100.0, 2)

    # ---- Abzüge ----
    abzuege = []
    for a in sonstige_abzuege:
        abzuege.append({"art": a.get("art", "abzug_sonst"),
                        "bezeichnung": a.get("bezeichnung", "Abzug"),
                        "betrag": round(float(a.get("betrag") or 0), 2)})

    netto = round(brutto - sv["sv_an"] - lst - soli - kirchen
                  - sum(a["betrag"] for a in abzuege), 2)

    # ---- AG-Kosten ----
    # Bei Minijobs sind U1/U2/Insolvenzgeldumlage bereits in den
    # Pauschalbeiträgen (0,8 / 0,22 / 0,15 %) enthalten – hier nicht
    # ein zweites Mal addieren.
    if sv.get("modus") == "minijob":
        uml = {"u1": 0.0, "u2": 0.0, "ugl": 0.0, "gesamt": 0.0}
    else:
        uml = {k: (float(v) if isinstance(v, Decimal) else v)
               for k, v in _sv.umlagen(brutto_sv, jahr_params,
                                       u1_erstattung=float(m.get("u1_erstattung") or 80),
                                       u2_teilnahme=True, ugl_teilnahme=True).items()}
    bg = None
    if m.get("bg_beitragssatz_promille") is not None:
        bmg = min(brutto_sv * 12,
                  float(m.get("bg_max_jae") or brutto_sv * 12))
        bg = _sv.bg_beitrag(bmg, jahr_params,
                            beitragssatz_promille=m.get("bg_beitragssatz_promille"),
                            min_jae=m.get("bg_min_jae"),
                            max_jae=m.get("bg_max_jae"),
                            betriebsnummer=m.get("bg_betriebsnummer", ""))
        bg = round(float(bg) / 12, 2)

    ag_kosten = round(float(sv["sv_ag"]) + float(uml["gesamt"])
                      + (float(bg) if bg else 0.0), 2)
    if sv.get("modus") == "minijob":
        # Pauschale Lohnsteuer (2 %) trägt der AG; der Minijobber
        # erhält den vollen Betrag.
        ag_kosten = round(ag_kosten
                          + float(sv.get("steuer_pauschal") or 0.0), 2)

    return {
        "persnr": persnr,
        "name": m.get("name", ""),
        "monat": f"{monat:02d}.{jahr}",
        "jahr": jahr, "monat_nr": monat,
        "lohnart": lohnart,
        "ist_stunden": ist,
        "soll_stunden": soll,
        "ueberstunden": round(ist - soll, 2),
        "urlaubstage": urlaubtage_zahl,
        "kranktage": kranktage_zahl,
        # Kopfwerte des DATEV-Vordrucks LOGN16 (Anw. Tage, Fehlz. Tage,
        # Urlaub-/Krankh.-/Fehlz. Std., Bez. Std.)
        **vordruck,
        "positionen": positionen,
        "brutto": brutto,
        "brutto_steuerfrei": brutto_steuerfrei,
        # Bemessungsgrundlagen nach Abzug der nach § 3b EStG steuer-
        # beziehungsweise nach SvEV beitragsfreien Zuschlagsanteile
        "brutto_st": brutto_st,
        "brutto_sv": brutto_sv,
        "sv": sv,
        "steuer": {"lohnsteuer": lst, "soli": soli, "kirchensteuer": kirchen},
        "abzuege": abzuege,
        "netto": netto,
        "umlagen": uml,
        "bg_monat": float(bg) if bg else 0.0,
        "ag_kosten": ag_kosten,
        "pap_details": steuer,
    }


def berechne_lauf(mitarbeiter_liste, zeiten, jahr, monat, jahr_params,
                  bundesland="Nordrhein-Westfalen", feiertage=None,
                  vorhandene=None, korrektur_von=None):
    """Berechnet den Lauf für alle aktiven Mitarbeiter im Monat."""
    lauf = vorhandene or {
        "id": f"{jahr}-{monat:02d}",
        "jahr": jahr, "monat": monat,
        "status": STATUS_ENTWURF,
        "erstellt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "abrechnungen": [],
    }
    alt_status = lauf.get("status", STATUS_ENTWURF)
    if alt_status not in (STATUS_ENTWURF, STATUS_BERECHNET, STATUS_GEPRUEFT):
        raise StatusFehler(
            f"Lauf im Status '{alt_status}' darf nicht neu berechnet werden; "
            "für freigegebene/abgeschlossene Läufe ist eine separate "
            "Korrektur erforderlich.")
    ergebnisse = []
    for m in mitarbeiter_liste:
        # Aktuelle Deaktivierung darf historische Monate vor dem
        # Austritt nicht aus einer nachträglichen Abrechnung entfernen.
        if not m.get("aktiv", True) and not m.get("austritt"):
            continue
        if not _mitarbeiter_aktiv_im_monat(m, jahr, monat):
            continue
        ergebnisse.append(berechne_mitarbeiter(
            m, zeiten, jahr_params, jahr, monat, bundesland, feiertage))
    lauf["abrechnungen"] = ergebnisse
    lauf["status"] = STATUS_BERECHNET
    lauf["berechnet_am"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lauf["summe_brutto"] = round(sum(a["brutto"] for a in ergebnisse), 2)
    lauf["summe_netto"] = round(sum(a["netto"] for a in ergebnisse), 2)
    lauf["summe_ag_kosten"] = round(sum(a["ag_kosten"] for a in ergebnisse), 2)
    if korrektur_von:
        lauf["korrektur_von"] = korrektur_von
        lauf["status"] = STATUS_KORRIGIERT
    return lauf


# ------------------------------------------------------------ Plausi-Prüfung
def plausibilitaetspruefung(lauf, mitarbeiter_liste, zeiten, jahr_params,
                            antraege=()):
    """Prüft den Lauf: Fehler (blockieren Freigabe) und Warnungen."""
    fehler, warnungen = [], []
    ma_map = {m.get("persnr"): m for m in mitarbeiter_liste}
    for a in lauf.get("abrechnungen", []):
        m = ma_map.get(a["persnr"], {})
        name = a.get("name") or a["persnr"]
        if not m.get("steuer_id"):
            fehler.append(f"{name}: Steuer-ID fehlt")
        if not m.get("sv_nr"):
            fehler.append(f"{name}: Sozialversicherungsnummer fehlt")
        if not m.get("krankenkasse"):
            fehler.append(f"{name}: Krankenkasse fehlt")
        if not m.get("iban"):
            warnungen.append(f"{name}: IBAN fehlt (Auszahlung unklar)")
        if not m.get("satz"):
            fehler.append(f"{name}: Keine Vergütung erfasst")
        if a["ist_stunden"] > 300:
            warnungen.append(f"{name}: Ungewöhnlich hohe Arbeitszeit "
                             f"({a['ist_stunden']} Std.)")
        if a["brutto"] < 0 or a["netto"] < 0:
            fehler.append(f"{name}: Negativer Betrag (brutto {a['brutto']}, "
                          f"netto {a['netto']})")
        saldo = _urlaub.urlaubssaldo(
            a.get("jahr", date.today().year), m, antraege).get("rest", 0)
        if saldo < 0:
            warnungen.append(f"{name}: Urlaub über Anspruch "
                             f"({saldo} Tage negativ)")
        offen = [z for z in zeiten if str(z.get("persnr")) == str(a["persnr"])
                 and not z.get("gehen") and not z.get("bis")]
        if offen:
            warnungen.append(f"{name}: {len(offen)} offene Zeitbuchung(en)")
    vormonat_map = {}
    return {"fehler": fehler, "warnungen": warnungen,
            "ok": not fehler}


def korrigiere_lauf(abgeschlossener_lauf, mitarbeiter_liste, zeiten,
                    jahr_params, aenderungen=None):
    """Korrekturabrechnung: neuer Lauf mit Differenzen des Folgemonats.

    aenderungen: {persnr: {positionen: [...], brutto_korrektur: €}} –
    vereinfacht: Erneutes Berechnen und Ausweis der Differenzen."""
    jahr = abgeschlossener_lauf["jahr"]
    monat = abgeschlossener_lauf["monat"]
    neu = berechne_lauf(mitarbeiter_liste, zeiten, jahr, monat, jahr_params,
                        vorhandene=None, korrektur_von=abgeschlossener_lauf["id"])
    alt_map = {a["persnr"]: a for a in abgeschlossener_lauf.get("abrechnungen", [])}
    for a in neu.get("abrechnungen", []):
        alt = alt_map.get(a["persnr"])
        if alt:
            a["differenz_brutto"] = round(a["brutto"] - alt["brutto"], 2)
            a["differenz_netto"] = round(a["netto"] - alt["netto"], 2)
    neu["grundlage_lauf"] = abgeschlossener_lauf["id"]
    return neu


# ------------------------------------------------------------ Jahresabschluss
def jahresabschluss_vorbereiten(jahr, laeufe, mitarbeiter_liste, antraege):
    """Sammelt Jahreswerte: Lohnkonto, LSt-Summen, SV-Jahreswerte,
    Urlaubsübertrag ins Folgejahr."""
    jahreswerte = {
        "jahr": jahr,
        "summe_brutto": 0.0, "summe_netto": 0.0,
        "summe_lst": 0.0, "summe_soli": 0.0, "summe_kirche": 0.0,
        "summe_sv_an": 0.0, "summe_sv_ag": 0.0,
        "mitarbeiter": {},
    }
    for l in laeufe:
        if l.get("jahr") != jahr or l.get("status") != STATUS_ABGESCHLOSSEN:
            continue
        for a in l.get("abrechnungen", []):
            pers = jahreswerte["mitarbeiter"].setdefault(
                a["persnr"], {"name": a.get("name"),
                              "brutto": 0.0, "netto": 0.0, "lst": 0.0,
                              "soli": 0.0, "kirche": 0.0, "sv_an": 0.0,
                              "sv_ag": 0.0, "monate": 0})
            pers["brutto"] += a["brutto"]
            pers["netto"] += a["netto"]
            pers["lst"] += a["steuer"]["lohnsteuer"]
            pers["soli"] += a["steuer"]["soli"]
            pers["kirche"] += a["steuer"]["kirchensteuer"]
            pers["sv_an"] += a["sv"]["sv_an"]
            pers["sv_ag"] += a["sv"]["sv_ag"]
            pers["monate"] += 1
            jahreswerte["summe_brutto"] += a["brutto"]
            jahreswerte["summe_netto"] += a["netto"]
            jahreswerte["summe_lst"] += a["steuer"]["lohnsteuer"]
            jahreswerte["summe_soli"] += a["steuer"]["soli"]
            jahreswerte["summe_kirche"] += a["steuer"]["kirchensteuer"]
            jahreswerte["summe_sv_an"] += a["sv"]["sv_an"]
            jahreswerte["summe_sv_ag"] += a["sv"]["sv_ag"]
    for k in ("summe_brutto", "summe_netto", "summe_lst", "summe_soli",
              "summe_kirche", "summe_sv_an", "summe_sv_ag"):
        jahreswerte[k] = round(jahreswerte[k], 2)
    uebertrag = {}
    for m in mitarbeiter_liste:
        if not m.get("aktiv", True):
            continue
        sal = _urlaub.urlaubssaldo(jahr, m, antraege)
        rest = sal.get("rest", 0.0)
        if rest > 0:
            uebertrag[m.get("persnr")] = rest
    jahreswerte["urlaubsuebertrag_folgejahr"] = uebertrag
    return jahreswerte
