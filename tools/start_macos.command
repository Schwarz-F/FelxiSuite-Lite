#!/bin/zsh
# Aus Finder/Terminal starten; bestehende Daten unter ~/.beleg_generator bleiben erhalten.
set -e
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
if ! "$PY" -c 'import PySide6, docx, reportlab, pymupdf, truststore, certifi' >/dev/null 2>&1; then
  echo "Benötigte Python-Pakete fehlen. Installiere sie zuerst mit:"
  echo "  python3 -m pip install -r requirements.txt"
  echo "Außerdem ist LibreOffice für Word→PDF auf macOS erforderlich."
  read '?Eingabetaste zum Beenden …'
  exit 1
fi
# The native sidecar is bundled; no Go SDK is required for normal use.
if ! "$PY" -c 'from core.aerion_runtime import executable,prepare_macos; prepare_macos(executable())' 2>/dev/null; then
  echo "Aerion-Mailkern fehlt oder ist nicht ausführbar; Sortware wird ohne Mailtransport gestartet."
  echo "Entwicklungsbuild: python3 tools/build_aerion_engine.py --target macos"
fi
exec "$PY" main.py
