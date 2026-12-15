"""SE-API-orientierte TSE-TESTENGINE für Sortware (kein zertifiziertes TSE-Gerät).

Nach dem Ablaufmodell des DeJuPo-TSE-Simulators: Registrierung eines Clients,
Start/Update/Finish, getrennte Transaktions-/Signaturzähler, Signaturprüfung,
TAR-Export, Initialisierung, rollenabhängige Verwaltung und persistenter Zustand.

Die Implementierung ist eine *eigene* Python-Testengine, NICHT der originale
Java-TSEController. Ihr JSON-Log ist KEIN TR-03153-/DSFinV-K-Export. Keine
Benutzung zur Erfüllung der KassenSichV. Die alte POS-Simulation bleibt erhalten.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import threading
from datetime import datetime, timezone
from contextlib import contextmanager
from decimal import Decimal

from core import storage

CLIENT_POS = "SORTWARE-POS"
DEMO_ADMIN_ID = "root"
DEMO_ADMIN_PIN = bytes([1, 2, 3, 4, 5, 6])  # Referenz-Demozugang, niemals produktiv


class TSEFehler(RuntimeError):
    """Abbruch eines TSE-Testvorgangs, keine stille Ersatzsignierung."""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _zeit():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ausgabe_info(data, engine_id="sortware-se-api-testengine"):
    # Nur geschlossene Vorgänge können als fertiger Test-Beleg ausgegeben werden.
    return {
        "tse_seriennummer": data["tse_seriennummer"],
        "transaktionsnummer": data["transaktionsnummer"],
        "signatur_zaehler": data["signatur_zaehler"],
        "start_zeit": data["start_zeit"],
        "ende_zeit": data["ende_zeit"],
        "signatur": data["signatur"],
        "signatur_algorithmus": "ECDSA-BrainpoolP512r1-SHA512 (TEST)",
        "log_zeitformat": "ISO-8601-UTC (TEST)",
        "simuliert": True,
        "tse_engine": engine_id,
    }


class TSEControllerDemo:
    """Persistenter Testcontroller mit SE-API-ähnlicher Aufrufstruktur.

    Nur eine Controllerinstanz pro Datenverzeichnis im Prozess verwenden.
    SQLite schützt Transaktionsnummern auch beim parallelen Zugriff mehrerer
    Prozesse. Persistente ECDSA-Testschlüssel bleiben im Datenverzeichnis.
    """

    _locks = {}
    _locks_lock = threading.Lock()

    def __init__(self, datenverzeichnis=None, *, ordnername="tse-se-api-demo"):
        root = Path(datenverzeichnis or storage.data_dir()).expanduser().resolve()
        self.root = root / ordnername
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "tse.sqlite3"
        self.key_path = self.root / "keys" / "test_private.pem"
        self.pub_path = self.root / "keys" / "test_public.pem"
        with self._locks_lock:
            self._lock = self._locks.setdefault(str(self.root), threading.RLock())
        self._admin_authorisiert = False
        self._schema()

    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.db_path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=20000")
        try:
            with con:
                yield con
        finally:
            con.close()

    def _schema(self):
        with self._lock, self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE IF NOT EXISTS transactions (
                nr INTEGER PRIMARY KEY, client TEXT NOT NULL,
                start TEXT NOT NULL, ende TEXT, status TEXT NOT NULL,
                letzter_signaturzaehler INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE IF NOT EXISTS logs (
                signaturnr INTEGER PRIMARY KEY, transaktionsnr INTEGER NOT NULL,
                client TEXT NOT NULL, typ TEXT NOT NULL, zeit TEXT NOT NULL,
                payload BLOB NOT NULL, signatur BLOB NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('initialisiert','0')")
            db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('transaktionszaehler','0')")
            db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('signaturzaehler','0')")

    def _meta(self, db, name):
        return db.execute("SELECT value FROM meta WHERE key=?", (name,)).fetchone()[0]

    def _set_meta(self, db, name, value):
        db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (name,str(value)))

    def authenticateUser(self, user_id, pin):
        """Demo-Authentifizierung; standardmäßig ausschließlich Referenz-Admin.

        Zur Unterscheidung von echten TSEs keine produktiven Geheimnisse.
        """
        if isinstance(pin, str):
            pin = pin.encode("utf-8")
        ok = user_id == DEMO_ADMIN_ID and bytes(pin) == DEMO_ADMIN_PIN
        self._admin_authorisiert = ok
        if not ok:
            raise TSEFehler("Anmeldung am TEST-Controller fehlgeschlagen")
        return True

    def _admin(self):
        if not self._admin_authorisiert:
            raise TSEFehler("Administrator-Anmeldung für diese Funktion erforderlich")

    def initialize(self, beschreibung="Sortware SE-API Testcontroller"):
        self._admin()
        # Testschlüssel zuerst erstellen. Ein vorhandener TSE-Status darf bei
        # fehlendem Key NIE stillschweigend mit einem neuen Key weitermachen.
        self._public_key()
        with self._lock, self._db() as db:
            self._set_meta(db,"initialisiert","1")
            self._set_meta(db,"beschreibung",beschreibung)
        return self.getInfo()

    def registerClient(self, client_id):
        self._admin()
        client_id = str(client_id).strip()
        if not client_id or len(client_id)>128:
            raise TSEFehler("Ungültige Client-ID")
        with self._lock, self._db() as db:
            if self._meta(db,"initialisiert") != "1":
                raise TSEFehler("TSE-Testcontroller wurde noch nicht initialisiert")
            db.execute("INSERT OR IGNORE INTO clients(id) VALUES(?)", (client_id,))

    def deregisterClient(self, client_id):
        self._admin()
        with self._lock, self._db() as db:
            if db.execute("SELECT 1 FROM transactions WHERE client=? AND status='OPEN'", (client_id,)).fetchone():
                raise TSEFehler("Client hat noch offene Transaktionen")
            db.execute("DELETE FROM clients WHERE id=?", (client_id,))

    def _client_ok(self, db, client_id):
        if self._meta(db,"initialisiert") != "1":
            raise TSEFehler("TSE-Testcontroller nicht initialisiert")
        if not db.execute("SELECT 1 FROM clients WHERE id=?", (client_id,)).fetchone():
            raise TSEFehler(f"Client {client_id!r} nicht registriert")

    def _private_key(self):
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
        except ImportError as e:
            raise TSEFehler("Testsignatur benötigt das Python-Paket 'cryptography'") from e
        if self.key_path.exists():
            return serialization.load_pem_private_key(self.key_path.read_bytes(), password=None)
        with self._db() as db:
            initialized = self._meta(db, "initialisiert") == "1"
            vorhandene_logs = db.execute("SELECT count(*) FROM logs").fetchone()[0]
        if initialized or vorhandene_logs:
            raise TSEFehler("TSE-Testschlüssel fehlt bei bestehendem Controllerzustand; keine Neuschlüsselung erlaubt")
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.BrainpoolP512R1())
        value = key.private_bytes(serialization.Encoding.PEM,
                                  serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption())
        # Nur Entwickler-Testmaterial, unverschlüsselt: nicht produktiv nutzen.
        fd = os.open(str(self.key_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(value)
        self.pub_path.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        return key

    def _public_key(self):
        return self._private_key().public_key()

    def _aktuelle_zeit(self):
        """Überschreibbare TSE-Uhr für alternative Testcontroller."""
        return _zeit()

    def _sign_log(self, db, tx_nummer, client, typ, inhalt):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        counter = int(self._meta(db,"signaturzaehler")) + 1
        datum = self._aktuelle_zeit()
        body = {"typ":typ,"client":client,"transaktionsnummer":tx_nummer,
                "signatur_zaehler":counter,"zeit":datum,"daten":inhalt}
        payload = _json(body)
        signatur = self._private_key().sign(payload,ec.ECDSA(hashes.SHA512()))
        db.execute("INSERT INTO logs VALUES(?,?,?,?,?,?,?)",
                   (counter,tx_nummer,client,typ,datum,payload,signatur))
        self._set_meta(db,"signaturzaehler",counter)
        db.execute("UPDATE transactions SET letzter_signaturzaehler=? WHERE nr=?",(counter,tx_nummer))
        return {"signatur_zaehler":counter,"signatur":base64.b64encode(signatur).decode(),"zeit":datum}

    def startTransaction(self, client_id, process_data, process_type="Kassenbeleg"):
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._client_ok(db,client_id)
            nr = int(self._meta(db,"transaktionszaehler"))+1
            jetzt = self._aktuelle_zeit()
            db.execute("INSERT INTO transactions(nr,client,start,status) VALUES(?,?,?,'OPEN')",(nr,client_id,jetzt))
            self._set_meta(db,"transaktionszaehler",nr)
            sig=self._sign_log(db,nr,client_id,"START",{"art":process_type,"daten":process_data})
            return {"transaktionsnummer":nr,"start_zeit":jetzt,**sig}

    def updateTransaction(self, client_id, transaction_number, process_data):
        return self._continue(client_id,transaction_number,"UPDATE",process_data)

    def finishTransaction(self, client_id, transaction_number, process_data):
        return self._continue(client_id,transaction_number,"FINISH",process_data)

    def _continue(self, client_id, nr, typ, data):
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._client_ok(db,client_id)
            row=db.execute("SELECT * FROM transactions WHERE nr=?",(nr,)).fetchone()
            if row is None or row["client"] != client_id or row["status"] != "OPEN":
                raise TSEFehler("Transaktion nicht offen oder Client nicht berechtigt")
            sig=self._sign_log(db,nr,client_id,typ,data)
            if typ == "FINISH":
                db.execute("UPDATE transactions SET status='CLOSED',ende=? WHERE nr=?",(sig["zeit"],nr))
                return {"transaktionsnummer":nr,"start_zeit":row["start"],
                        "ende_zeit":sig["zeit"],"tse_seriennummer":self.seriennummer(),**sig}
            return {"transaktionsnummer":nr,**sig}

    def seriennummer(self):
        from cryptography.hazmat.primitives import serialization
        pub = self._public_key().public_bytes(serialization.Encoding.DER,
                                   serialization.PublicFormat.SubjectPublicKeyInfo)
        return hashlib.sha256(pub).hexdigest()

    def getInfo(self):
        with self._lock, self._db() as db:
            return {"initialisiert":self._meta(db,"initialisiert")=="1",
                    "beschreibung":dict((r["key"],r["value"]) for r in db.execute("SELECT key,value FROM meta")).get("beschreibung", ""),
                    "clients":[r[0] for r in db.execute("SELECT id FROM clients ORDER BY id")],
                    "transaktionszaehler":int(self._meta(db,"transaktionszaehler")),
                    "signaturzaehler":int(self._meta(db,"signaturzaehler")),
                    "offene_transaktionen":db.execute("SELECT count(*) FROM transactions WHERE status='OPEN'").fetchone()[0],
                    "tse_seriennummer":self.seriennummer() if self.key_path.exists() else None,
                    "simuliert":True}

    def verifyLog(self):
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        public=self._public_key()
        with self._lock,self._db() as db:
            checked=0
            for row in db.execute("SELECT * FROM logs ORDER BY signaturnr"):
                try:
                    if row["signaturnr"]!=checked+1: return False, row["signaturnr"]
                    body=json.loads(row["payload"])
                    if (body["signatur_zaehler"]!=row["signaturnr"] or
                        body["transaktionsnummer"]!=row["transaktionsnr"] or
                        body["client"]!=row["client"] or body["typ"]!=row["typ"]):
                        return False,row["signaturnr"]
                    public.verify(row["signatur"],row["payload"],ec.ECDSA(hashes.SHA512()))
                except (InvalidSignature,ValueError,KeyError,TypeError):
                    return False,row["signaturnr"]
                checked+=1
            if checked!=int(self._meta(db,"signaturzaehler")): return False,checked
            return True,checked

    def exportData(self, pfad):
        """Entwickler-TAR mit JSON-Laufprotokoll; KEIN DSFinV-K/BSI-Export!"""
        pfad=Path(pfad)
        pfad.parent.mkdir(parents=True,exist_ok=True)
        with self._lock, self._db() as db:
            info=self.getInfo()
            rows=db.execute("SELECT signaturnr,transaktionsnr,client,typ,zeit,payload,signatur FROM logs ORDER BY signaturnr").fetchall()
            logs=b"".join(_json({"signaturnummer":r[0],"transaktionsnummer":r[1],
                                   "client":r[2],"typ":r[3],"zeit":r[4],
                                   "payload":json.loads(r[5]),
                                   "signatur_base64":base64.b64encode(r[6]).decode()})+b"\n" for r in rows)
            files={"info.json":_json(info),"logs.jsonl":logs,
                   "public-key.pem":self.pub_path.read_bytes(),
                   "NICHT_BSI_EXPORT.txt":b"Nur Entwickler-Testexport; keine DSFinV-K oder TR-03153-Konformitaet.\n"}
            with tarfile.open(pfad,"w") as tar:
                for name,data in files.items():
                    header=tarfile.TarInfo(name)
                    header.size=len(data)
                    tar.addfile(header,io.BytesIO(data))
        return str(pfad)

    def exportCertificates(self, pfad):
        """Nur Test-Public-Key, kein Zertifikatsketten-Nachweis."""
        if not self.pub_path.exists():
            raise TSEFehler("Kein öffentlicher Testschlüssel für Export vorhanden")
        with tarfile.open(pfad,"w") as tar:
            content=self.pub_path.read_bytes()
            ti=tarfile.TarInfo("public-key-TEST.pem");ti.size=len(content)
            tar.addfile(ti,io.BytesIO(content))
        return str(pfad)

    def gracefulShutdown(self):
        """Offene Testtransaktionen protokolliert schließen, Zähler sind persistent."""
        with self._lock, self._db() as db:
            tx=[(r[0],r[1]) for r in db.execute("SELECT nr,client FROM transactions WHERE status='OPEN'")]
        for nr,client in tx:
            self.finishTransaction(client,nr,{"abbruch":"gracefulShutdown"})
        self._admin_authorisiert=False
        return len(tx)


def _signiere_mit_controller(beleg, engine, *, client_id=CLIENT_POS):
    """Test-POS-Ablauf für isolierte Controller-Implementierungen."""
    info=engine.getInfo()
    if not info["initialisiert"] or client_id not in info["clients"]:
        raise TSEFehler("SE-API-Testcontroller ist nicht initialisiert/Client nicht registriert. Einstellungen → TSE öffnen.")
    payload={"beleg":str(beleg.get("rechnungsnummer","")),
             "betrag":str(Decimal(str(beleg.get("gesamtbetrag",0))).quantize(Decimal(".01"))),
             "zahlart":str((beleg.get("kasse") or {}).get("zahlart","")),
             "positionen":beleg.get("items",[])}
    started=engine.startTransaction(client_id,{"beleg":payload["beleg"]})
    nr=started["transaktionsnummer"]
    try:
        engine.updateTransaction(client_id,nr,payload)
        result=engine.finishTransaction(client_id,nr,{"beleg":payload["beleg"],"status":"bezahlt"})
    except Exception:
        try:
            engine.finishTransaction(client_id,nr,{"abbruch":"Fehler bei Testsignierung"})
        except Exception:
            pass
        raise
    return _ausgabe_info(result, getattr(engine, "engine_id", "sortware-se-api-testengine"))


def signiere_demo_beleg(beleg, *, client_id=CLIENT_POS):
    """Bisherige SE-API-Demo unverändert nutzen."""
    return _signiere_mit_controller(beleg, TSEControllerDemo(), client_id=client_id)


def signiere_nativen_testbeleg(beleg, *, client_id=CLIENT_POS):
    """Eigenständigen nativen Controller nutzen (kein Java, nicht zertifiziert)."""
    from core.tse_dejupo_native import TSEControllerNative
    return _signiere_mit_controller(beleg, TSEControllerNative(), client_id=client_id)
