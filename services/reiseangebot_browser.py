"""Optional public web-page rendering with Playwright Chromium.

The Python package is a normal Sortware dependency; on first use the matching
Chromium runtime can be downloaded automatically to Playwright's *user cache*.
No Homebrew, MacPorts or system-wide installation required. No CAPTCHA bypass.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit
import subprocess
import sys

_install_lock = Lock()


class BrowserNichtVerfuegbar(RuntimeError):
    """The browser package/runtime is missing or a site cannot be rendered."""


def _is_missing_browser_error(exc: Exception) -> bool:
    text = str(exc).lower()
    # Do not reinstall on network/TLS/403 errors or arbitrary site failures.
    return ('executable doesn\'t exist' in text or
            'browser executable not found' in text or
            'please run the following command to download new browsers' in text)


def _chromium_nachinstallieren() -> None:
    """Download via Playwright's own CLI in a worker; no external package manager.

    The lock avoids concurrent downloads when multiple hotel links are checked.
    """
    with _install_lock:
        try:
            done = subprocess.run(
                [sys.executable, '-m', 'playwright', 'install', 'chromium'],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=240, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BrowserNichtVerfuegbar(
                'Chromium konnte nicht automatisch eingerichtet werden. '
                'Bitte Internetverbindung und Speicherplatz prüfen.') from exc
        if done.returncode:
            raise BrowserNichtVerfuegbar(
                'Chromium konnte nicht automatisch heruntergeladen werden. '
                'Bitte Internetverbindung, Rechte für den Benutzer-Cache und '
                'gegebenenfalls die Proxy-/Zertifikateinstellungen prüfen.')


def _chromium_starten(chromium):
    """Download only when Playwright reports a missing binary; retry once."""
    from playwright.sync_api import Error as PlaywrightError
    try:
        return chromium.launch(headless=True)
    except PlaywrightError as exc:
        if not _is_missing_browser_error(exc):
            raise
        # Another worker may just have finished the installation.
        # A single serialized installation is safe and deterministic.
        _chromium_nachinstallieren()
        return chromium.launch(headless=True)


def js_seite_laden(url: str, *, timeout_ms: int = 15000, nachinstallieren=True) -> tuple[str, str]:
    """Load public HTML and return content/final URL (call from a worker thread).

    Reject private addresses for all subrequests and redirects; never disable
    HTTPS certificate checks, share a user's cookies or solve CAPTCHA.
    """
    from services.reiseplanung import sichere_url
    sichere_url(url)
    try:
        from playwright.sync_api import sync_playwright, Error as PlaywrightError
    except ImportError as exc:
        raise BrowserNichtVerfuegbar(
            'Die Playwright-Python-Abhängigkeit fehlt. Bitte die mit Sortware '
            'gelieferten Python-Abhängigkeiten vollständig installieren.') from exc

    @lru_cache(maxsize=256)
    def oeffentliches_ziel(target: str) -> bool:
        parts = urlsplit(target)
        if parts.scheme in ('data', 'blob', 'about'):
            return True
        if parts.scheme not in ('http', 'https'):
            return False
        try:
            sichere_url(target)
            return True
        except (ValueError, OSError):
            return False

    try:
        with sync_playwright() as playwright:
            browser = (_chromium_starten(playwright.chromium) if nachinstallieren
                       else playwright.chromium.launch(headless=True))
            try:
                context = browser.new_context(
                    ignore_https_errors=False,
                    service_workers='block',
                    accept_downloads=False,
                    locale='de-DE',
                )
                try:
                    def sicherer_abruf(route):
                        if (route.request.method in ('GET', 'HEAD')
                                and oeffentliches_ziel(route.request.url)):
                            route.continue_()
                        else:
                            route.abort()
                    context.route('**/*', sicherer_abruf)
                    page = context.new_page()
                    response = page.goto(url, wait_until='domcontentloaded', timeout=timeout_ms)
                    if response is not None and response.status in (401, 403, 429):
                        raise BrowserNichtVerfuegbar(
                            f'HTTP {response.status}: Anbieter blockiert den automatischen Browserabruf.')
                    page.wait_for_timeout(1800)
                    final_url = page.url
                    if not oeffentliches_ziel(final_url):
                        raise BrowserNichtVerfuegbar(
                            'Weiterleitung zu einer internen oder ungültigen Adresse abgebrochen.')
                    html = page.content()
                    if len(html.encode('utf-8')) > 1_500_000:
                        raise BrowserNichtVerfuegbar('Die gerenderte Seite ist zu groß.')
                    return html, final_url
                finally:
                    context.close()
            finally:
                browser.close()
    except BrowserNichtVerfuegbar:
        raise
    except PlaywrightError as exc:
        raise BrowserNichtVerfuegbar(
            'Browserabruf nicht möglich (JavaScript-Seite, Verbindung oder Chromium). '
            'Das Angebot kann als PDF importiert werden.') from exc
