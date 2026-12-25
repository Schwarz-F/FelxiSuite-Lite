"""Fehlersicherer Lesezugriff auf zentral gespeicherte Lagerbewegungen."""
from services.server_client import ServerError


def allowed(client,session):
    return bool(session and not session.expired and 'inventory_journal' in client.features and client.inventory_allowed(session,'read'))


def fetch(client,session,query):
    if not allowed(client,session):raise ServerError('Lagerjournal nicht freigegeben.',403)
    if not isinstance(query,dict) or not set(query)<={'action','article','actor','site_id','date_from','date_until'}:
        raise ValueError('Ungültige Journalfilter.')
    return client._request('GET','/inventory/journal',session=session,params={**query,'limit':500})
