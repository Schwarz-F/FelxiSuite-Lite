"""Verified TLS contexts for Sortware's HTTPS and IMAP connections.

Prefer native certificate validation on macOS and Windows, without changing
ssl globally or disabling hostname/certificate validation.
"""
from __future__ import annotations

import ssl
import sys
import urllib.error
import urllib.request


def verifizierter_kontext():
    """Return a strict, hostname-verifying SSL context."""
    if sys.platform in ('darwin', 'win32'):
        try:
            import truststore
        except ImportError:
            pass
        else:
            return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    if sys.platform == 'win32':
        kontext = ssl.create_default_context()
        kontext.load_verify_locations(cafile=certifi.where())
        return kontext
    return ssl.create_default_context(cafile=certifi.where())


def verifizierter_opener(*handlers):
    """An urllib opener retaining certificate and redirect checks."""
    return urllib.request.build_opener(
        *handlers, urllib.request.HTTPSHandler(context=verifizierter_kontext())
    )


def tls_fehlertext(exc):
    """Show an actionable German diagnostic for SSL failures on macOS."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, (ssl.SSLCertVerificationError, ssl.SSLError)) or (
        'certificate verify failed' in str(reason).lower()
        or 'certificate_verify_failed' in str(reason).lower()
    ):
        return (
            'HTTPS-Zertifikat konnte nicht verifiziert werden. '
            'Auf macOS bitte Systemdatum und Zertifikatsvertrauen im Schlüsselbund '
            'prüfen; bei Firmen-/Schulnetzwerken ggf. das CA-Zertifikat der '
            'HTTPS-Filterung installieren. Der Abruf wurde aus Sicherheitsgründen '
            'abgebrochen. Die Zertifikatsprüfung bleibt eingeschaltet.'
        )
    return str(exc)
