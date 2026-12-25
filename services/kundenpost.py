"""Lesender Abruf der Nachrichten eines Kunden im Firmenpostfach."""
from email import policy
from email.parser import BytesParser
import re

from core import reisevertrag, storage
from services.reise_kommunikation import _konto
from services.reiseplanung_postfach import imap_reiseplanung

_ADRESSE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+")


def kundenliste(profil, kunden):
    name = profil["profil_name"]
    return sorted((k for k in kunden if k.get("kundennr") and not k.get("archiviert")
                   and (k.get("unternehmen_profil") == name or k.get("unternehmensuebergreifend"))),
                  key=lambda k: str(k.get("name", "")).casefold())


def kundenpost(profil, kunde, *, transport=imap_reiseplanung):
    adresse = str(kunde.get("email") or "").strip().casefold()
    if not _ADRESSE.fullmatch(adresse):
        raise ValueError("Für diesen Kunden fehlt eine gültige E-Mail-Adresse.")
    alle_kunden = storage.load_kunden()
    gleiche_adresse = [k for k in kundenliste(profil, alle_kunden)
                      if str(k.get("email") or "").strip().casefold() == adresse]
    if len(gleiche_adresse) != 1 or gleiche_adresse[0].get("kundennr") != kunde.get("kundennr"):
        raise ValueError("Die E-Mail-Adresse ist nicht eindeutig diesem Kunden zugeordnet.")
    profile = storage.load_profiles()
    if profil not in profile:
        raise ValueError("Das Unternehmen ist nicht im aktuellen Datenprofil vorhanden.")
    konto = _konto(reisevertrag.postfach(profil))
    if any(p != profil and _konto(reisevertrag.postfach(p)) == konto for p in profile):
        raise ValueError("Allgemeine Kundenpost ist bei gemeinsam genutzten Firmenpostfächern nicht verfügbar.")

    def klassifizieren(roh):
        try:
            kopf = BytesParser(policy=policy.default).parsebytes(roh, headersonly=True)
            von = kopf.get("From")
            if len(kopf.get_all("From", [])) != 1 or not von or von.defects or len(von.addresses) != 1:
                return None
            if von.addresses[0].addr_spec.casefold() != adresse:
                return None
            betreff = " ".join(str(kopf.get("Subject") or "").split())[:300] or "(Ohne Betreff)"
            return betreff, adresse, str(kopf.get("Message-ID") or "")[:512]
        except (ValueError, TypeError, UnicodeError):
            return None

    zeilen, begrenzt, _, _ = transport(profil, f'"{adresse}"', klassifizieren, suchfeld="FROM")
    return zeilen, begrenzt

