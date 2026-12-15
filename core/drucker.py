"""Raw-Druckeransteuerung (Kassenbon/Etiketten) für Windows & CUPS."""
import os
import subprocess
import tempfile

from core.storage import IS_WINDOWS

if IS_WINDOWS:
    try:
        import win32print
    except ImportError:
        win32print = None
else:
    win32print = None


def list_windows_printers():
    if not win32print:
        return []
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    return [p[2] for p in win32print.EnumPrinters(flags)]


def send_raw_windows(printer_name, data):
    if not win32print:
        raise RuntimeError("pywin32 fehlt ('pip install pywin32').")
    hPrinter = win32print.OpenPrinter(printer_name)
    try:
        win32print.StartDocPrinter(hPrinter, 1, ("Kassenbon", None, "RAW"))
        try:
            win32print.StartPagePrinter(hPrinter)
            win32print.WritePrinter(hPrinter, data)
            win32print.EndPagePrinter(hPrinter)
        finally:
            win32print.EndDocPrinter(hPrinter)
    finally:
        win32print.ClosePrinter(hPrinter)


def list_cups_printers():
    try:
        out = subprocess.check_output(["lpstat", "-e"], text=True,
                                      stderr=subprocess.DEVNULL)
        return [l.strip() for l in out.splitlines() if l.strip()]
    except Exception:
        return []


def send_raw_cups(printer_name, data):
    with tempfile.NamedTemporaryFile(delete=False, suffix=".prn") as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        result = subprocess.run(["lp", "-d", printer_name, "-o", "raw", tmp_path],
                                capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip())
    finally:
        os.remove(tmp_path)


def send_raw_device(device_path, data):
    with open(device_path, "wb") as f:
        f.write(data)