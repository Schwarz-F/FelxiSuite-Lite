"""Ed25519-Signaturen für das Update-Manifest einschließlich aller Datei-Hashes."""

import base64
import binascii
import json
import os
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key

_SIGNATURFELD = "signature_ed25519"
_SIGNATURKONTEXT = b"FelxiSuite-Lite update manifest v1\n"


def _signaturdaten(manifest):
    daten = {k: v for k, v in manifest.items() if k != _SIGNATURFELD}
    return _SIGNATURKONTEXT + json.dumps(
        daten, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")


RELEASE_TRESOR_DIENST = "FelxiSuite-Lite - Release-Signatur"
RELEASE_TRESOR_KONTO = "Schwarz-F/FelxiSuite-Lite"


def _windows_signatur_tresor():
    import sys
    if sys.platform != "win32":
        return None
    try:
        import keyring
        from keyring.backends.Windows import WinVaultKeyring
    except ImportError:
        return None
    tresor = keyring.get_keyring()
    # Nie auf Dateibackends ausweichen oder deren Inhalt für Releases lesen.
    return tresor if isinstance(tresor, WinVaultKeyring) else None


def _signierschluessel_aus_tresor():
    tresor = _windows_signatur_tresor()
    if tresor is None:
        return None
    try:
        wert = tresor.get_password(RELEASE_TRESOR_DIENST, RELEASE_TRESOR_KONTO)
    except Exception:
        raise ValueError("Der Windows-Anmeldeinformationsspeicher konnte nicht gelesen werden.") from None
    if not wert:
        return None
    try:
        roh = base64.b64decode(wert, validate=True)
        return Ed25519PrivateKey.from_private_bytes(roh)
    except (ValueError, binascii.Error):
        raise ValueError("Der gespeicherte Ed25519-Schlüssel ist ungültig.") from None


def signierschluessel_laden(pfad=None, *, passwort=None):
    if pfad is None:
        pfad = os.environ.get("FELXISUITE_RELEASE_SIGNING_KEY")
        passwort = os.environ.get("FELXISUITE_RELEASE_SIGNING_PASSWORD")
    if not pfad:
        aus_tresor = _signierschluessel_aus_tresor()
        if aus_tresor is not None:
            return aus_tresor
        raise ValueError("Bitte einen privaten Ed25519-Signierschlüssel (PEM) auswählen oder FELXISUITE_RELEASE_SIGNING_KEY einrichten.")
    try:
        pem = Path(pfad).read_bytes()
    except OSError:
        raise ValueError("Die PEM-Datei des Release-Signierschlüssels konnte nicht gelesen werden.") from None
    try:
        schluessel = load_pem_private_key(
            pem, password=passwort.encode("utf-8") if passwort else None,
        )
    except TypeError:
        raise ValueError("Das Passwort für die PEM-Datei fehlt oder passt nicht zur Verschlüsselung des Schlüssels.") from None
    except ValueError:
        raise ValueError("Kein gültiger privater PEM-Schlüssel oder falsches Schlüsselpasswort.") from None
    if not isinstance(schluessel, Ed25519PrivateKey):
        raise ValueError("Der Release-Signierschlüssel muss ein Ed25519-Schlüssel sein.")
    return schluessel


def manifest_signieren(manifest, schluessel):
    signatur = schluessel.sign(_signaturdaten(manifest))
    return {**manifest, _SIGNATURFELD: base64.b64encode(signatur).decode("ascii")}


def manifest_verifizieren(manifest, pruefschluessel=None):
    signatur = manifest.get(_SIGNATURFELD)
    if not isinstance(signatur, str):
        raise ValueError("Das Updatepaket besitzt keine Herausgebersignatur.")
    if pruefschluessel is None:
        pfad = Path(os.environ.get("FELXISUITE_UPDATE_TRUST_KEY")
                    or Path.home() / ".felxisuite-update-trust.pem")
        try:
            pruefschluessel = load_pem_public_key(pfad.read_bytes())
        except (OSError, ValueError):
            raise ValueError("Kein gültiger FelxiSuite-Prüfschlüssel eingerichtet.") from None
    if not isinstance(pruefschluessel, Ed25519PublicKey):
        raise ValueError("Der FelxiSuite-Prüfschlüssel muss ein Ed25519-Schlüssel sein.")
    try:
        pruefschluessel.verify(base64.b64decode(signatur, validate=True), _signaturdaten(manifest))
    except (InvalidSignature, binascii.Error, ValueError, UnicodeError):
        raise ValueError("Die Herausgebersignatur des Updatepakets ist ungültig.") from None
