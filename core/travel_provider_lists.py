"""Canonical central Reiseplanung suggestions; display names, never URLs."""
import re,unicodedata
from core.reise_anbieter import STANDARD_ANBIETER

MAX_PER_CATEGORY=100
MAX_NAME=120


def normalize(raw):
    if type(raw) is not dict or set(raw)-set(STANDARD_ANBIETER):raise ValueError('Unsupported provider list category')
    result={}
    for key,items in raw.items():
        if type(items) is not list or len(items)>MAX_PER_CATEGORY:raise ValueError('Invalid provider list')
        clean=[];seen=set()
        for value in items:
            if type(value) is not str:raise ValueError('Invalid provider name')
            value=unicodedata.normalize('NFC',value.strip())
            if (not value or len(value)>MAX_NAME or any(c in value for c in ('/','\\','@','<','>'))
                    or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:',value)
                    or any(unicodedata.category(c).startswith('C') or unicodedata.category(c) in ('Zl','Zp') for c in value)):
                raise ValueError('Only provider display names are supported')
            canonical=unicodedata.normalize('NFKC',value).casefold()
            if canonical in seen:raise ValueError('Duplicate provider name')
            seen.add(canonical);clean.append(value)
        result[key]=clean
    return result
