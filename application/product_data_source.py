"""Abgeschlossener, unternehmensgebundener Artikel-Lesesnapshot."""
from copy import deepcopy
from math import isfinite
from uuid import UUID, uuid4

TEXT_FIELDS = frozenset("artikelnr name ean warengruppe einheit beschreibung hs_code ursprungsland gefahrenklasse".split())
BOOL_FIELDS = frozenset("pos_sichtbar steuer_umschaltbar chargenpflicht aktiv".split())
NUMBER_FIELDS = frozenset("mwst ek_preis vk_preis min_bestand meldebestand maximalbestand gewicht".split())


class ServerProductDataSource:
    """Nur authentifizierte, vollständig validierte API-Antworten übernehmen."""
    read_only = True

    def __init__(self):
        self._generation = 0
        self.clear()

    def clear(self):
        self._generation += 1
        self._scope = None
        self._records = {}
        self.read_only = True
        self.truncated = False

    def begin(self, session):
        self.clear()
        if not session or not session.allowed("products", "read"):
            raise PermissionError("Artikelbereich nicht freigegeben.")
        scope = (str(UUID(session.tenant_id)), str(UUID(session.company_id)))
        if sum((m.get("tenant_id"), m.get("company_id")) == scope
               for m in session.memberships) != 1:
            raise ValueError("Unternehmenskontext nicht eindeutig.")
        self._scope = scope
        self.read_only = not session.allowed('products', 'write')
        return self._generation, scope

    def receive(self, ticket, result):
        if self._scope is None or ticket != (self._generation, self._scope):
            return False
        rows, truncated = result
        if type(rows) is not list or type(truncated) is not bool:
            raise ValueError("Ungültige Artikelliste.")
        received, identities = {}, set()
        for row in rows:
            if (type(row) is not dict or type(row.get("data")) is not dict
                    or type(row.get("revision")) is not int or row["revision"] < 1
                    or row.get("deleted") is not False):
                raise ValueError("Ungültiger Artikeldatensatz.")
            ident = str(UUID(row["id"]))
            raw = row["data"]
            if set(raw) - TEXT_FIELDS - BOOL_FIELDS - NUMBER_FIELDS:
                raise ValueError("Nicht freigegebene Artikelfelder.")
            for key, value in raw.items():
                if key in TEXT_FIELDS and type(value) is not str:
                    raise ValueError("Ungültiges Artikelfeld.")
                if key in BOOL_FIELDS and type(value) is not bool:
                    raise ValueError("Ungültiges Artikelfeld.")
                if key in NUMBER_FIELDS and (type(value) not in (int, float)
                        or not 0 <= value <= (100 if key == "mwst" else 1_000_000_000) or not isfinite(value)):
                    raise ValueError("Ungültiges numerisches Artikelfeld.")
            nr = raw.get("artikelnr", "")
            if not nr or not raw.get("name") or nr in received or ident in identities:
                raise ValueError("Artikelidentität nicht eindeutig.")
            identities.add(ident)
            received[nr] = (deepcopy(raw), row["revision"], ident)
        self._records = received
        self.truncated = truncated
        return True

    def products(self):
        return [deepcopy(data) for data, _, _ident in self._records.values()]

    def identity(self, number):
        _,revision,ident=self._records.get(number,(None,None,None))
        return ident,revision

    def product(self, number):
        data, revision, _ident = self._records.get(number, (None, None, None))
        return deepcopy(data), revision

    def prepare_save(self, values, original_number, revision):
        """Erzeugt einen einzigen, revisionsgebundenen API-Befehl."""
        if self.read_only or self._scope is None:
            raise PermissionError("Keine Artikelschreibberechtigung.")
        if type(values) is not dict or set(values) - TEXT_FIELDS - BOOL_FIELDS - NUMBER_FIELDS:
            raise ValueError("Nicht freigegebene Artikelfelder.")
        number = values.get("artikelnr")
        if type(number) is not str or not number.strip() or len(number) > 160:
            raise ValueError("Eine eindeutige Artikelnummer ist erforderlich.")
        if any(ord(c) < 32 or ord(c) == 127 for c in number):
            raise ValueError("Ungültige Artikelnummer.")
        number = number.strip()
        if original_number:
            record = self._records.get(original_number)
            if not record or type(revision) is not int or record[1] != revision:
                raise ValueError("Datensatz wurde geändert. Bitte neu laden.")
            if number != original_number:
                raise ValueError("Artikelnummer nicht änderbar.")
            data, revision, ident = deepcopy(record)
        else:
            if number in self._records:
                raise ValueError("Artikelnummer bereits vergeben.")
            data, revision, ident = {}, None, str(uuid4())
        for field, value in values.items():
            if field in TEXT_FIELDS:
                maximum = 8000 if field == "beschreibung" else 160 if field == "artikelnr" else 500
                if type(value) is not str or len(value) > maximum or "\x00" in value:
                    raise ValueError("Ungültiges Artikelfeld: " + field)
                # Retain exact unmodified server values; never replace hidden
                # or unknown fields with UI placeholder/default values.
                data[field] = value.strip()
            elif field in BOOL_FIELDS:
                if type(value) is not bool:
                    raise ValueError("Ungültiges Artikelfeld: " + field)
                data[field] = value
            elif field in NUMBER_FIELDS:
                if (type(value) not in (int, float)
                        or not 0 <= value <= (100 if field == "mwst" else 1_000_000_000) or not isfinite(value)):
                    raise ValueError("Ungültiges numerisches Artikelfeld: " + field)
                data[field] = value
        data["artikelnr"] = number
        if not str(data.get("name") or "").strip():
            raise ValueError("Bitte Bezeichnung eingeben.")
        return {"resource": "products", "ident": ident, "data": data,
                "revision": revision, "key": str(uuid4()), "in_flight": False}
