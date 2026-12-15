"""QR-Bilder für Bon- und Ticketvorlagen.

Die Datei gehört dem aufrufenden Druckpfad; dieser entfernt sie nach
Verwendung. Keine dauerhaft gecachten Bilder oder gemeinsam benutzten
Dateinamen (gleichzeitige Druckaufträge bleiben isoliert).
"""
import os
import tempfile

try:
    import qrcode
except ImportError:  # Optional außerhalb der Druckumgebung.
    qrcode = None


def qr_zu_tempdatei(inhalt):
    """Erzeugt das bisherige 1-Bit-QR-PNG und liefert dessen Dateipfad."""
    if qrcode is None or not inhalt:
        return None
    path = None
    try:
        qr = qrcode.QRCode(border=4)
        qr.add_data(inhalt)
        qr.make(fit=True)
        qr.box_size = 4
        img = qr.make_image(fill_color="black", back_color="white").convert("1")
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        img.save(path)
        return path
    except Exception:
        # Keine unvollständig geschriebene PNG-Datei hinterlassen.
        if path is not None:
            try:
                os.remove(path)
            except OSError:
                pass
        return None
