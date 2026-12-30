"""Verified explicit new recipient via central automatic customer number."""
import re
from uuid import UUID,uuid4
from services.server_client import ServerError

FIELDS=("name","name2","strasse","adresszusatz","plz","ort","land","email","telefon")

def allowed(client,session):
    return bool(client and session and not session.expired and
                {"customer_auto_number","customer_number_reservations"}<=client.features and
                session.allowed("customers","read") and session.allowed("customers","write"))

def command(values):
    if type(values) is not dict or set(values)-set(FIELDS):raise ValueError("Ungültige Kundendaten.")
    if any(type(value) is not str for value in values.values()):raise ValueError("Ungültige Kundendaten.")
    data={key:values.get(key,"").strip() for key in FIELDS}
    if not data["name"] or any(len(value)>500 or "\x00" in value for value in data.values()):
        raise ValueError("Bitte gültige Kundendaten und einen Namen eingeben.")
    return {"id":str(uuid4()),"operation":str(uuid4()),"data":{**data,"kundennr":"","kundentyp":"Privat"}}

def create(client,session,operation):
    if not allowed(client,session):raise ServerError("Kundenneuanlage nicht freigegeben.",403)
    record=client.put(session,"customers",operation["id"],operation["data"],operation_key=operation["operation"])
    try:
        if (set(record)!={"id","revision","data","deleted"} or record["id"]!=operation["id"] or
                str(UUID(record["id"]))!=record["id"] or record["revision"]!=1 or record["deleted"] is not False):
            raise ValueError
        data=record["data"];expected={**operation["data"],"kundennr":data["kundennr"]}
        if data!=expected or not re.fullmatch(r"K-[0-9]{4,15}",data["kundennr"]) or int(data["kundennr"][2:])<1:
            raise ValueError
        return record
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ServerError("Kundenneuanlage nicht eindeutig bestätigt.",uncertain=True) from None


def load_existing(client,session,key,label):
    if not allowed(client,session):raise ServerError("Kundenpflege nicht freigegeben.",403)
    ident,revision=key
    record=client.get(session,"customers",ident)
    _existing_record(record,ident,revision,label)
    return record


def _existing_record(record,ident,revision,label):
    from application.customer_data_source import TEXT_FIELDS
    from core.customer_property_fields import TARGETS,value_map
    try:
        if (type(record) is not dict or set(record)!={"id","revision","data","deleted"} or record["id"]!=ident or
                str(UUID(ident))!=ident or type(record["revision"]) is not int or record["revision"]!=revision or
                record["deleted"] is not False):raise ValueError
        data=record["data"]
        if type(data) is not dict or data.get("archiviert") or (data.get("kundennr"),data.get("name"))!=tuple(label):raise ValueError
        property_fields=set(TARGETS.values())
        if set(data)-TEXT_FIELDS-property_fields-{"archiviert"}:raise ValueError
        if "archiviert" in data and type(data["archiviert"]) is not bool:raise ValueError
        for field in set(data)&TEXT_FIELDS:
            value=data[field];limit=8000 if field=="notiz" else 160 if field=="kundennr" else 500
            if type(value) is not str or len(value)>limit or "\x00" in value or value.strip()!=value:raise ValueError
        for field in set(data)&property_fields:
            if value_map(data[field])!=data[field]:raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ServerError("Kundenstand geändert oder nicht mehr eindeutig. Bitte Entwurf neu öffnen.",412) from None


def edit_command(record,values):
    from copy import deepcopy
    data=record["data"]
    _existing_record(record,record["id"],record["revision"],(data["kundennr"],data["name"]))
    changes=command(values)["data"]
    changed={key:changes[key] for key in FIELDS}
    # Full PUT preserves all original fields; historic property values are
    # merged by the server, not resubmitted under an unverified config rev.
    expected={**deepcopy(data),**changed}
    payload={k:v for k,v in expected.items() if k not in ("formular_werte","firmen_formular_werte")}
    return {"id":record["id"],"revision":record["revision"],"operation":str(uuid4()),"data":payload,"expected":expected}


def edit(client,session,operation):
    if not allowed(client,session):raise ServerError("Kundenpflege nicht freigegeben.",403)
    record=client.put(session,"customers",operation["id"],operation["data"],operation["revision"],operation_key=operation["operation"])
    expected=operation["expected"]
    try:
        _existing_record(record,operation["id"],operation["revision"]+1,(expected["kundennr"],expected["name"]))
        if record["data"]!=expected:raise ValueError
    except (ServerError,ValueError,TypeError,KeyError):
        raise ServerError("Kundenpflege nicht eindeutig bestätigt.",uncertain=True) from None
    return record
