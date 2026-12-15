"""Reine Datenlogik der frei konfigurierbaren Tabellen.

Keine Qt-Abhängigkeit: Formelauswertung und deutsche Werteformate
lassen sich ohne GUI prüfen und in weiteren Ansichten wiederverwenden.
Die bisherige API wird von ``tabs.tabellen_seite`` weitergereicht.
"""
from __future__ import annotations

import ast
import operator
import re

from core.format_de import fmt_eur

_TAUSEND = re.compile(r"\d{1,3}(?:\.\d{3})+")

# ------------------------------------------------------------------- Formeln
_BINAER = {
    ast.Add: operator.add, ast.Sub: operator.sub,
    ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNAER = {ast.UAdd: operator.pos, ast.USub: operator.neg,
          ast.Not: operator.not_}
_VERGLEICH = {ast.Eq: operator.eq, ast.NotEq: operator.ne,
              ast.Lt: operator.lt, ast.LtE: operator.le,
              ast.Gt: operator.gt, ast.GtE: operator.ge}
# Operatorknoten sind reine Syntax-Träger - sie müssen in der Prüfung
# zugelassen sein, sonst scheitert jeder noch so harmlose Ausdruck.
_OPERATOR_KNOTEN = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv,
                    ast.Mod, ast.Pow, ast.UAdd, ast.USub, ast.Not,
                    ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt, ast.LtE,
                    ast.Gt, ast.GtE)
_ZULASSIG = (ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp,
             ast.BoolOp, ast.Compare, ast.Call, ast.IfExp, ast.keyword,
             ast.Subscript, ast.Slice, ast.Tuple, ast.List) \
    + _OPERATOR_KNOTEN
_FUNKTIONEN = {"min": min, "max": max, "abs": abs, "round": round,
               "len": len, "sum": sum, "int": int, "float": float,
               "str": str}


class FormelFehler(ValueError):
    """Ausdruck abgelehnt (Syntax, verbotener Knoten, Laufzeitfehler)."""


class Formel:
    """Ein Ausdruck wie ``menge * vk_preis`` - sicher ausgewertet.

    Erlaubt: Zahlen, Text, Zeilenfelder (Namen), Rechen- und
    Vergleichsoperatoren, ``and/or/not``, ternäre Auswahl, Feldzugriff
    per ``[]`` und eine Weißliste von Funktionen. ABGELEHNT: Attribute
    (``.``), Importe, Lambdas, Komprehensions, dunder-Namen - der Nutzer
    tippt den Ausdruck, die Auswertung bleibt aber in dieser kleinen
    Schicht."""

    def __init__(self, ausdruck: str):
        if not isinstance(ausdruck, str) or not ausdruck.strip():
            raise FormelFehler("Ausdruck fehlt")
        self.ausdruck = ausdruck.strip()
        try:
            self._baum = ast.parse(self.ausdruck, mode="eval")
        except SyntaxError as exc:
            raise FormelFehler(
                f"Syntaxfehler in {self.ausdruck!r}: {exc.msg}") from None
        self._pruefen(self._baum.body)

    # ------------------------------------------------------------ Prüfung
    def _pruefen(self, knoten):
        if isinstance(knoten, ast.Attribute):
            raise FormelFehler(
                f"Zugriff mit '.' ist nicht erlaubt: {self.ausdruck!r}")
        if isinstance(knoten, (ast.Lambda, ast.ListComp, ast.DictComp,
                               ast.SetComp, ast.GeneratorExp, ast.Await,
                               ast.Yield, ast.NamedExpr)):
            raise FormelFehler(
                f"Konstrukt nicht erlaubt in {self.ausdruck!r}")
        if isinstance(knoten, ast.Name):
            if knoten.id.startswith("__"):
                raise FormelFehler(
                    f"Name {knoten.id!r} ist nicht erlaubt")
            return
        if isinstance(knoten, ast.Call):
            if not isinstance(knoten.func, ast.Name):
                raise FormelFehler(
                    "Aufgerufen werden dürfen nur die Funktionen "
                    + ", ".join(sorted(_FUNKTIONEN)))
            if knoten.func.id not in _FUNKTIONEN:
                raise FormelFehler(
                    f"Unbekannte Funktion {knoten.func.id!r}; erlaubt: "
                    + ", ".join(sorted(_FUNKTIONEN)))
            for a in knoten.args:
                if isinstance(a, ast.Starred):
                    raise FormelFehler("Argument-Ausbreitung (*) ist verboten")
                self._pruefen(a)
            for kw in knoten.keywords or []:
                if kw.arg is None:
                    raise FormelFehler("Argument-Ausbreitung ist verboten")
                self._pruefen(kw.value)
            return
        if not isinstance(knoten, _ZULASSIG):
            raise FormelFehler(
                f"Ausdrucksteil nicht erlaubt: {type(knoten).__name__} "
                f"in {self.ausdruck!r}")
        for kind in ast.iter_child_nodes(knoten):
            self._pruefen(kind)

    # ---------------------------------------------------------- Auswertung
    def wert(self, zeile: dict):
        """Wert für EINE Datenzeile; None bei fehlendem Feld."""
        try:
            return self._rechnen(self._baum.body, zeile)
        except FormelFehler:
            raise
        except ZeroDivisionError:
            raise FormelFehler(
                f"Division durch Null in {self.ausdruck!r}") from None
        except Exception as exc:               # noqa: BLE001
            raise FormelFehler(
                f"{self.ausdruck!r} nicht auswertbar: {exc}") from None

    def _rechnen(self, k, zeile):
        if isinstance(k, ast.Constant):
            return k.value
        if isinstance(k, ast.Name):
            return zeile.get(k.id)
        if isinstance(k, ast.BinOp):
            op = _BINAER.get(type(k.op))
            if op is None:
                raise FormelFehler(
                    f"Operator nicht erlaubt: {type(k.op).__name__}")
            links = self._rechnen(k.left, zeile)
            rechts = self._rechnen(k.right, zeile)
            if links is None or rechts is None:
                return None      # Feld fehlt: leer zeigen, nichts erfinden
            if isinstance(k.op, ast.Add) and isinstance(links, str) \
                    and isinstance(rechts, str):
                return links + rechts          # Text anhängen erlaubt
            return op(self._num(links), self._num(rechts))
        if isinstance(k, ast.UnaryOp):
            op = _UNAER.get(type(k.op))
            if op is None:
                raise FormelFehler(
                    f"Operator nicht erlaubt: {type(k.op).__name__}")
            v = self._rechnen(k.operand, zeile)
            if isinstance(k.op, ast.Not):
                return op(v)
            if v is None:
                return None
            return op(self._num(v))
        if isinstance(k, ast.BoolOp):
            werte = [self._rechnen(x, zeile) for x in k.values]
            if isinstance(k.op, ast.And):
                return all(werte)
            if isinstance(k.op, ast.Or):
                return any(werte)
            raise FormelFehler("Logikoperator nicht erlaubt")
        if isinstance(k, ast.Compare):
            links = self._rechnen(k.left, zeile)
            for op, rechts in zip(k.ops, k.comparators):
                fn = _VERGLEICH.get(type(op))
                if fn is None:
                    raise FormelFehler(
                        f"Vergleich nicht erlaubt: {type(op).__name__}")
                rechts_v = self._rechnen(rechts, zeile)
                if not fn(self._schluessel(links),
                          self._schluessel(rechts_v)):
                    return False
                links = rechts_v
            return True
        if isinstance(k, ast.IfExp):
            return self._rechnen(k.body, zeile) if self._rechnen(
                k.test, zeile) else self._rechnen(k.orelse, zeile)
        if isinstance(k, ast.Call):
            fn = _FUNKTIONEN[k.func.id]
            args = [self._rechnen(a, zeile) for a in k.args]
            kwargs = {kw.arg: self._rechnen(kw.value, zeile)
                      for kw in (k.keywords or [])}
            return fn(*args, **kwargs)
        if isinstance(k, ast.Subscript):
            basis = self._rechnen(k.value, zeile)
            if not isinstance(basis, dict):
                return None
            schluessel = self._rechnen(k.slice, zeile)
            return basis.get(schluessel)
        if isinstance(k, (ast.Tuple, ast.List)):
            return [self._rechnen(x, zeile) for x in k.elts]
        if isinstance(k, ast.Slice):
            return None
        raise FormelFehler(
            f"Ausdrucksteil nicht auswertbar: {type(k).__name__}")

    @staticmethod
    def _num(wert):
        """In eine Rechenzahl wandeln (Text nach deutschem Format)."""
        if isinstance(wert, bool):
            return 1 if wert else 0
        if isinstance(wert, (int, float)):
            return wert
        if wert is None:
            return 0
        return zahl(wert) or 0.0

    @staticmethod
    def _schluessel(wert):
        """Vergleichsschlüssel: Zahlen und Text nie direkt gegeneinander
        vergleichen (sonst TypeError im Ausdruck) - numerisch zuerst,
        danach Text. ``None`` wird dabei zum leeren bzw. Null-Wert."""
        if wert is None:
            return (1, 0.0, "")
        if isinstance(wert, bool):
            return (0, 1.0 if wert else 0.0, "")
        if isinstance(wert, (int, float)):
            return (0, float(wert), "")
        if isinstance(wert, str):
            n = zahl(wert)
            if n is not None:
                return (0, n, "")
            return (1, 0.0, wert.lower())
        return (1, 0.0, str(wert).lower())


# ------------------------------------------------------------------ Hilfen
def zahl(wert):
    """Zeichenkette/Text in eine Zahl (deutsches Format akzeptiert)."""
    if isinstance(wert, bool):
        return 1.0 if wert else 0.0
    if isinstance(wert, (int, float)):
        return float(wert)
    if wert is None:
        return None
    s = str(wert).strip().replace("€", "").replace("%", "").strip()
    if not s:
        return None
    vorzeichen = -1.0 if s.startswith("-") else 1.0
    s = s.lstrip("+-").strip()
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif _TAUSEND.fullmatch(s):
        s = s.replace(".", "")         # deutsche Tausendertrennung
    try:
        return vorzeichen * float(s)
    except ValueError:
        return None


def zahl_text(wert, typ="zahl"):
    """Zahl für die Anzeige (Währung mit zwei Nachkommastellen)."""
    if wert is None:
        return ""
    try:
        v = float(wert)
    except (TypeError, ValueError):
        return str(wert)
    if typ == "waehrung":
        return fmt_eur(v)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.2f}".replace(".", ",")


def datum_text(wert):
    """Datum für die Anzeige - Quellen liefern meist Textform."""
    if wert is None:
        return ""
    if hasattr(wert, "strftime"):
        return wert.strftime("%d.%m.%Y")
    return str(wert)


def anzeige_text(wert, typ="text"):
    """Text, wie die Zelle aussieht - auch für die Suche verwendet, damit
    '4,20' auch dann trifft, wenn der Rohwert 4.2 ist."""
    if typ in ("zahl", "waehrung"):
        return zahl_text(wert, typ)
    if typ == "bool":
        if wert in (True, 1, "1", "ja", "Ja"):
            return "Ja"
        if wert in (False, 0, "0", "nein", "Nein"):
            return "Nein"
        return ""
    if typ == "datum":
        return datum_text(wert)
    return "" if wert is None else str(wert)


def normalisiere_datum(text):
    """Datum auf 'JJJJ-MM-DD' (sortierbar) bringen; '' wenn nicht lesbar."""
    s = str(text or "").strip()
    if not s:
        return ""
    s = s.split(" ")[0].split("T")[0]
    for trenner in (".", "/", "-"):
        if trenner not in s:
            continue
        teile = [p for p in s.split(trenner) if p != ""]
        if len(teile) != 3:
            break
        a, b, c = teile
        try:
            if len(c) == 4 and len(a) <= 2:
                return f"{c}-{int(b):02d}-{int(a):02d}"
            if len(a) == 4:
                return f"{a}-{int(b):02d}-{int(c):02d}"
        except ValueError:
            break
        break
    return ""


