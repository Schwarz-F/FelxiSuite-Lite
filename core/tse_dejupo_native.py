"""Native Python-Weiterentwicklung des SE-API-Testcontrollers (KEIN Java-Port).

Verwaltungsabläufe gemäß der öffentlichen DeJuPo-README: getrennte Admin-
und Zeitadministratorrollen, PIN/PUK, Clientregistrierung, Uhrverwaltung,
Transaktionslebenszyklus und persistenter Zustand. Die TSE-Simulation im
pos/-Verzeichnis bleibt unverändert. Log-/Exportformate entsprechen noch
NICHT exakt der Java-Referenz und sind nicht BSI-/DSFinV-K-konform.
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import os
import sqlite3

from core.tse_se_api import TSEControllerDemo, TSEFehler


# Nur die im offiziellen README dokumentierten Demonstrationszugänge.
_DEFAULT_USERS = {
    "root": ("admin", bytes([1, 2, 3, 4, 5, 6]), bytes([1, 1, 2, 3, 5, 8])),
    "timekeeper": ("timeAdmin", bytes([0, 9, 8, 7, 6, 5]), bytes([5, 8, 13, 21, 34])),
}


def _pin_bytes(pin):
    """PIN/PUK als Bytefolge behandeln, nicht als numerische Zeichenfolge."""
    if isinstance(pin, (bytes, bytearray, memoryview)):
        return bytes(pin)
    raise TSEFehler("PIN/PUK muss als Bytefolge vorliegen")


def _hash_secret(raw, salt):
    return hashlib.pbkdf2_hmac("sha256", raw, salt, 120_000)


class TSEControllerNative(TSEControllerDemo):
    """Erweiterte, getrennt gespeicherte Python-TSE für Entwicklungstests.

    Diese Klasse besitzt absichtlich dieselben grundsätzlichen Operationsnamen
    wie die öffentliche SE-API, gibt jedoch Python-Dictionaries und eigene
    Fehlermeldungen zurück. Es handelt sich daher nicht um eine verifizierte
    1:1-Reimplementierung des originalen TSEController.
    """

    engine_id = "sortware-native-se-api-TEST"

    def __init__(self, datenverzeichnis=None):
        self._rolle = None
        self._user = None
        super().__init__(datenverzeichnis, ordnername="tse-native-testcontroller")

    def _schema(self):
        super()._schema()
        with self._lock, self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, role TEXT NOT NULL,
                salt BLOB NOT NULL, pin_hash BLOB NOT NULL,
                puk_salt BLOB NOT NULL, puk_hash BLOB NOT NULL,
                failed INTEGER NOT NULL DEFAULT 0,
                blocked INTEGER NOT NULL DEFAULT 0
            )""")
            for user_id, (role, pin, puk) in _DEFAULT_USERS.items():
                if db.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
                    continue
                salt, puk_salt = os.urandom(16), os.urandom(16)
                db.execute("""INSERT INTO users
                    (id,role,salt,pin_hash,puk_salt,puk_hash)
                    VALUES(?,?,?,?,?,?)""",
                    (user_id, role, salt, _hash_secret(pin, salt),
                     puk_salt, _hash_secret(puk, puk_salt)))
            db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('clock_offset_seconds','0')")
            db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('disabled','0')")

    def authenticateUser(self, user_id, pin):
        """Rollenbasiertes Login; blockierte Accounts bleiben gesperrt."""
        pin = _pin_bytes(pin)
        self._user = self._rolle = None
        self._admin_authorisiert = False
        with self._lock, self._db() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if row is None or row["blocked"]:
                raise TSEFehler("Benutzer nicht vorhanden oder gesperrt")
            valid = hmac.compare_digest(row["pin_hash"], _hash_secret(pin, row["salt"]))
            if not valid:
                failed = row["failed"] + 1
                db.execute("UPDATE users SET failed=?, blocked=? WHERE id=?",
                           (failed, int(failed >= 3), user_id))
            else:
                db.execute("UPDATE users SET failed=0 WHERE id=?", (user_id,))
                self._rolle, self._user = row["role"], user_id
                self._admin_authorisiert = self._rolle == "admin"
        # Bewusst NACH dem Commit werfen: Fehlversuche müssen persistent sein.
        if not valid:
            raise TSEFehler("PIN falsch; nach drei Fehlversuchen gesperrt")
        return True

    def logOut(self):
        self._rolle = self._user = None
        self._admin_authorisiert = False

    def _time_admin(self):
        if self._rolle not in {"admin", "timeAdmin"}:
            raise TSEFehler("Administrator oder Zeitadministrator erforderlich")

    def unblockUser(self, user_id, puk, neue_pin):
        """Gesperrten Demobenutzer per PUK entsperren und PIN neu setzen."""
        puk, neue_pin = _pin_bytes(puk), _pin_bytes(neue_pin)
        if not neue_pin:
            raise TSEFehler("Neue PIN darf nicht leer sein")
        with self._lock, self._db() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if row is None or not hmac.compare_digest(row["puk_hash"], _hash_secret(puk, row["puk_salt"])):
                raise TSEFehler("Unbekannter Benutzer oder ungültige PUK")
            salt = os.urandom(16)
            db.execute("UPDATE users SET salt=?,pin_hash=?,failed=0,blocked=0 WHERE id=?",
                       (salt, _hash_secret(neue_pin, salt), user_id))

    def changePin(self, user_id, alte_pin, neue_pin):
        """PIN des aktuell authentifizierten Benutzers ändern."""
        if self._user != user_id:
            raise TSEFehler("PIN-Änderung erfordert die eigene Anmeldung")
        alte_pin, neue_pin = _pin_bytes(alte_pin), _pin_bytes(neue_pin)
        if not neue_pin:
            raise TSEFehler("Neue PIN darf nicht leer sein")
        with self._lock, self._db() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not hmac.compare_digest(row["pin_hash"], _hash_secret(alte_pin, row["salt"])):
                raise TSEFehler("Alte PIN falsch")
            salt = os.urandom(16)
            db.execute("UPDATE users SET salt=?,pin_hash=? WHERE id=?",
                       (salt, _hash_secret(neue_pin, salt), user_id))

    def _aktuelle_zeit(self):
        with self._db() as db:
            offset = int(self._meta(db, "clock_offset_seconds"))
        return (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat(timespec="seconds")

    def updateTime(self, zeitpunkt):
        """Simulatoruhr stellen. Argument: zeitzonenbewusster datetime."""
        self._time_admin()
        if not isinstance(zeitpunkt, datetime) or zeitpunkt.tzinfo is None:
            raise TSEFehler("Zeit muss ein timezone-aware datetime sein")
        offset = round((zeitpunkt.astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds())
        with self._lock, self._db() as db:
            self._set_meta(db, "clock_offset_seconds", offset)
        return self._aktuelle_zeit()

    def getTime(self):
        return self._aktuelle_zeit()

    def disableSecureElement(self):
        self._admin()
        with self._lock, self._db() as db:
            self._set_meta(db, "disabled", "1")

    def _client_ok(self, db, client_id):
        if self._meta(db, "disabled") == "1":
            raise TSEFehler("Sicherheitseinrichtung deaktiviert")
        super()._client_ok(db, client_id)

    def getInfo(self):
        result = super().getInfo()
        with self._lock, self._db() as db:
            result.update({
                "zeit": self._aktuelle_zeit(),
                "deaktiviert": self._meta(db, "disabled") == "1",
                "angemeldete_rolle": self._rolle,
                "benutzer": [dict(id=r[0], rolle=r[1], gesperrt=bool(r[2]))
                             for r in db.execute("SELECT id,role,blocked FROM users ORDER BY id")],
                "kompatibilitaet": "Teilmenge; keine verifizierte Java-1:1-Parität",
            })
        return result

    def gracefulShutdown(self):
        result = super().gracefulShutdown()
        self.logOut()
        return result
