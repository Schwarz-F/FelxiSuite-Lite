"""Lesender CardDAV-/CalDAV-Abruf explizit eingerichteter Collections."""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
import httpx
from services import aerion_mail as mail

DAV="DAV:"
CARD="urn:ietf:params:xml:ns:carddav"
CAL="urn:ietf:params:xml:ns:caldav"
MAX=8*1024*1024

def _validate(url):
    try:u=urlsplit(url)
    except ValueError:raise mail.MailError("invalid_dav")
    if u.scheme!="https" or not u.hostname or u.username or u.password or u.fragment:
        raise mail.MailError("invalid_dav","Eine HTTPS-Collection-URL ohne eingebettete Zugangsdaten angeben.")
    return url

def report(url,username,password,kind,*,transport=None):
    url=_validate(url)
    if kind=="contacts":
        namespace=CARD;tag="address-data"
        body=f'<c:addressbook-query xmlns:d="DAV:" xmlns:c="{CARD}"><d:prop><d:getetag/><c:address-data/></d:prop><c:filter/></c:addressbook-query>'
    elif kind=="calendar":
        namespace=CAL;tag="calendar-data"
        now=datetime.now(timezone.utc);start=(now-timedelta(days=30)).strftime("%Y%m%dT%H%M%SZ");end=(now+timedelta(days=365)).strftime("%Y%m%dT%H%M%SZ")
        body=f'<c:calendar-query xmlns:d="DAV:" xmlns:c="{CAL}"><d:prop><d:getetag/><c:calendar-data><c:expand start="{start}" end="{end}"/></c:calendar-data></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:time-range start="{start}" end="{end}"/></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>'
    else:raise ValueError()
    try:
        # Never follow a redirect or propagate credentials to returned hrefs.
        with httpx.Client(timeout=25,follow_redirects=False,transport=transport,trust_env=False) as client:
            with client.stream("REPORT",url,auth=(username,password),headers={"Depth":"1","Content-Type":"application/xml; charset=utf-8"},content=body) as r:
                if r.status_code!=207:raise mail.MailError("dav_failed",f"DAV-Abruf: HTTP {r.status_code}. Collection-URL und Zugang prüfen.")
                parts=[];size=0
                for chunk in r.iter_bytes():
                    size+=len(chunk)
                    if size>MAX:raise mail.MailError("dav_size","DAV-Antwort zu groß.")
                    parts.append(chunk)
        raw=b"".join(parts)
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():raise mail.MailError("dav_xml")
        root=ET.fromstring(raw)
        if root.tag!="{DAV:}multistatus":raise mail.MailError("dav_xml")
        out=[]
        for response in root.findall("{DAV:}response"):
            direct=response.findtext("{DAV:}status") or ""
            if direct and " 200 " not in direct:raise mail.MailError("dav_partial","Server lieferte nur ein Teilergebnis; bisherige Daten bleiben erhalten.")
            for propstat in response.findall("{DAV:}propstat"):
                status=propstat.findtext("{DAV:}status") or ""
                if " 200 " not in status:continue
                value=propstat.findtext("{DAV:}prop/{"+namespace+"}"+tag)
                if value:out.append(value)
        return out
    except mail.MailError:raise
    except Exception as e:raise mail.MailError("dav_failed","DAV-Verbindung oder Antwort konnte nicht verarbeitet werden.") from e

def contacts(payloads):
    import vobject
    result=[]
    for text in payloads:
        for card in vobject.readComponents(text):
            if card.name!="VCARD":continue
            name=str(getattr(getattr(card,"fn",None),"value","") or "")
            for field in card.contents.get("email",[]):
                address=str(field.value).strip()
                if mail.valid_address(address):
                    result.append({"name":name or address,"detail":address,"body":str(getattr(getattr(card,"note",None),"value","") or "")[:2000]})
    return result

def events(payloads):
    import vobject
    result=[]
    for text in payloads:
        for cal in vobject.readComponents(text):
            if cal.name!="VCALENDAR":continue
            for event in cal.contents.get("vevent",[]):
                start=getattr(getattr(event,"dtstart",None),"value",None)
                if start is None:continue
                end=getattr(getattr(event,"dtend",None),"value",None)
                if isinstance(start,datetime) and start.tzinfo:start=start.astimezone()
                if isinstance(end,datetime) and end.tzinfo:end=end.astimezone()
                result.append({"name":str(getattr(getattr(event,"summary",None),"value","(Termin)")),
                    "start":start.isoformat(),"end":end.isoformat() if end is not None else "",
                    "location":str(getattr(getattr(event,"location",None),"value","")),
                    "body":str(getattr(getattr(event,"description",None),"value",""))[:10000],
                    "recurring":bool(event.contents.get("rrule"))})
    return sorted(result,key=lambda r:r["start"])
