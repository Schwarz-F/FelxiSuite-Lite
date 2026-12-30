"""Scope-bound employee directory client; no local personnel fallback."""
from uuid import UUID
from services.server_client import ServerError

FIELDS={"vorname":160,"nachname":160,"anrede":8,"position":160,"abteilung":160,"telefon":100,"email":254}


def allowed(client,session,action="read"):
    return bool(session and not session.expired and session.company_id and "personal_master" in client.features and "*" in session.permissions and action in ("read","write"))


def normalize(data):
    if type(data) is not dict or set(data)!=set(FIELDS)|{"aktiv"} or type(data["aktiv"]) is not bool:raise ValueError("Ungültiger Mitarbeiterstamm.")
    for key,maxlen in FIELDS.items():
        value=data[key]
        if type(value) is not str or len(value)>maxlen or any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError("Ungültiger Mitarbeiterstamm.")
        value.encode("utf-8")
    result={k:(v.strip() if type(v) is str else v) for k,v in data.items()}
    if not (result["vorname"] or result["nachname"]) or result["anrede"] not in ("","Herr","Frau","Divers"):raise ValueError("Vor- oder Nachname und gültige Anrede erforderlich.")
    return result


def record(session,row):
    if (type(row) is not dict or set(row)!={"tenant_id","company_id","id","persnr","revision","data"} or
        (row["tenant_id"],row["company_id"])!=(session.tenant_id,session.company_id) or str(UUID(row["id"]))!=row["id"] or row["persnr"]!="MA-S-"+row["id"] or type(row["revision"]) is not int or row["revision"]<1 or normalize(row["data"])!=row["data"]):raise ValueError("Mitarbeiteridentität nicht eindeutig bestätigt.")
    return row


def load(client,session):
    if not allowed(client,session):raise ServerError("Personalstamm nicht freigegeben.",403)
    rows=[];cursor=None
    while True:
        params={"limit":500};
        if cursor:params["after"]=cursor
        page=client._request("GET","/personal-master",session=session,params=params)
        items=[record(session,row) for row in page["items"]]
        if items and cursor and items[0]["id"]<=cursor:raise ValueError("Personalstamm unvollständig.")
        if len(items)>500 or any(a["id"]>=b["id"] for a,b in zip(items,items[1:])):raise ValueError("Personalstamm mehrdeutig.")
        rows.extend(items);cursor=page.get("next_cursor")
        if cursor is None:return rows
        if len(rows)>=2000 or not items or cursor!=items[-1]["id"]:raise ValueError("Personalstamm begrenzt oder mehrdeutig; nicht geöffnet.")


def save(client,session,ident,revision,data,key):
    if not allowed(client,session,"write"):raise ServerError("Personalstamm nicht freigegeben.",403)
    ident=str(UUID(ident));key=str(UUID(key));data=normalize(data)
    result=client._request("PUT",f"/personal-master/{ident}",session=session,payload={"operation_id":key,"revision":revision,"data":data},headers={"Idempotency-Key":key})
    try:
        result=record(session,result)
        if result["id"]!=ident or result["revision"]!=revision+1 or result["data"]!=data:raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Mitarbeiterstamm nicht eindeutig bestätigt.",uncertain=True) from None
    return result
