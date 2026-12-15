"""Audit-/Änderungshistorie (Wrapper um core.payroll.daten.audit)."""
from core.payroll import daten as _daten


def log(typ, beschreibung, details=None, benutzer=""):
    return _daten.audit(typ, beschreibung, details, benutzer)


def laden(limit=200, persnr=None):
    return _daten.load_audit(limit=limit, persnr=persnr)
