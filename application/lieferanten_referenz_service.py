"""Quellgebundene Lieferantenpflege: keine Kopie, kein Loeschen der Quelle."""
from dataclasses import dataclass
from copy import deepcopy
from math import isfinite
from core import storage
from core.record_operations import DatensatzKonflikt
from core.kunden_scope import sichtbar, profilname
from core.kunden_adresse import adresszeilen
from core.stammdaten_freigaben import (_aktiv,_wert,_ursprung_id,pruefe_mapping,
    firmen_lieferadresse,LIEFERANTEN_EIGENSCHAFTEN)
from core.stammdaten_feldkatalog import editor_konfiguration
from core.stammdaten_eigenschaften import laden
from repositories.kunden_repository import KundenRepository
from repositories.firmen_repository import FirmenRepository
from application.kunden_service import KundenService

ADDRESS=frozenset(('name2','strasse','adresszusatz','plz','ort','land'))
CUSTOMER_FIELDS=ADDRESS|{'name','ansprechpartner','telefon','email','ustid'}
COMPANY_FIELDS=frozenset(('name','kontakt','telefon','email','ustid'))
FORM_FIELDS=ADDRESS|{'name','ansprechpartner','telefon','email','ust_id'}|LIEFERANTEN_EIGENSCHAFTEN


@dataclass(frozen=True)
class Referenzstand:
    bereich: str
    ident: str
    key: str
    fingerprint: str
    mapping: tuple
    rule_mapping: tuple
    address_fields: frozenset
    extras: frozenset
    profil: str|None
    @property
    def editable(self):
        return frozenset(k for k,_ in self.mapping)|self.address_fields|self.extras


def _rechte(bereich,session):
    if session is None:return
    keys=('tab_warenwirtschaft','akt_wws_lieferanten') + (('tab_kunden','akt_kunden_bearbeiten') if bereich=='kunden' else ('tab_einstellungen',))
    if not all(session.darf(key) for key in keys):raise PermissionError('Ursprungsbereich darf nicht bearbeitet werden.')


def _resolve(ref,profil,session):
    bereich=ref.get('quelle_bereich')
    if bereich not in ('kunden','firmen'):raise ValueError('Nur eindeutige Kunden-/Firmenfreigaben bearbeitbar.')
    _rechte(bereich,session)
    repo=KundenRepository() if bereich=='kunden' else FirmenRepository()
    field='kundennr' if bereich=='kunden' else 'profil_name'
    ident=str(ref.get('quelle_id') or '')
    expected=('firma:' if bereich=='firmen' else 'kunden:')+ident
    if not ident or ref.get('id')!=expected:raise DatensatzKonflikt('Ursprungsidentitaet nicht eindeutig.')
    matches=[r for r in repo.alle() if _ursprung_id(bereich,r)==ident]
    if len(matches)!=1 or not matches[0].get(field):raise DatensatzKonflikt('Ursprungsdatensatz nicht eindeutig.')
    raw,revision=repo.hole(matches[0][field])
    if raw is None or _ursprung_id(bereich,raw)!=ident:raise DatensatzKonflikt('Ursprungsdatensatz wurde geaendert.')
    if bereich=='kunden' and (raw.get('archiviert') or (profil is not None and not sichtbar(raw,aktives_profil=profil))):raise PermissionError('Kunde nicht im aktuellen Firmenkontext freigegeben.')
    cfg=editor_konfiguration(bereich,laden(bereich))
    rules=[f for f in cfg.get('felder',[]) if f.get('typ')=='Ja/Nein' and isinstance(f.get('freigabe'),dict) and f['freigabe'].get('ziel')=='lieferanten' and _aktiv(_wert(raw,f['key']))]
    if len(rules)!=1 or rules[0]['key']!='kann_als_lieferant' or raw.get('kann_als_lieferant') is not True:raise DatensatzKonflikt('Freigabe nicht eindeutig oder nicht mehr vorhanden.')
    mapping=pruefe_mapping(rules[0]['freigabe'].get('zuordnungen',{}))
    supported=CUSTOMER_FIELDS if bereich=='kunden' else COMPANY_FIELDS
    inverse={dst:src for src,dst in mapping.items() if src in supported and dst in FORM_FIELDS and list(mapping.values()).count(dst)==1 and dst not in LIEFERANTEN_EIGENSCHAFTEN}
    addresses=frozenset()
    if bereich=='firmen' and firmen_lieferadresse(raw)[1]:addresses=ADDRESS-set(mapping.values())
    extras=LIEFERANTEN_EIGENSCHAFTEN-set(mapping.values())
    stand=Referenzstand(bereich,ident,str(raw[field]),revision,tuple(sorted(inverse.items())),tuple(sorted(mapping.items())),frozenset(addresses),frozenset(extras),None if profil is None else profilname(profil))
    return stand,raw,repo


def stand_erstellen(ref,profil=None,session=None):
    with storage.transaction():
        stand,raw,_=_resolve(ref,profil,session)
        candidates=[r for r in storage.load_lieferanten(profil) if r.get('id')==ref.get('id')]
        if len(candidates)!=1 or candidates[0]!=ref:raise DatensatzKonflikt('Lieferantenreferenz inzwischen geaendert.')
        return stand


def _checked(d):
    if type(d) is not dict or set(d)-FORM_FIELDS:raise ValueError('Ungueltige Lieferantenfelder.')
    for key,value in d.items():
        if key in ('zahlungsziel_tage','skonto_tage'):
            if type(value) is not int or not 0<=value<=180:raise ValueError('Ungueltige Frist.')
        elif key=='skonto_prozent':
            if type(value) not in (int,float) or not isfinite(value) or not 0<=value<=30:raise ValueError('Ungueltiger Skonto.')
        elif key=='status':
            if value not in ('Aktiv','Inaktiv'):raise ValueError('Ungueltiger Status.')
        elif type(value) is not str or len(value)>8000 or (key=='name' and not value.strip()):raise ValueError('Ungueltiger Lieferantenwert.')
    return dict(d)


def aendern(ref,stand,changes,*,profil=None,session=None,entfernen=False):
    changes=_checked(changes)
    if not isinstance(stand,Referenzstand):raise ValueError('Quellstand fehlt.')
    if entfernen and changes:raise ValueError('Freigabeaufhebung ist eine getrennte Aktion.')
    with storage.transaction():
        current,raw,repo=_resolve(ref,profil,session)
        if current!=stand:raise DatensatzKonflikt('Ursprungsdatensatz/Freigabe wurde geaendert. Bitte neu laden.')
        if set(changes)-stand.editable:raise PermissionError('Felder nicht eindeutig rueckschreibbar.')
        updates={}
        if entfernen:updates['kann_als_lieferant']=False
        else:
            inverse=dict(stand.mapping)
            for k,v in changes.items():
                if k in inverse:updates[inverse[k]]=v
            if stand.bereich=='kunden' and set(updates)&ADDRESS:
                # Die bestehende native Belegadresse bleibt zur neuen
                # Stammdatenanschrift konsistent. Bei legacy Zeilen werden
                # die bewussten Zielwerte zugrunde gelegt.
                from core.kunden_adresse import adressfelder
                base=raw
                zeilen=raw.get('adresse_zeilen')
                if isinstance(zeilen,list) and all(isinstance(z,str) for z in zeilen) and zeilen and not any(raw.get(k) for k in ('name2','strasse','plz','ort')):
                    base={**raw,**adressfelder(zeilen,raw)}
                result={**base,**updates}
                updates['adresse_zeilen']=adresszeilen(*(result.get(k,'') for k in ('name2','strasse','plz','ort','land')),adresszusatz=result.get('adresszusatz',''))
                # Wenn die alte Anschrift nur in Zeilen vorlag, alle nun
                # strukturierten Werte konsistent mit derselben Adresse ablegen.
                for key in ADDRESS:updates.setdefault(key,result.get(key,''))
            elif stand.bereich=='firmen' and set(changes)&stand.address_fields:
                felder,ok=firmen_lieferadresse(raw)
                if not ok:raise DatensatzKonflikt('Freitextanschrift im Firmenprofil bearbeiten.')
                felder.update({k:v for k,v in changes.items() if k in stand.address_fields})
                zeilen=adresszeilen(*(felder[k] for k in ('name2','strasse','plz','ort','land')),adresszusatz=felder['adresszusatz'])
                if (raw.get('adresse_zeilen') or []) and raw['adresse_zeilen'][-1].strip()=='Deutschland' and felder['land']=='Deutschland':zeilen.append('Deutschland')
                updates['adresse_zeilen']=zeilen
            extra={k:v for k,v in changes.items() if k in stand.extras}
            if extra:
                alt=raw.get('lieferanten_eigenschaften') or {}
                if not isinstance(alt,dict):raise DatensatzKonflikt('Ungueltige Kreditorenkonditionen im Ursprungsdatensatz.')
                updates['lieferanten_eigenschaften']={**alt,**extra}
        if not updates:return False
        if stand.bereich=='kunden':
            KundenService(repo,session=session).speichern({'name':raw.get('name'),**updates},original_nummer=stand.key,erwartet=stand.fingerprint)
        else:
            # Profilname/ID/Akte/Mailkontext werden beim Aendern
            # ausschliesslich gemappter Werte niemals neu normalisiert.
            repo.aendern(stand.key,{**raw,**updates},stand.fingerprint)
    return True
