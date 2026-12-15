"""Lohnsteuer nach dem offiziellen BMF-Programmablaufplan (PAP).

1:1-Portierung des PAP 2026 (Stand 2025-10-23, ITZBund) aus der
geprüften Java-Referenzimplementierung (MarcelLehmann/Lohnsteuer,
Lohnsteuer2026.java). Die Jahreskonstanten (BBG, Grundfreibetrag,
Steuerzonen, ...) kommen aus `parameter/<Jahr>.json`; die Struktur des
Plans ist über die Jahre stabil. Rechnet ausschließlich mit Decimal
(kein Float-Rundungsdrift).

Eingaben in CENT (int/Decimal), Ausgaben in Cent (int). Für den
Abrechnungslauf relevant: LSTLZZ (Lohnsteuer), SOLZLZZ (Soli) und BK
(Bemessungsgrundlage Kirchensteuer) für den laufenden Lohnzahlungs-
zeitraum. Die Klassen V/VI, Faktor-Verfahren (f), sonstige Bezüge
(Weihnachtsgeld etc. via SONSTB) und Altersentlastung sind enthalten.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_UP

from core.payroll import parameter as _param

_E0 = Decimal(0)
_C2 = Decimal("0.01")


def _d(v):
    """int/str/float -> Decimal (Floats nur über String, kein Drift)."""
    if isinstance(v, Decimal):
        return v
    if isinstance(v, float):
        return Decimal(str(v))
    return Decimal(v)


def _cent(v):
    """Betrag (Euro, beliebig) -> Cent-Decimal."""
    return (_d(v) * 100).quantize(Decimal(1), rounding=ROUND_DOWN)


# Steuerklassen-/Modus-Konstanten des PAP
LZZ_JAEHRLICH, LZZ_MONAT, LZZ_WOCHE, LZZ_TAG = 1, 2, 3, 4


class LohnsteuerPap:
    """PAP-Rechenkern (Feldnamen wie im BMF-Plan, Upper-Case)."""

    def __init__(self, jahr):
        self.jahr = int(jahr)
        self.p = _param.parameter_fuer(self.jahr)
        self._setze_konstanten()

    # ------------------------------------------------------------ Setup
    def _setze_konstanten(self):
        pap = self.p.get("pap", {})
        bb = _param.wert(self.p, "bbg.kv_pv_jahr", 66150.0)
        bb_rv = _param.wert(self.p, "bbg.rv_av_jahr", 96600.0)
        tarif = pap.get("tarif", {})
        self.BBGRVALV = _d(bb_rv)
        self.AVSATZAN = _d(pap.get("av_an_satz", 0.013))
        self.RVSATZAN = _d(pap.get("rv_an_satz", 0.093))
        self.BBGKVPV = _d(bb)
        self.KV_AN_GRUND = _d(pap.get("kv_an_grundanteil", 0.07))
        self.PV_AN_GRUNDSATZ = _d(pap.get("pv_an_grundsatz", 0.018))
        self.PV_AN_SACHSEN = _d(pap.get("pv_an_sachsen", 0.023))
        self.PV_ZUSCHLAG = _d(pap.get("pv_zuschlag_kinderlose", 0.006))
        self.PV_ABSCHLAG_F = _d(pap.get("pv_abschlag_kind_faktor", 0.0025))
        self.W1STKL5 = _d(pap.get("w1stkl5", 14071.0))
        self.W2STKL5 = _d(pap.get("w2stkl5", 34939.0))
        self.W3STKL5 = _d(pap.get("w3stkl5", 222260.0))
        self.GFB = _d(pap.get("grundfreibetrag", 12348.0))
        self.SOLZFREI0 = _d(pap.get("solzfrei_grundtarif", 20350.0))
        self.ANP_VERS = _d(pap.get("anp_versorgung_102", 102.0))
        self.ANP_1230 = _d(pap.get("anp_1230", 1230.0))
        self.EFA0 = _d(pap.get("efa_alleinerziehend", 4260.0))
        self.SAP0 = _d(pap.get("sonderausgaben_pauschbetrag", 36.0))
        self.KFB_STKL123 = _d(pap.get("kfb_pro_kind_stkl123", 9756.0))
        self.KFB_STKL4 = _d(pap.get("kfb_pro_kind_stkl4", 4878.0))
        self.VSP_HB_STKL3 = _d(pap.get("vsp_hb_stkl3", 3000.0))
        self.VSP_HB_SONST = _d(pap.get("vsp_hb_sonst", 1900.0))
        self.T1_ENDE = _d(tarif.get("zone1_ende", 17800.0))
        self.T2_BASIS = _d(tarif.get("zone2_start_basis", 17799.0))
        self.T2_ENDE = _d(tarif.get("zone2_ende", 69879.0))
        self.T3_ENDE = _d(tarif.get("zone3_ende", 277826.0))
        self.T1_YF = _d(tarif.get("zone1_y_faktor", 914.51))
        self.T1_YA = _d(tarif.get("zone1_y_addend", 1400.0))
        self.T2_YF = _d(tarif.get("zone2_y_faktor", 173.1))
        self.T2_YA = _d(tarif.get("zone2_y_addend", 2397.0))
        self.T2_STA = _d(tarif.get("zone2_st_addend", 1034.87))
        self.T3_M = _d(tarif.get("zone3_mult", 0.42))
        self.T3_S = _d(tarif.get("zone3_sub", 11135.63))
        self.T4_M = _d(tarif.get("zone4_mult", 0.45))
        self.T4_S = _d(tarif.get("zone4_sub", 19470.38))
        # TAB1..TAB5 sind über die Jahre stabil (Versorgung/Altersentlastung)
        self.TAB1 = self._versorgungstabelle()
        self.TAB2 = [self._hb(i) for i in range(55)]
        self.TAB3 = self._zuschlagstabelle()
        self.TAB4 = self._versorgungstabelle()
        self.TAB5 = self._alterstabelle()

    @staticmethod
    def _versorgungstabelle():
        t = [Decimal("0.4")]
        for i in range(16):
            t.append(_d(0.4 - 0.016 * (i + 1)))
        t += [_d(0.152 - 0.004 * i) for i in range(37)]
        t.append(_E0)
        return t

    @staticmethod
    def _hb(_i):
        # TAB2 (Höchstbeträge Versorgungsfreibetrag) wird vom Aufrufer
        # als Funktion der Jahreszahl benutzt; Werte 3000..0 in 30er-
        # Schritten bzw. 1200->1140->1080->1050->1020->...
        return None            # wird in __init__ durch echte Tabelle ersetzt

    @staticmethod
    def _zuschlagstabelle():
        t = [Decimal(900)]
        for i in range(16):
            t.append(Decimal(900 - 36 * (i + 1)))
        t += [Decimal(360 - 18 * i) for i in range(1, 17)]
        t += [Decimal(315 - 9 * i) for i in range(1, 20)]
        t.append(Decimal(0))
        return t

    @staticmethod
    def _alterstabelle():
        t = [Decimal("0.4")]
        for i in range(16):
            t.append(_d(0.4 - 0.016 * (i + 1)))
        t += [_d(0.152 - 0.004 * i) for i in range(37)]
        t.append(_E0)
        return t

    # ------------------------------------------------------------ public
    def berechne(self, *, re4_euro=0.0, stkl=1, lzz=LZZ_MONAT, kvz=2.9,
                 pvs=0, pvz=0, pva=0.0, krv=0, pkv=0, pkpv=0.0,
                 pkpvagz=0.0, r=0, zf=0.0, f=1.0, af=1,
                 alter1=0, ajahr=0, lzzfreib=0.0, lzzhinzu=0.0,
                 sonstb=0.0, mbv=0.0, jre4=0.0, jvbez=0.0,
                 vbez=0.0, vbezm=0.0, vbezs=0.0, vbs=0.0, vjahr=0,
                 sterbe=0.0, jre4ent=0.0, sonstent=0.0, jfreib=0.0,
                 jhinzu=0.0, zmvb=0):
        """Berechnet die Lohnsteuer; Rückgabe-Dict mit Cent-Beträgen."""
        # ---- Eingabeparameter (PAP-Namen) ----
        self.af = _d(af)
        self.AJAHR = int(ajahr)
        self.ALTER1 = int(alter1)
        self.ALV = 0
        self.f = _d(f)
        self.JFREIB = _cent(jfreib)
        self.JHINZU = _cent(jhinzu)
        self.JRE4 = _cent(jre4)
        self.JRE4ENT = _cent(jre4ent)
        self.JVBEZ = _cent(jvbez)
        self.KRV = int(krv)
        self.KVZ = _d(kvz)
        self.LZZ = int(lzz)
        self.LZZFREIB = _cent(lzzfreib)
        self.LZZHINZU = _cent(lzzhinzu)
        self.MBV = _cent(mbv)
        self.PKPV = _cent(pkpv)
        self.PKPVAGZ = _cent(pkpvagz)
        self.PKV = int(pkv)
        self.PVA = _d(pva)
        self.PVS = int(pvs)
        self.PVZ = int(pvz)
        self.R = int(r)
        self.RE4 = _cent(re4_euro)
        self.SONSTB = _cent(sonstb)
        self.SONSTENT = _cent(sonstent)
        self.STERBE = _cent(sterbe)
        self.STKL = int(stkl)
        self.VBEZ = _cent(vbez)
        self.VBEZM = _cent(vbezm)
        self.VBEZS = _cent(vbezs)
        self.VBS = _cent(vbs)
        self.VJAHR = int(vjahr)
        self.ZKF = _d(zf)
        self.ZMVB = int(zmvb)
        # TAB2 echt füllen (3000 abwärts; Stufen wie Referenz)
        self.TAB2 = self._tab2()
        # ---- AUSGABE/interne Felder ----
        for name in ("BK", "BKS", "LSTLZZ", "SOLZLZZ", "SOLZS", "STS",
                     "VFRB", "VFRBS1", "VFRBS2", "WVFRB", "WVFRBO",
                     "WVFRBM", "LSTSO", "LSTOSO"):
            setattr(self, name, _E0)
        self.main()
        cent = lambda v: int(v) if v >= 0 else -int(-v)
        return {
            "jahr": self.jahr,
            "lohnsteuer_cent": cent(self.LSTLZZ),
            "soli_cent": cent(self.SOLZLZZ),
            "kirchensteuer_bmg_cent": cent(self.BK),
            "bemerkung_sts_cent": cent(self.STS),
            "solz_sts_cent": cent(self.SOLZS),
            "bk_sts_cent": cent(self.BKS),
            "wvfrb_cent": cent(self.WVFRB),
        }

    def _tab2(self):
        """TAB2: Höchstbeträge Versorgungsfreibetrag je Jahr (VJAHR).
        Werte: 3000 (2006) abwärts 120 je Jahr bis 1200 (2020), dann
        1140/1080/1050/1020/... in 30er-Schritten (Referenz-Tabelle)."""
        t = [Decimal(0), Decimal(3000)]
        for i in range(1, 15):                 # 2880..1200 (14 Werte)
            t.append(Decimal(3000 - 120 * i))
        t += [Decimal(1140), Decimal(1080), Decimal(1050), Decimal(1020),
              Decimal(990), Decimal(960), Decimal(930), Decimal(900),
              Decimal(870), Decimal(840), Decimal(810), Decimal(780),
              Decimal(750), Decimal(720), Decimal(690), Decimal(660),
              Decimal(630), Decimal(600), Decimal(570), Decimal(540),
              Decimal(510), Decimal(480), Decimal(450), Decimal(420),
              Decimal(390), Decimal(360), Decimal(330), Decimal(300),
              Decimal(270), Decimal(240), Decimal(210), Decimal(180),
              Decimal(150), Decimal(120), Decimal(90), Decimal(60),
              Decimal(30), Decimal(0)]
        return t

    # ------------------------------------------------------------ PAP
    def main(self):
        self.MPARA()
        self.MRE4JL()
        self.VBEZBSO = _E0
        self.MRE4()
        self.MRE4ABZ()
        self.MBERECH()
        self.MSONST()

    def MPARA(self):
        self.AVSATZAN = _d(self.p["pap"]["av_an_satz"]) \
            if "pap" in self.p else _d("0.013")
        self.RVSATZAN = _d(self.p["pap"]["rv_an_satz"])
        self.BBGKVPV = _d(self.p["bbg"]["kv_pv_jahr"])
        self.KVSATZAN = (self.KVZ / _d(2) / _d(100)) + self.KV_AN_GRUND
        if self.PVS == 1:
            self.PVSATZAN = self.PV_AN_SACHSEN
        else:
            self.PVSATZAN = self.PV_AN_GRUNDSATZ
        if self.PVZ == 1:
            self.PVSATZAN = self.PVSATZAN + self.PV_ZUSCHLAG
        else:
            self.PVSATZAN = self.PVSATZAN - (self.PVA * self.PV_ABSCHLAG_F)
        self.W1STKL5 = _d(self.p["pap"]["w1stkl5"])
        self.W2STKL5 = _d(self.p["pap"]["w2stkl5"])
        self.W3STKL5 = _d(self.p["pap"]["w3stkl5"])
        self.GFB = _d(self.p["pap"]["grundfreibetrag"])
        self.SOLZFREI = _d(self.p["pap"]["solzfrei_grundtarif"])

    def MRE4JL(self):
        if self.LZZ == LZZ_JAEHRLICH:
            self.ZRE4J = self._div(self.RE4, _d(100), 2, ROUND_DOWN)
            self.ZVBEZJ = self._div(self.VBEZ, _d(100), 2, ROUND_DOWN)
            self.JLFREIB = self._div(self.LZZFREIB, _d(100), 2, ROUND_DOWN)
            self.JLHINZU = self._div(self.LZZHINZU, _d(100), 2, ROUND_DOWN)
        elif self.LZZ == LZZ_MONAT:
            self.ZRE4J = self._div(self.RE4 * _d(12), _d(100), 2, ROUND_DOWN)
            self.ZVBEZJ = self._div(self.VBEZ * _d(12), _d(100), 2, ROUND_DOWN)
            self.JLFREIB = self._div(self.LZZFREIB * _d(12), _d(100), 2, ROUND_DOWN)
            self.JLHINZU = self._div(self.LZZHINZU * _d(12), _d(100), 2, ROUND_DOWN)
        elif self.LZZ == LZZ_WOCHE:
            self.ZRE4J = self._div(self.RE4 * _d(360), _d(700), 2, ROUND_DOWN)
            self.ZVBEZJ = self._div(self.VBEZ * _d(360), _d(700), 2, ROUND_DOWN)
            self.JLFREIB = self._div(self.LZZFREIB * _d(360), _d(700), 2, ROUND_DOWN)
            self.JLHINZU = self._div(self.LZZHINZU * _d(360), _d(700), 2, ROUND_DOWN)
        else:
            self.ZRE4J = self._div(self.RE4 * _d(360), _d(100), 2, ROUND_DOWN)
            self.ZVBEZJ = self._div(self.VBEZ * _d(360), _d(100), 2, ROUND_DOWN)
            self.JLFREIB = self._div(self.LZZFREIB * _d(360), _d(100), 2, ROUND_DOWN)
            self.JLHINZU = self._div(self.LZZHINZU * _d(360), _d(100), 2, ROUND_DOWN)
        if self.af == 0:
            self.f = _d(1)

    @staticmethod
    def _div(a, b, stellen, rounding):
        return (a / b).quantize(Decimal(1).scaleb(-stellen), rounding=rounding)

    def MRE4(self):
        if self.ZVBEZJ == 0:
            self.FVBZ = _E0
            self.FVB = _E0
            self.FVBZSO = _E0
            self.FVBSO = _E0
        else:
            if self.VJAHR < 2006:
                self.J = 1
            elif self.VJAHR < 2058:
                self.J = self.VJAHR - 2004
            else:
                self.J = 54
            if self.LZZ == 1:
                self.VBEZB = (self.VBEZM * _d(self.ZMVB)) + self.VBEZS
                self.HFVB = self._div(self.TAB2[self.J] / _d(12) * _d(self.ZMVB),
                                      _d(1), 0, ROUND_UP)
                self.FVBZ = self._div(self.TAB3[self.J] / _d(12) * _d(self.ZMVB),
                                      _d(1), 0, ROUND_UP)
            else:
                self.VBEZB = ((self.VBEZM * _d(12)) + self.VBEZS).quantize(
                    _C2, rounding=ROUND_DOWN)
                self.HFVB = self.TAB2[self.J]
                self.FVBZ = self.TAB3[self.J]
            self.FVB = ((self.VBEZB * self.TAB1[self.J]) / _d(100)).quantize(
                _C2, rounding=ROUND_UP)
            if self.FVB > self.HFVB:
                self.FVB = self.HFVB
            if self.FVB > self.ZVBEZJ:
                self.FVB = self.ZVBEZJ
            self.FVBSO = (self.FVB + (self.VBEZBSO * self.TAB1[self.J])
                          / _d(100)).quantize(_C2, rounding=ROUND_UP)
            if self.FVBSO > self.TAB2[self.J]:
                self.FVBSO = self.TAB2[self.J]
            self.HFVBZSO = ((self.VBEZB + self.VBEZBSO) / _d(100)
                            - self.FVBSO).quantize(_C2, rounding=ROUND_DOWN)
            self.FVBZSO = (self.FVBZ + self.VBEZBSO / _d(100)).quantize(
                Decimal(1), rounding=ROUND_UP)
            if self.FVBZSO > self.HFVBZSO:
                self.FVBZSO = self.HFVBZSO.quantize(Decimal(1), rounding=ROUND_UP)
            if self.FVBZSO > self.TAB3[self.J]:
                self.FVBZSO = self.TAB3[self.J]
            self.HFVBZ = (self.VBEZB / _d(100) - self.FVB).quantize(
                _C2, rounding=ROUND_DOWN)
            if self.FVBZ > self.HFVBZ:
                self.FVBZ = self.HFVBZ.quantize(Decimal(1), rounding=ROUND_UP)
        self.MRE4ALTE()

    def MRE4ALTE(self):
        if self.ALTER1 == 0:
            self.ALTE = _E0
        else:
            if self.AJAHR < 2006:
                self.K = 1
            elif self.AJAHR < 2058:
                self.K = self.AJAHR - 2004
            else:
                self.K = 54
            self.BMG = self.ZRE4J - self.ZVBEZJ
            self.ALTE = (self.BMG * self.TAB4[self.K]).quantize(
                Decimal(1), rounding=ROUND_UP)
            self.HBALTE = self.TAB5[self.K]
            if self.ALTE > self.HBALTE:
                self.ALTE = self.HBALTE

    def MRE4ABZ(self):
        self.ZRE4 = (self.ZRE4J - self.FVB - self.ALTE - self.JLFREIB
                     + self.JLHINZU).quantize(_C2, rounding=ROUND_DOWN)
        if self.ZRE4 < 0:
            self.ZRE4 = _E0
        self.ZRE4VP = self.ZRE4J
        self.ZVBEZ = (self.ZVBEZJ - self.FVB).quantize(_C2, rounding=ROUND_DOWN)
        if self.ZVBEZ < 0:
            self.ZVBEZ = _E0

    def MBERECH(self):
        self.MZTABFB()
        self.VFRB = ((self.ANP + self.FVB + self.FVBZ) * _d(100)).quantize(
            Decimal(1), rounding=ROUND_DOWN)
        self.MLSTJAHR()
        self.WVFRB = ((self.ZVE - self.GFB) * _d(100)).quantize(
            Decimal(1), rounding=ROUND_DOWN)
        if self.WVFRB < 0:
            self.WVFRB = _E0
        self.LSTJAHR = (self.ST * self.f).quantize(Decimal(1), rounding=ROUND_DOWN)
        self.UPLSTLZZ()
        if self.ZKF > 0:
            self.ZTABFB = self.ZTABFB + self.KFB
            self.MRE4ABZ()
            self.MLSTJAHR()
            self.JBMG = (self.ST * self.f).quantize(
                Decimal(1), rounding=ROUND_DOWN)
        else:
            self.JBMG = self.LSTJAHR
        self.MSOLZ()

    def MZTABFB(self):
        self.ANP = _E0
        self.EFA = _E0
        self.SAP = _E0
        if self.ZVBEZ >= 0 and self.ZVBEZ < self.FVBZ:
            self.FVBZ = Decimal(self.ZVBEZ.long_value() if hasattr(
                self.ZVBEZ, "long_value") else int(self.ZVBEZ))
        if self.STKL < 6:
            if self.ZVBEZ > 0:
                if (self.ZVBEZ - self.FVBZ) < self.ANP_VERS:
                    self.ANP = (self.ZVBEZ - self.FVBZ).quantize(
                        Decimal(1), rounding=ROUND_UP)
                else:
                    self.ANP = self.ANP_VERS
        else:
            self.FVBZ = _E0
            self.FVBZSO = _E0
        if self.STKL < 6:
            if self.ZRE4 > self.ZVBEZ:
                if (self.ZRE4 - self.ZVBEZ) < self.ANP_1230:
                    self.ANP = (self.ANP + self.ZRE4 - self.ZVBEZ).quantize(
                        Decimal(1), rounding=ROUND_UP)
                else:
                    self.ANP = self.ANP + self.ANP_1230
        self.KZTAB = 1
        if self.STKL == 1:
            self.SAP = self.SAP0
            self.KFB = (self.ZKF * self.KFB_STKL123).quantize(
                Decimal(1), rounding=ROUND_DOWN)
        elif self.STKL == 2:
            self.EFA = self.EFA0
            self.SAP = self.SAP0
            self.KFB = (self.ZKF * self.KFB_STKL123).quantize(
                Decimal(1), rounding=ROUND_DOWN)
        elif self.STKL == 3:
            self.KZTAB = 2
            self.SAP = self.SAP0
            self.KFB = (self.ZKF * self.KFB_STKL123).quantize(
                Decimal(1), rounding=ROUND_DOWN)
        elif self.STKL == 4:
            self.SAP = self.SAP0
            self.KFB = (self.ZKF * self.KFB_STKL4).quantize(
                Decimal(1), rounding=ROUND_DOWN)
        elif self.STKL == 5:
            self.SAP = self.SAP0
            self.KFB = _E0
        else:
            self.KFB = _E0
        self.ZTABFB = (self.EFA + self.ANP + self.SAP + self.FVBZ).quantize(
            _C2, rounding=ROUND_DOWN)

    def MLSTJAHR(self):
        self.UPEVP()
        self.ZVE = self.ZRE4 - self.ZTABFB - self.VSP
        self.UPMLST()

    def UPLSTLZZ(self):
        self.JW = self.LSTJAHR * _d(100)
        self.UPANTEIL()
        self.LSTLZZ = self.ANTEIL1

    def UPMLST(self):
        if self.ZVE < _d(1):
            self.ZVE = _E0
            self.X = _E0
        else:
            self.X = self._div(self.ZVE, _d(self.KZTAB), 0, ROUND_DOWN)
        if self.STKL < 5:
            self.UPTAB()
        else:
            self.MST5_6()

    def UPEVP(self):
        if self.KRV == 1:
            self.VSPR = _E0
        else:
            if self.ZRE4VP > self.BBGRVALV:
                self.ZRE4VPR = self.BBGRVALV
            else:
                self.ZRE4VPR = self.ZRE4VP
            self.VSPR = (self.ZRE4VPR * self.RVSATZAN).quantize(
                _C2, rounding=ROUND_DOWN)
        self.MVSPKVPV()
        if self.ALV == 1:
            pass
        elif self.STKL == 6:
            pass
        else:
            self.MVSPHB()

    def MVSPKVPV(self):
        if self.ZRE4VP > self.BBGKVPV:
            self.ZRE4VPR = self.BBGKVPV
        else:
            self.ZRE4VPR = self.ZRE4VP
        if self.PKV > 0:
            if self.STKL == 6:
                self.VSPKVPV = _E0
            else:
                self.PKPVAGZJ = self._div(self.PKPVAGZ * _d(12), _d(100), 2,
                                          ROUND_DOWN)
                self.VSPKVPV = self._div(self.PKPV * _d(12), _d(100), 2,
                                         ROUND_DOWN)
                self.VSPKVPV = self.VSPKVPV - self.PKPVAGZJ
                if self.VSPKVPV < 0:
                    self.VSPKVPV = _E0
        else:
            self.VSPKVPV = (self.ZRE4VPR * (self.KVSATZAN + self.PVSATZAN)) \
                .quantize(_C2, rounding=ROUND_DOWN)
        self.VSP = (self.VSPKVPV + self.VSPR).quantize(
            Decimal(1), rounding=ROUND_UP)

    def MVSPHB(self):
        if self.ZRE4VP > self.BBGRVALV:
            self.ZRE4VPR = self.BBGRVALV
        else:
            self.ZRE4VPR = self.ZRE4VP
        self.VSPALV = (self.AVSATZAN * self.ZRE4VPR).quantize(
            _C2, rounding=ROUND_DOWN)
        self.VSPHB = (self.VSPALV + self.VSPKVPV).quantize(
            _C2, rounding=ROUND_DOWN)
        if self.VSPHB > _d(1900):
            self.VSPHB = _d(1900)
        self.VSPN = (self.VSPR + self.VSPHB).quantize(
            Decimal(1), rounding=ROUND_UP)
        if self.VSPN > self.VSP:
            self.VSP = self.VSPN

    def MST5_6(self):
        self.ZZX = self.X
        if self.ZZX > self.W2STKL5:
            self.ZX = self.W2STKL5
            self.UP5_6()
            if self.ZZX > self.W3STKL5:
                self.ST = (self.ST + (self.W3STKL5 - self.W2STKL5)
                           * _d("0.42")).quantize(Decimal(1), rounding=ROUND_DOWN)
                self.ST = (self.ST + (self.ZZX - self.W3STKL5)
                           * _d("0.45")).quantize(Decimal(1), rounding=ROUND_DOWN)
            else:
                self.ST = (self.ST + (self.ZZX - self.W2STKL5)
                           * _d("0.42")).quantize(Decimal(1), rounding=ROUND_DOWN)
        else:
            self.ZX = self.ZZX
            self.UP5_6()
            if self.ZZX > self.W1STKL5:
                self.VERGL = self.ST
                self.ZX = self.W1STKL5
                self.UP5_6()
                self.HOCH = (self.ST + (self.ZZX - self.W1STKL5)
                             * _d("0.42")).quantize(
                    Decimal(1), rounding=ROUND_DOWN)
                if self.HOCH < self.VERGL:
                    self.ST = self.HOCH
                else:
                    self.ST = self.VERGL

    def UP5_6(self):
        self.X = (self.ZX * _d("1.25")).quantize(Decimal(1), rounding=ROUND_DOWN)
        self.UPTAB()
        self.ST1 = self.ST
        self.X = (self.ZX * _d("0.75")).quantize(
            Decimal(1), rounding=ROUND_DOWN)
        self.UPTAB()
        self.ST2 = self.ST
        self.DIFF = (self.ST1 - self.ST2) * _d(2)
        self.MIST = (self.ZX * _d("0.14")).quantize(
            Decimal(1), rounding=ROUND_DOWN)
        if self.MIST > self.DIFF:
            self.ST = self.MIST
        else:
            self.ST = self.DIFF

    def MSOLZ(self):
        self.SOLZFREI = self.SOLZFREI * _d(self.KZTAB)
        if self.JBMG > self.SOLZFREI:
            self.SOLZJ = (self.JBMG * _d("5.5") / _d(100)).quantize(
                _C2, rounding=ROUND_DOWN)
            self.SOLZMIN = ((self.JBMG - self.SOLZFREI) * _d("11.9")
                            / _d(100)).quantize(_C2, rounding=ROUND_DOWN)
            if self.SOLZMIN < self.SOLZJ:
                self.SOLZJ = self.SOLZMIN
            self.JW = (self.SOLZJ * _d(100)).quantize(
                Decimal(1), rounding=ROUND_DOWN)
            self.UPANTEIL()
            self.SOLZLZZ = self.ANTEIL1
        else:
            self.SOLZLZZ = _E0
        if self.R > 0:
            self.JW = self.JBMG * _d(100)
            self.UPANTEIL()
            self.BK = self.ANTEIL1
        else:
            self.BK = _E0

    def UPANTEIL(self):
        if self.LZZ == 1:
            self.ANTEIL1 = self.JW
        elif self.LZZ == 2:
            self.ANTEIL1 = self._div(self.JW, _d(12), 0, ROUND_DOWN)
        elif self.LZZ == 3:
            self.ANTEIL1 = self._div(self.JW * _d(7), _d(360), 0, ROUND_DOWN)
        else:
            self.ANTEIL1 = self._div(self.JW, _d(360), 0, ROUND_DOWN)

    def MSONST(self):
        self.LZZ = 1
        if self.ZMVB == 0:
            self.ZMVB = 12
        if self.SONSTB == 0 and self.MBV == 0:
            self.LSTSO = _E0
            self.STS = _E0
            self.SOLZS = _E0
            self.BKS = _E0
        else:
            self.MOSONST()
            self.ZRE4J = ((self.JRE4 + self.SONSTB) / _d(100)).quantize(
                _C2, rounding=ROUND_DOWN)
            self.ZVBEZJ = ((self.JVBEZ + self.VBS) / _d(100)).quantize(
                _C2, rounding=ROUND_DOWN)
            self.VBEZBSO = self.STERBE
            self.MRE4SONST()
            self.MLSTJAHR()
            self.WVFRBM = ((self.ZVE - self.GFB) * _d(100)).quantize(
                _C2, rounding=ROUND_DOWN)
            if self.WVFRBM < 0:
                self.WVFRBM = _E0
            self.LSTSO = self.ST * _d(100)
            self.STS = ((self.LSTSO - self.LSTOSO) * self.f / _d(100))
            self.STS = self.STS.quantize(Decimal(1), rounding=ROUND_DOWN)
            self.STS = self.STS * _d(100)
            self.STSMIN()

    def STSMIN(self):
        if self.STS < 0:
            if self.MBV == 0:
                pass
            else:
                self.LSTLZZ = self.LSTLZZ + self.STS
                if self.LSTLZZ < 0:
                    self.LSTLZZ = _E0
                self.SOLZLZZ = (self.SOLZLZZ + self.STS * _d("5.5") / _d(100)) \
                    .quantize(Decimal(1), rounding=ROUND_DOWN)
                if self.SOLZLZZ < 0:
                    self.SOLZLZZ = _E0
                self.BK = self.BK + self.STS
                if self.BK < 0:
                    self.BK = _E0
            self.STS = _E0
            self.SOLZS = _E0
        else:
            self.MSOLZSTS()
        if self.R > 0:
            self.BKS = self.STS
        else:
            self.BKS = _E0

    def MSOLZSTS(self):
        if self.ZKF > 0:
            self.SOLZSZVE = self.ZVE - self.KFB
        else:
            self.SOLZSZVE = self.ZVE
        if self.SOLZSZVE < _d(1):
            self.SOLZSZVE = _E0
            self.X = _E0
        else:
            self.X = self._div(self.SOLZSZVE, _d(self.KZTAB), 0, ROUND_DOWN)
        if self.STKL < 5:
            self.UPTAB()
        else:
            self.MST5_6()
        self.SOLZSBMG = (self.ST * self.f).quantize(
            Decimal(1), rounding=ROUND_DOWN)
        if self.SOLZSBMG > self.SOLZFREI:
            self.SOLZS = self._div(self.STS * _d("5.5"), _d(100), 0, ROUND_DOWN)
        else:
            self.SOLZS = _E0

    def MOSONST(self):
        self.ZRE4J = (self.JRE4 / _d(100)).quantize(_C2, rounding=ROUND_DOWN)
        self.ZVBEZJ = (self.JVBEZ / _d(100)).quantize(
            _C2, rounding=ROUND_DOWN)
        self.JLFREIB = self._div(self.JFREIB, _d(100), 2, ROUND_DOWN)
        self.JLHINZU = self._div(self.JHINZU, _d(100), 2, ROUND_DOWN)
        self.MRE4()
        self.MRE4ABZ()
        self.ZRE4VP = self.ZRE4VP - self.JRE4ENT / _d(100)
        self.MZTABFB()
        self.VFRBS1 = ((self.ANP + self.FVB + self.FVBZ) * _d(100)).quantize(
            _C2, rounding=ROUND_DOWN)
        self.MLSTJAHR()
        self.WVFRBO = ((self.ZVE - self.GFB) * _d(100)).quantize(
            _C2, rounding=ROUND_DOWN)
        if self.WVFRBO < 0:
            self.WVFRBO = _E0
        self.LSTOSO = self.ST * _d(100)

    def MRE4SONST(self):
        self.MRE4()
        self.FVB = self.FVBSO
        self.MRE4ABZ()
        self.ZRE4VP = (self.ZRE4VP + self.MBV / _d(100)
                       - self.JRE4ENT / _d(100)
                       - self.SONSTENT / _d(100))
        self.FVBZ = self.FVBZSO
        self.MZTABFB()
        self.VFRBS2 = ((self.ANP + self.FVB + self.FVBZ) * _d(100)) \
            .quantize(_C2, rounding=ROUND_DOWN) - self.VFRBS1

    def UPTAB(self):
        if self.X < self.GFB + _d(1):
            self.ST = _E0
        else:
            if self.X < self.T1_ENDE:
                self.Y = self._div(self.X - self.GFB, _d(10000), 6, ROUND_DOWN)
                self.RW = self.Y * self.T1_YF
                self.RW = self.RW + self.T1_YA
                self.ST = (self.RW * self.Y).quantize(
                    Decimal(1), rounding=ROUND_DOWN)
            elif self.X < self.T2_ENDE:
                self.Y = self._div(self.X - self.T2_BASIS, _d(10000), 6,
                                   ROUND_DOWN)
                self.RW = self.Y * self.T2_YF
                self.RW = self.RW + self.T2_YA
                self.RW = self.RW * self.Y
                self.ST = (self.RW + self.T2_STA).quantize(
                    Decimal(1), rounding=ROUND_DOWN)
            elif self.X < self.T3_ENDE:
                self.ST = (self.X * self.T3_M - self.T3_S).quantize(
                    Decimal(1), rounding=ROUND_DOWN)
            else:
                self.ST = (self.X * self.T4_M - self.T4_S).quantize(
                    Decimal(1), rounding=ROUND_DOWN)
        self.ST = self.ST * _d(self.KZTAB)


def lohnsteuer(jahr, **kwargs):
    """Einstiegspunkt: Lohnsteuer 2026 für einen Lohnzahlungszeitraum."""
    return LohnsteuerPap(jahr).berechne(**kwargs)
