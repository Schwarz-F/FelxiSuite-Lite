"""Zentraler Berichtszugriff ohne lokale Bestandsdaten."""
from services.server_client import ServerError
from application.inventory_reports_data_source import PERIODS


def allowed(client,session):
    return bool(session and not session.expired and 'inventory_reports' in client.features and client.inventory_allowed(session,'read'))


def fetch(client,session,period):
    if not allowed(client,session):raise ServerError('WWS-Berichte nicht freigegeben.',403)
    if period not in PERIODS.values():raise ValueError('Ungültiger Berichtszeitraum.')
    return client._request('GET','/inventory/reports',session=session,params={'period':period})
