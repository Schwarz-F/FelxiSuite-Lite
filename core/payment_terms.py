"""Firmenspezifische Zahlungskonditionen: reine Werte, keine Buchungswirkung."""
from decimal import Decimal,InvalidOperation
import re

DAYS=('skonto_tage','mahn_frist_tage','mahn_frist_tage_1','mahn_frist_tage_2','mahn_frist_tage_3')
FEES=('mahn_gebuehr','mahn_gebuehr_1','mahn_gebuehr_2','mahn_gebuehr_3')
DECIMALS=('skonto_prozent',*FEES)
KEYS=frozenset(('skonto_aktiv',*DAYS,*DECIMALS))
# Original lokale standard values: proposals only until an administrator saves.
DEFAULT_TERMS={'skonto_aktiv':False,'skonto_prozent':'2.00','skonto_tage':14,'mahn_frist_tage':7,'mahn_gebuehr':'5.00',
               'mahn_frist_tage_1':7,'mahn_frist_tage_2':10,'mahn_frist_tage_3':14,
               'mahn_gebuehr_1':'5.00','mahn_gebuehr_2':'10.00','mahn_gebuehr_3':'15.00'}
MAX_DAYS=3650
MAX_FEE=Decimal('1000000.00')


def checked_terms(data):
    if type(data) is not dict or set(data)!=KEYS:raise ValueError('Zahlungskonditionen unvollständig.')
    if type(data['skonto_aktiv']) is not bool:raise ValueError('Skonto-Auswahl ungültig.')
    for key in DAYS:
        if type(data[key]) is not int or not 1<=data[key]<=MAX_DAYS:raise ValueError('Fristen müssen zwischen 1 und 3.650 Tagen liegen.')
    for key in DECIMALS:
        value=data[key]
        if type(value) is not str or not re.fullmatch(r'(?:0|[1-9][0-9]{0,6})\.[0-9]{2}',value):raise ValueError('Beträge und Prozentsätze mit maximal zwei Nachkommastellen eingeben.')
        amount=Decimal(value)
        if key=='skonto_prozent' and amount>100:raise ValueError('Skonto: 0 bis 100 % erlaubt.')
        if key in FEES and amount>MAX_FEE:raise ValueError('Mahngebühr außerhalb des technischen Wertebereichs (max. 1.000.000 EUR).')
    return dict(data)


def decimal_text(text):
    text=(text or '').strip().replace(',','.')
    if not re.fullmatch(r'[0-9]{1,7}(?:\.[0-9]{1,10})?',text):raise ValueError('Bitte gültige Zahlen eingeben.')
    try:
        value=Decimal(text)
        rounded=value.quantize(Decimal('.01'))
    except InvalidOperation:raise ValueError('Bitte gültige Zahlen eingeben.') from None
    if value!=rounded:raise ValueError('Maximal zwei Nachkommastellen erlaubt.')
    return format(rounded,'.2f')


def day_text(text):
    text=(text or '').strip()
    if not re.fullmatch(r'[0-9]{1,4}',text):raise ValueError('Fristen bitte als ganze Tage eingeben.')
    return int(text)
