"""Sozialversicherung: KV/PV/RV/AV, Minijob, Übergangsbereich, Umlagen, BG.

Alle Sätze/Grenzen aus `parameter/<Jahr>.json` (offizielle Quellen,
siehe _meta.quellen). Berechnungsmodus:
    - normal:   hälftige Aufteilung AN/AG, BBG je Zweig
    - minijob:  Pauschalbeiträge AG (KV 13 %, RV 15 %, Pauschsteuer 2 %),
                AN-RV 3,6 % (bei Befreiung entfällt), U1/U2/Ugl
    - midijob:  Übergangsbereich nach § 20 Abs. 2a SGB IV (zwei Formeln
                für Gesamt- und AN-Anteil; AG = Differenz)
"""
from decimal import Decimal, ROUND_HALF_UP

from core.payroll import parameter as _param

D = Decimal
C = D("0.01")


def _d(v):
    if isinstance(v, D):
        return v
    if isinstance(v, float):
        return D(str(v))
    return D(v)


def eur(v):
    """Auf Cent runden (kaufmännisch)."""
    return _d(v).quantize(C, rounding=ROUND_HALF_UP)


def _prozent(p, schluessel, default):
    v = _param.wert(p, schluessel) if p else None
    return _d(v) if v is not None else _d(default)


def _kvz(mitarbeiter, jahr_params):
    """KV-Zusatzbeitrag eines Mitarbeiters in Prozent (SS-Flag).

    Liest beide Schreibweisen (``kv_zusatzbeitrag`` aus der Ablage,
    ``krankenkasse_zusatzbeitrag`` aus dem Personal-Formular) — sonst
    waere der im Formular eingetragene Satz wirkungslos und es fiele
    immer auf den Jahres-Durchschnitt zurueck."""
    from core.payroll import daten as _daten
    wert = _daten.kv_zusatzbeitrag(mitarbeiter)
    if wert is not None:
        return _d(wert)
    return _prozent(jahr_params, "beitragssaetze.kv_zusatz_durchschnitt", 2.9)


def pv_zuschlag_satz(mitarbeiter, jahr_params):
    """PV-Zuschlag fuer Kinderlose (§ 55 Abs. 2 SGB XI): 0,60 Prozent-
    punkte, die ausschliesslich der Arbeitnehmer traegt."""
    if int(mitarbeiter.get("pvz") or 0) == 1:
        return _prozent(jahr_params, "beitragssaetze.pv_zuschlag_kinderlose",
                        0.6)
    return _d(0)


def pv_abschlag_stufen(mitarbeiter, jahr_params):
    """Zahl der PV-Beitragsabschlaege (§ 55 Abs. 3 SGB XI).

    Der Abschlag von je 0,25 Prozentpunkten beginnt erst mit dem
    ZWEITEN Kind und umfasst hoechstens die Kinder 2 bis 5 — also
    0 bis 4 Stufen. ``pva`` zaehlt die Kinder unter 25, nicht die
    Abschlaege; genau die Umrechnung erwartet auch das Feld ``PVA``
    des Programmablaufplans (0 = kein Abschlag, 1 = 2. Kind, ...)."""
    kinder = int(mitarbeiter.get("pva") or 0)
    if kinder <= 0:
        return 0
    hoechstens = int(_prozent(jahr_params,
                              "beitragssaetze.pv_abschlag_max_kinder", 5))
    return max(min(kinder, hoechstens) - 1, 0)


def pv_abschlag_satz(mitarbeiter, jahr_params):
    """PV-Abschlag des Arbeitnehmers in Prozentpunkten."""
    return pv_abschlag_stufen(mitarbeiter, jahr_params) * _prozent(
        jahr_params, "beitragssaetze.pv_abschlag_pro_kind", 0.25)


def pv_satz_ag(mitarbeiter, jahr_params):
    """PV-Arbeitgeberanteil in Prozent: 1,80, in Sachsen 1,30.

    Dort liegt der Arbeitnehmeranteil (2,30) um 0,5 Prozentpunkte
    hoeher — die Gesamtquote bleibt 3,60. Zuschlag und Abschlag des
    Arbeitnehmers gehen nie zu seinen Lasten."""
    if int(mitarbeiter.get("pvs") or 0) == 1:      # Sachsen
        return _prozent(jahr_params, "beitragssaetze.pv_sachsen_ag_anteil", 1.3)
    return _prozent(jahr_params, "beitragssaetze.pv_grundsatz_ag", 1.8)


def pv_satz_an(mitarbeiter, jahr_params):
    """PV-Arbeitnehmeranteil in Prozent: Grundsatzzuschlag (in Sachsen
    0,5 Prozentpunkte hoeher), zuzueglich Zuschlag fuer Kinderlose,
    abzueglich Abschlag ab dem zweiten Kind.
    mitarbeiter: dict mit pvs (0/1), pvz (0/1), pva (Anzahl Kinder < 25)."""
    satz = _prozent(jahr_params, "beitragssaetze.pv_grundsatz_an", 1.8)
    if int(mitarbeiter.get("pvs") or 0) == 1:      # Sachsen: +0,5 Prozent-
        satz += _prozent(jahr_params,       # punkte, der AG zahlt sie weniger
                         "beitragssaetze.pv_sachsen_an_anteil_plus", 0.5)
    if int(mitarbeiter.get("pvz") or 0) == 1:      # kinderlos (23+)
        satz += pv_zuschlag_satz(mitarbeiter, jahr_params)
    else:
        satz = max(_d(0), satz - pv_abschlag_satz(mitarbeiter, jahr_params))
    return satz


def beitragsbemessung(entgelt, grenze_monat):
    """Entgelt bis BBG begrenzt."""
    g = _d(grenze_monat)
    return min(_d(entgelt), g)


def berechne_normal(entgelt, mitarbeiter, jahr_params, zusatz_kv=None):
    """Reguläre SV-Pflicht (Entgelt >= Übergangsbereich-Obergrenze)."""
    kv_gesamt = _prozent(jahr_params, "beitragssaetze.kv_allgemein", 14.6)
    if int(mitarbeiter.get("kv_ermaessigt") or 0) == 1:
        kv_gesamt = _prozent(jahr_params, "beitragssaetze.kv_ermaessigt", 14.0)
    kvz = _d(zusatz_kv) if zusatz_kv is not None else _kvz(mitarbeiter,
                                                           jahr_params)
    bbg_kvpv = _d(_param.wert(jahr_params, "bbg.kv_pv_monat", 5812.50))
    bbg_rvav = _d(_param.wert(jahr_params, "bbg.rv_av_monat", 8450.0))

    kv_bmg = beitragsbemessung(entgelt, bbg_kvpv)
    rv_bmg = beitragsbemessung(entgelt, bbg_rvav)
    halb = _d(2)

    kv_gesamt_e = eur(kv_bmg * (kv_gesamt + kvz) / 100)
    pv_gesamt_e = eur(kv_bmg * (pv_satz_ag(mitarbeiter, jahr_params)
                                + pv_satz_an(mitarbeiter, jahr_params)) / 100)
    rv_gesamt_e = eur(rv_bmg * _prozent(jahr_params, "beitragssaetze.rv_gesamt", 18.6) / 100)
    av_gesamt_e = eur(rv_bmg * _prozent(jahr_params, "beitragssaetze.av_gesamt", 2.6) / 100)

    kv_an = eur(kv_gesamt_e / halb)
    rv_an = eur(rv_gesamt_e / halb)
    av_an = eur(av_gesamt_e / halb)
    # PV: AN-Anteil individuell, AG = gesamt - AN
    pv_an = eur(kv_bmg * pv_satz_an(mitarbeiter, jahr_params) / 100)
    pv_ag = pv_gesamt_e - pv_an

    return {
        "modus": "normal",
        "bemessung_kv_pv": eur(kv_bmg),
        "bemessung_rv_av": eur(rv_bmg),
        "kv_an": kv_an, "kv_ag": kv_gesamt_e - kv_an,
        "pv_an": pv_an, "pv_ag": pv_ag,
        "rv_an": rv_an, "rv_ag": rv_gesamt_e - rv_an,
        "av_an": av_an, "av_ag": av_gesamt_e - av_an,
        "sv_an": kv_an + pv_an + rv_an + av_an,
        "sv_ag": (kv_gesamt_e - kv_an) + pv_ag + (rv_gesamt_e - rv_an)
                 + (av_gesamt_e - av_an),
        "kv_gesamt": kv_gesamt_e, "pv_gesamt": pv_gesamt_e,
        "rv_gesamt": rv_gesamt_e, "av_gesamt": av_gesamt_e,
    }


def berechne_minijob(entgelt, mitarbeiter, jahr_params):
    """Geringfügig entlohnte Beschäftigung (Pauschalabgaben AG)."""
    g = _d(_param.wert(jahr_params, "minijob.grenze_monat", 603.0))
    pauschal = jahr_params.get("minijob", {}).get("pauschal", {})
    entgelt = min(_d(entgelt), g)
    kv = eur(entgelt * _d(pauschal.get("kv", 13.0)) / 100)
    rv = eur(entgelt * _d(pauschal.get("rv", 15.0)) / 100)
    st = eur(entgelt * _d(pauschal.get("pauschsteuer", 2.0)) / 100)
    ugl = eur(entgelt * _d(pauschal.get("insolvenzgeldumlage", 0.15)) / 100)
    u1 = eur(entgelt * _d(pauschal.get("umlage_u1", 0.8)) / 100)
    u2 = eur(entgelt * _d(pauschal.get("umlage_u2", 0.22)) / 100)
    rv_an = _E0 = D(0)
    if int(mitarbeiter.get("rv_befreit", 0)) != 1:
        rv_an = eur(entgelt * _d(pauschal.get("rv_an_anteil_befreit", 3.6)) / 100)
        rv = rv                       # AG-Pauschal RV 15 % bleibt
    ag = kv + rv + ugl + u1 + u2
    return {
        "modus": "minijob",
        "bemessung_kv_pv": entgelt, "bemessung_rv_av": entgelt,
        "kv_ag": kv, "rv_ag": rv, "rv_an": rv_an,
        "pv_an": D(0), "pv_ag": D(0), "av_an": D(0), "av_ag": D(0),
        "pauschsteuer_ag": st, "insolvenzgeldumlage_ag": ugl,
        "umlage_u1_ag": u1, "umlage_u2_ag": u2,
        "sv_an": rv_an, "sv_ag": ag,
        "kv_gesamt": kv, "pv_gesamt": D(0), "rv_gesamt": rv + rv_an,
        "av_gesamt": D(0),
        "steuer_pauschal": st,
    }


def _uebergang_einnahme_gesamt(ae, g, f):
    """§ 20 Abs. 2a Satz 1 SGB IV (Formel für Gesamtbeitrag)."""
    ae, g, f = _d(ae), _d(g), _d(f)
    return f * g + ((D(2000) / (D(2000) - g)) - (g / (D(2000) - g)) * f) * (ae - g)


def _uebergang_einnahme_an(ae, g):
    """Formel für den AN-Anteil (Beitragsbelastung steigt linear)."""
    ae, g = _d(ae), _d(g)
    return (D(2000) / (D(2000) - g)) * (ae - g)


def _gesamtbeitrag(einnahme, satz):
    """Gesamtbeitrag eines Versicherungszweigs im Übergangsbereich.

    § 2 Abs. 2 Satz 1 BVV in Verbindung mit dem Rundschreiben zum
    Übergangsbereich: der halbe Beitragssatz wird auf die beitrags-
    pflichtige Einnahme angewendet, das Ergebnis auf Cent gerundet und
    anschließend verdoppelt — nicht der volle Satz direkt gerechnet."""
    if not satz:
        return eur(0)
    return eur(eur(einnahme * satz / 2 / 100) * 2)


def berechne_midijob(entgelt, mitarbeiter, jahr_params, zusatz_kv=None):
    """Übergangsbereich (Midijob) nach dem offiziellen Berechnungsschema:
    1) fiktive beitragspflichtige Einnahme (Formel 1)
    2) Gesamtbeiträge je Zweig aus dieser Einnahme
    3) AN-Einnahme (Formel 2, min. 170 € Bemessungsgrundlage)
    4) AN-Beiträge je Zweig (hälftige Sätze bzw. PV individuell)
    5) AG = Gesamt - AN
    """
    p = jahr_params
    mid = p.get("midijob", {})
    g = _d(_param.wert(p, "minijob.grenze_monat", 603.0))
    untergrenze = _d(mid.get("untergrenze", g + D("0.01")))
    obergrenze = _d(mid.get("obergrenze", 2000.0))
    f = _d(mid.get("faktor_f", 0.6619))
    ae = _d(entgelt)

    kvz = _d(zusatz_kv) if zusatz_kv is not None else _kvz(mitarbeiter, p)

    einnahme_gesamt = _uebergang_einnahme_gesamt(ae, g, f)
    einnahme_an = _uebergang_einnahme_an(ae, g)
    # Mindest-Bemessungsgrundlage AN
    mbg = _d(mid.get("min_bemessung", 538.0))
    if einnahme_an < mbg:
        einnahme_an = mbg

    kv_gesamt = _prozent(p, "beitragssaetze.kv_allgemein", 14.6)
    if int(mitarbeiter.get("kv_ermaessigt") or 0) == 1:
        # § 243 SGB V: ermäßigter Satz ohne Krankengeldanspruch
        kv_gesamt = _prozent(p, "beitragssaetze.kv_ermaessigt", 14.0)
    kv_gesamt = kv_gesamt + kvz
    # PV: Arbeitgeberbeitrag + Arbeitnehmer-Grundsatz. Der Zuschlag fuer
    # Kinderlose lastet dem Arbeitnehmer allein und wird deshalb hier
    # nicht eingerechnet, sondern separat gerechnet.
    pv_zuschlag = pv_zuschlag_satz(mitarbeiter, p)
    pv_an_grund = pv_satz_an(mitarbeiter, p) - pv_zuschlag
    pv_gesamt = pv_satz_ag(mitarbeiter, p) + pv_an_grund
    rv_gesamt = _prozent(p, "beitragssaetze.rv_gesamt", 18.6)
    av_gesamt = _prozent(p, "beitragssaetze.av_gesamt", 2.6)

    kv_g = _gesamtbeitrag(einnahme_gesamt, kv_gesamt)
    pv_g = (_gesamtbeitrag(einnahme_gesamt, pv_gesamt)
            + _gesamtbeitrag(einnahme_gesamt, pv_zuschlag))
    rv_g = _gesamtbeitrag(einnahme_gesamt, rv_gesamt)
    av_g = _gesamtbeitrag(einnahme_gesamt, av_gesamt)

    kv_an_satz = kv_gesamt / 2     # § 2 Abs. 2 BVV: halber Gesamtbeitrags-
    # satz — auch bei ermäßigtem Satz (14,0 % → 7,0 %), nicht der fixe
    # Wert aus beitragssaetze.kv_an_anteil.
    rv_an_satz = _prozent(p, "beitragssaetze.rv_an", 9.3)
    av_an_satz = _prozent(p, "beitragssaetze.av_an", 1.3)

    kv_an = eur(einnahme_an * kv_an_satz / 100)
    # § 55 Abs. 2 SGB XI: der Zuschlag fuer Kinderlose wird dem
    # Arbeitnehmer allein auferlegt und bemisst sich - wie im Muster
    # - an der fiktiven GESAMT-Einnahme, nicht an seiner eigenen.
    pv_an = (eur(einnahme_an * pv_an_grund / 100)
             + eur(einnahme_gesamt * pv_zuschlag / 100))
    rv_an = eur(einnahme_an * rv_an_satz / 100)
    av_an = eur(einnahme_an * av_an_satz / 100)

    return {
        "modus": "midijob",
        "einnahme_gesamt": eur(einnahme_gesamt),
        "einnahme_an": eur(einnahme_an),
        # § 20 Abs. 2a Satz 6 SGB IV: die AN-Einnahme ist die
        # Bemessungsgrundlage der hier ausgewiesenen Arbeitnehmer-Beiträge
        # (KV-/RV-/AV-/PV-Brutto stehen im Vordruck direkt daneben).
        # Die fiktive GESAMT-Einnahme wuerde daneben nicht aufgehen.
        "bemessung_kv_pv": eur(einnahme_an),
        "bemessung_rv_av": eur(einnahme_an),
        "entgelt_rv_berechnung": ae,
        "kv_an": kv_an, "kv_ag": kv_g - kv_an,
        "pv_an": pv_an, "pv_ag": pv_g - pv_an,
        "rv_an": rv_an, "rv_ag": rv_g - rv_an,
        "av_an": av_an, "av_ag": av_g - av_an,
        "sv_an": kv_an + pv_an + rv_an + av_an,
        "sv_ag": (kv_g - kv_an) + (pv_g - pv_an) + (rv_g - rv_an) + (av_g - av_an),
        "kv_gesamt": kv_g, "pv_gesamt": pv_g,
        "rv_gesamt": rv_g, "av_gesamt": av_g,
    }


def klassifiziere(entgelt, jahr_params):
    """Beschäftigungsart nach Entgelt: minijob / midijob / normal."""
    e = _d(entgelt)
    g = _d(_param.wert(jahr_params, "minijob.grenze_monat", 603.0))
    ober = _d(_param.wert(jahr_params, "midijob.obergrenze", 2000.0))
    if e <= g:
        return "minijob"
    if e <= ober:
        return "midijob"
    return "normal"


def berechne(entgelt, mitarbeiter, jahr_params, zusatz_kv=None, modus=None):
    """Dispatch nach Modus (explizit oder aus Entgelt/Tabelle)."""
    m = modus or mitarbeiter.get("beschaeftigungsart") \
        or klassifiziere(entgelt, jahr_params)
    if m == "minijob":
        return berechne_minijob(entgelt, mitarbeiter, jahr_params)
    if m == "midijob":
        return berechne_midijob(entgelt, mitarbeiter, jahr_params, zusatz_kv)
    return berechne_normal(entgelt, mitarbeiter, jahr_params, zusatz_kv)


# ------------------------------------------------------------------ Umlagen
def umlagen(entgelt, jahr_params, u1_erstattung=80.0, u2_teilnahme=True,
            ugl_teilnahme=True, midijob=None):
    """Arbeitgeber-Umlagen: U1 (Krankheit), U2 (Mutterschaft),
    Insolvenzgeldumlage. Bemessung bis BBG (KV/PV bzw. RV/AV)."""
    p = jahr_params
    uml = p.get("umlagen", {})
    bbg_kvpv = _d(_param.wert(p, "bbg.kv_pv_monat", 5812.5))
    bbg_rvav = _d(_param.wert(p, "bbg.rv_av_monat", 8450.0))
    bmg = min(_d(entgelt), bbg_kvpv)
    bmg_rv = min(_d(entgelt), bbg_rvav)
    ergebnis = {}
    u1_cfg = uml.get("u1", {})
    satz = _d(u1_cfg.get("satz_standard", 2.1))
    for e in u1_cfg.get("saetze_nach_erstattung", []):
        if _d(e.get("erstattung", 80)) == _d(u1_erstattung):
            satz = _d(e.get("satz", satz))
            break
    ergebnis["u1"] = eur(bmg * satz / 100) if u1_erstattung else D(0)
    u2_cfg = uml.get("u2", {})
    ergebnis["u2"] = eur(bmg * _d(u2_cfg.get("satz", 0.44)) / 100) \
        if u2_teilnahme else D(0)
    ugl_cfg = uml.get("ugl", {})
    ergebnis["ugl"] = eur(bmg_rv * _d(ugl_cfg.get("satz", 0.15)) / 100) \
        if ugl_teilnahme else D(0)
    ergebnis["gesamt"] = ergebnis["u1"] + ergebnis["u2"] + ergebnis["ugl"]
    return ergebnis


# ------------------------------------------------- Unfallversicherung (BG)
def bg_beitrag(entgelt_jahr, jahr_params, gefahrtarifstelle=None,
               lahngruppe=None, beitragssatz_promille=None,
               min_jae=None, max_jae=None, betriebsnummer=""):
    """BG-Beitrag: JAE (begrenzt auf Min-/Höchst-JAE) × Beitragssatz (‰).

    gefahrtarifstelle/lahngruppe/betriebsnummer werden als Stammdaten
    geführt und in Meldungen/Dokumenten ausgewiesen; rechnerisch greift
    der Satz (Promille) der Gefahrtarifstelle."""
    satz = _d(beitragssatz_promille if beitragssatz_promille is not None
              else _param.wert(jahr_params, "unfallversicherung.default_satz_promille", 2.0))
    jae = _d(entgelt_jahr)
    if min_jae:
        jae = max(jae, _d(min_jae))
    if max_jae:
        jae = min(jae, _d(max_jae))
    return eur(jae * satz / 1000)


def arbeitgeber_gesamt(sv_erg, umlagen_erg, bg_jahr=None):
    """Gesamtpersonalkosten-Zeile: SV-AG + Umlagen (+ BG annualisiert)."""
    ag = sv_erg["sv_ag"] + umlagen_erg["gesamt"]
    return {"ag_sv": sv_erg["sv_ag"], "ag_umlagen": umlagen_erg["gesamt"],
            "ag_gesamt": ag,
            "bg_jahr": eur(bg_jahr) if bg_jahr is not None else None}
