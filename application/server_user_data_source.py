"""Mandantengebundene, rein lesende Benutzerliste für die vorhandene Rechteansicht."""
from copy import deepcopy
from uuid import UUID
import re


ROLES = frozenset({"owner", "admin", "editor", "viewer"})


def _uuid(value):
    if type(value) is not str:
        raise ValueError("Ungültiger Benutzer- oder Unternehmensbezug.")
    ident = UUID(value)
    if not ident.int:
        raise ValueError("Ungültiger Benutzer- oder Unternehmensbezug.")
    return str(ident)


class ServerUserDataSource:
    """Nur serverseitig autorisierte Mitglieder des aktiven Unternehmens."""
    read_only = True

    def __init__(self):
        self._generation = 0
        self.clear()

    def clear(self):
        self._generation += 1
        self._scope = None
        self._users = []
        self._roles = {}
        self._permission_catalog = []
        self.truncated = False

    @property
    def authorized(self):
        return self._scope is not None

    def begin(self, session):
        self.clear()
        if not session or not session.company_id:
            raise PermissionError("Benutzerbereich nicht freigegeben.")
        scope = _uuid(session.tenant_id), _uuid(session.company_id)
        memberships = [m for m in session.memberships
                       if (m.get("tenant_id"), m.get("company_id")) == scope]
        if (len(memberships) != 1 or memberships[0].get("role") not in {"owner", "admin"}
                or not ({"*", "company_users.read"} & set(session.permissions))):
            raise PermissionError("Benutzerbereich nicht freigegeben.")
        self._scope = scope
        return self._generation, scope

    def receive(self, ticket, result):
        if self._scope is None or ticket != (self._generation, self._scope):
            return False
        base={"tenant_id", "company_id", "users", "truncated"}
        if (type(result) is not dict or set(result) not in (base,base|{"roles","permission_catalog"})
                or type(result["users"]) is not list or type(result["truncated"]) is not bool
                or len(result["users"]) > 2000):
            raise ValueError("Ungültige Benutzerliste.")
        if (_uuid(result["tenant_id"]), _uuid(result["company_id"])) != self._scope:
            raise ValueError("Unternehmensbezug stimmt nicht überein.")
        seen, names, records = set(), set(), []
        for entry in result["users"]:
            if type(entry) is not dict or set(entry) != {"id", "username", "display_name", "role", "enabled"}:
                raise ValueError("Nicht freigegebene Benutzerfelder.")
            ident = _uuid(entry["id"])
            if (ident in seen or type(entry["role"]) is not str or entry["role"] not in ROLES
                    or type(entry["enabled"]) is not bool):
                raise ValueError("Ungültiger Benutzerdatensatz.")
            for key in ("username", "display_name"):
                text = entry[key]
                if type(text) is not str or not text.strip() or len(text) > 160 or "\x00" in text:
                    raise ValueError("Ungültiger Benutzername.")
            if entry["username"] in names:
                raise ValueError("Benutzeridentität nicht eindeutig.")
            names.add(entry["username"])
            seen.add(ident)
            records.append({**entry, "id": ident})
        roles={};catalog=[]
        if "roles" in result:
            raw=result["roles"]
            if type(raw) is not dict or set(raw)!=ROLES:raise ValueError("Ungültige Serverrollen.")
            for role,keys in raw.items():
                if (type(keys) is not list or len(keys)>256 or any(type(k) is not str or len(k)>100 or not re.fullmatch(r"(?:\*|[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*)",k) for k in keys)
                    or keys!=sorted(set(keys)) or ("*" in keys)!=(role in ("owner","admin"))):raise ValueError("Ungültige Serverrechte.")
                roles[role]=list(keys)
            catalog=result["permission_catalog"]
            if (type(catalog) is not list or not 1<=len(catalog)<=256 or any(type(k) is not str or len(k)>100 or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*",k) for k in catalog)
                or catalog!=sorted(set(catalog)) or not {k for keys in roles.values() for k in keys if k!="*"}<=set(catalog)):raise ValueError("Ungültiger Serverrechtekatalog.")
        self._users = records
        self._roles = roles
        self._permission_catalog=list(catalog)
        self.truncated = result["truncated"]
        return True

    def users(self):
        return deepcopy(self._users)

    def roles(self):
        return deepcopy(self._roles)

    def permissions_catalog(self):
        return list(self._permission_catalog)
