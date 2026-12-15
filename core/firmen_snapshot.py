# -*- coding: utf-8 -*-
"""Snapshot-Serialisierung von Firmenprofilen (unabhängig von Qt)."""
import base64
import os
import tempfile


def beleg_unternehmen(record):
    """Unternehmenszuordnung mit Rückfall auf den Aussteller älterer Belege."""
    return (record.get("unternehmen_profil")
            or (record.get("firma_snapshot") or {}).get("name") or "")


def firmenprofil_index(profile):
    """Resolve stable IDs and unambiguous names from legacy assignments."""
    profile = tuple(profile)
    index = {}
    for profil in profile:
        name = profil.get("profil_name")
        if not name:
            continue
        for wert in {name, profil.get("name"), profil.get("id"),
                     profil.get("uuid"), profil.get("uid")} - {None, ""}:
            key = str(wert).strip().casefold()
            index[key] = name if index.get(key, name) == name else None
    # An explicit profile name always outranks another firm's display name.
    index.update({p["profil_name"].strip().casefold(): p["profil_name"]
                  for p in profile if p.get("profil_name")})
    return index


def beleg_profilname(record, index):
    snapshot = record.get("firma_snapshot") or {}
    zuordnung = record.get("unternehmen_profil")
    if zuordnung:
        name = index.get(str(zuordnung).strip().casefold())
        if name:
            return name
        if snapshot.get("profil_name") != zuordnung:
            return None  # The old snapshot belongs to the source company.
    for wert in (snapshot.get("id"), snapshot.get("uuid"), snapshot.get("uid"),
                 snapshot.get("profil_name"), snapshot.get("name")):
        if wert and (name := index.get(str(wert).strip().casefold())):
            return name
    return None


def beleg_firma_aenderbar(record):
    """Kassenbelege und tatsächlich signierte Belege behalten den Aussteller."""
    typ = str(record.get("typ") or "").casefold()
    tse = record.get("tse")
    test_signatur = isinstance(tse, dict) and tse.get("simuliert") is True
    return (not record.get("kasse") and (not tse or test_signatur)
            and not typ.startswith(("kasse", "tse", "z-bon", "z-bericht")))


def beleg_firma_ersetzen(record, profil):
    vorher = record.get("firma_snapshot") or {}
    snapshot = dict(profil)
    if not snapshot.get("name"):
        snapshot["name"] = snapshot["profil_name"]
    if not snapshot.get("konten") and snapshot.get("iban"):
        snapshot["konten"] = [{"iban": snapshot["iban"], "bic": snapshot.get("bic", "")}]
    alte_zahlung = record.get("zahlung")
    if isinstance(alte_zahlung, dict):
        konten = (snapshot.get("konten") or []
                  if "Überweisung" in (alte_zahlung.get("methoden") or []) else [])
        record["zahlung"] = {**alte_zahlung, "konten": konten,
                             "primaer_iban": konten[0].get("iban") if konten else None}
    if record.get("reportlab_dokument_spec"):
        from integrations.reportlab_designer.beleg_context import firmenfelder_ersetzen
        record["reportlab_dokument_spec"] = firmenfelder_ersetzen(
            record["reportlab_dokument_spec"], vorher, snapshot, alte_zahlung, record.get("zahlung"))
    original_pdf = record.pop("reportlab_original_pdf", None)
    if original_pdf:
        record.setdefault("reportlab_original_pdf_vor_firmenwechsel", original_pdf)
    record["firma_snapshot"] = snapshot
    record["unternehmen_profil"] = snapshot["profil_name"]
    record["pdf_pfad"] = None


def company_data_to_storage(company_data):
    result = {k: v for k, v in company_data.items() if k != "logo_path"}
    logo_path = company_data.get("logo_path")
    if logo_path and os.path.exists(logo_path):
        with open(logo_path, "rb") as f:
            result["logo_b64"] = base64.b64encode(f.read()).decode("ascii")
        result["logo_ext"] = os.path.splitext(logo_path)[1] or ".png"
    else:
        result["logo_b64"] = None
        result["logo_ext"] = None
    return result


def storage_to_company_data(stored):
    company = {k: v for k, v in stored.items()
               if k not in ("logo_b64", "logo_ext", "profil_name")}
    logo_b64 = stored.get("logo_b64")
    logo_ext = stored.get("logo_ext") or ".png"
    logo_path = None
    if logo_b64:
        fd, tmp_path = tempfile.mkstemp(suffix=logo_ext)
        with os.fdopen(fd, "wb") as f:
            f.write(base64.b64decode(logo_b64))
        logo_path = tmp_path
    company["logo_path"] = logo_path
    return company


