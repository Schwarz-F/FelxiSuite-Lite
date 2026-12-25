"""Versioned output formats, shared by the host and the isolated designer."""
from copy import deepcopy
from pathlib import Path
import math
import re
try:
    from .sortware_library import Bibliothek, VorlagenFehler, blank_spec, _lock
    from .document_header import DEFAULTS, CONTENT_KEYS, _info_lines, _info_var
except ImportError:
    from sortware_library import Bibliothek, VorlagenFehler, blank_spec, _lock
    from document_header import DEFAULTS, CONTENT_KEYS, _info_lines, _info_var


def format_spec(name='Neuer Ausgabetyp', *, art='digital', umschlag='din-lang'):
    spec=blank_spec(name)
    spec['output_format']={'art':art, 'umschlag':umschlag, 'brief_form':'B', 'positions':{},'styles':{}}
    spec['decorations']['all']=[{'id':'output_header','type':'document_header',
        'props':{k: deepcopy(v) for k, v in DEFAULTS.items() if k != 'details_text'},'children':[]}]
    return spec


_FORMAT_TOKEN = re.compile(r"\{\{\s*([#/]?)\s*([\w.]+)\s*\}\}")
_FORMAT_BLOCK = re.compile(r"\{\{\s*#\s*([\w.]+)\s*\}\}[\s\S]*?\{\{\s*/\s*\1\s*\}\}")


def _beleg_variable(key):
    return bool(_info_var(key) or key.lower().startswith(("beleg.", "position.", "item."))
                or key.lower() in {"titel", "typ", "betreff", "bemerkung", "zahlung_zeilen",
                                   "summe_brutto", "summe_netto", "zahlbetrag"})


def _ohne_belegvariablen(value):
    """Preserve branding; remove whole labels that only describe a document field."""
    if not isinstance(value, str) or not any(_beleg_variable(key) for _, key in _FORMAT_TOKEN.findall(value)):
        return value
    lines = []
    for line in _info_lines(value):
        keys = [key for _, key in _FORMAT_TOKEN.findall(line)]
        if keys and all(_beleg_variable(key) for key in keys):
            continue
        line = _FORMAT_BLOCK.sub(lambda m: "" if _beleg_variable(m[1]) else m[0], line)
        line = _FORMAT_TOKEN.sub(lambda m: "" if _beleg_variable(m[2]) else m[0], line)
        line = line.strip(" \t·|–")
        if line:
            lines.append(line)
    return "<br/>".join(lines)


def _format_ohne_belegdaten(spec):
    result = deepcopy(spec)
    has_note = False

    def visit(nodes):
        nonlocal has_note
        for node in nodes:
            props = node.get('props') or {}
            for key in (*CONTENT_KEYS, 'text', 'title', 'subtitle', 'caption'):
                if key in props:
                    props[key] = _ohne_belegvariablen(props[key])
            if node.get('type') == 'document_header':
                if props.get('details_text'):
                    has_note = True
                else:
                    props.pop('details_text', None)
            visit(node.get('children') or [])
    for nodes in (result.get('decorations') or {}).values():
        visit(nodes)
    config = result.get("output_format") or {}
    if not has_note:
        for key in ("positions", "styles"):
            if isinstance(config.get(key), dict):
                config[key].pop("details_text", None)
    return result


def validate_format(spec):
    spec = _format_ohne_belegdaten(spec)
    config=spec.get('output_format')
    if not isinstance(config,dict) or config.get('art') not in ('digital','brief'):
        raise VorlagenFehler('Bitte einen digitalen Ausgabetyp oder einen Brief wählen.')
    if config.get('brief_form','B') not in ('A','B'):
        raise VorlagenFehler('Ungültige Briefbogenform.')
    if config.get('umschlag','din-lang') not in ('din-lang','c6-5','c5','c4','ohne-fenster'):
        raise VorlagenFehler('Bitte eine der angebotenen Umschlagarten wählen.')
    try:
        from .app.spec import load_spec
    except ImportError:
        from app.spec import load_spec
    model=load_spec(spec);width,height=model.page.points()
    if any(not math.isfinite(model.page.margins.length(side)) or model.page.margins.length(side)<0 for side in ('top','right','bottom','left')):
        raise VorlagenFehler('Seitenränder müssen gültige positive Maße sein.')
    if width-model.page.margins.length('left')-model.page.margins.length('right')<72 or height-model.page.margins.length('top')-model.page.margins.length('bottom')<72:
        raise VorlagenFehler('Die Seitenränder lassen zu wenig Platz für das Dokument.')
    positions=config.get('positions') or {}
    if not isinstance(positions,dict):raise VorlagenFehler('Ungültige Kopfpositionen.')
    for field,rect in positions.items():
        if field not in ('company_text','recipient_text','details_text','sender_text','logo') or not isinstance(rect,dict):
            raise VorlagenFehler('Unbekannter Kopfbereich.')
        for key,value in rect.items():
            if key not in ('x','top','width','height') or isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0 or value>500:
                raise VorlagenFehler('Positionen müssen gültige Millimeterwerte zwischen 0 und 500 sein.')
        if rect.get('width',1)<=0 or rect.get('height',1)<=0:
            raise VorlagenFehler('Breite und Höhe müssen größer als null sein.')
        if (rect.get('x',0)+rect.get('width',0))*72/25.4>width or (rect.get('top',0)+rect.get('height',0))*72/25.4>height:
            raise VorlagenFehler('Der Kopfbereich liegt außerhalb des Papiers.')
    if spec.get('story'):
        raise VorlagenFehler('Ausgabetypen enthalten Seitenköpfe und Dekorationen; der Dokumentinhalt kommt aus der Vorlage.')
    styles=config.get('styles') or {}
    if not isinstance(styles,dict):raise VorlagenFehler('Ungültige Kopfgestaltung.')
    for field,style in styles.items():
        if field not in ('company_text','recipient_text','details_text','sender_text') or not isinstance(style,dict):
            raise VorlagenFehler('Unbekannter Kopfbereich für die Schriftgestaltung.')
        if set(style)-{'fontName','fontSize','color','align'}:raise VorlagenFehler('Unbekannte Schrifteigenschaft.')
        if style.get('fontName','Helvetica') not in ('Helvetica','Times-Roman','Courier'):
            raise VorlagenFehler('Bitte eine der angebotenen Schriftarten wählen.')
        if not isinstance(style.get('fontSize',10),(int,float)) or not 4<=style.get('fontSize',10)<=72:
            raise VorlagenFehler('Die Schriftgröße muss zwischen 4 und 72 Punkt liegen.')
        if not re.fullmatch(r'#[0-9a-fA-F]{6}',str(style.get('color','#333333'))):
            raise VorlagenFehler('Bitte eine gültige Textfarbe wählen.')
        if style.get('align','left') not in ('left','center','right'):
            raise VorlagenFehler('Ungültige Textausrichtung.')
    result=deepcopy(spec)
    for nodes in result.get('decorations',{}).values():
        for node in nodes:
            if node.get('type')=='document_header':
                for key in ('_output','_regions','_bottom','_later_bottom','_base_top','_address_geometry'):
                    node['props'].pop(key,None)
    return result


class Ausgabetypen(Bibliothek):
    def anlegen(self,name,dokumenttyp='',unternehmen='',spec=None,eigentuemer=''):
        return super().anlegen(name,'Ausgabetyp','',validate_format(spec or format_spec(name)),eigentuemer)

    def speichern(self,ident,spec,erwartet=None):
        return super().speichern(ident,validate_format(spec),erwartet)

    def duplizieren(self,ident,name=None):
        doc=self.hole(ident);spec=doc['spec']
        spec['name']=name or doc['meta']['name']+' – Kopie'
        spec['output_format'].pop('builtin_key',None)
        return self.anlegen(spec['name'],spec=spec)

    def defaults(self):
        """Create missing defaults once, including archived entries in the audit."""
        with _lock(self.root/'.initialisierung'):
            self._defaults()

    def _defaults(self):
        entries = [(self._read_builtin(meta), meta) for meta in self.liste(include_archived=True)]
        keys = {key for key, _ in entries}
        # Older revisions stay available in the catalog. At read/render time
        # validate_format strips document data without revising custom layouts.
        defaults=[('digital','Digital','digital','din-lang'),
                  ('brief-din-lang','Brief (DIN lang (Fenster links))','brief','din-lang'),
                  ('brief-c6-5','Brief (C6/5 (Fenster oben))','brief','c6-5'),
                  ('brief-c5','Brief (C5 (Fenster oben))','brief','c5'),
                  ('brief-c4','Brief (C4 (Fenster oben))','brief','c4'),
                  ('brief-ohne-fenster','Brief (Brief ohne Fenster (Etikett))','brief','ohne-fenster')]
        for key,name,art,envelope in defaults:
            if key not in keys:
                spec=format_spec(name,art=art,umschlag=envelope)
                spec['output_format']['builtin_key']=key
                self.anlegen(name,spec=spec)

    def _read_builtin(self,meta):
        # Archived versions remain on disk and are not recreated.
        import json
        with self._spec_path(meta['id'],meta['revision']).open(encoding='utf-8') as f:
            return (json.load(f).get('output_format') or {}).get('builtin_key')


def output_choice(doc):
    spec=validate_format(doc['spec']);config=spec['output_format']
    return {'art':config['art'],'umschlag':config.get('umschlag','din-lang'),
            'brief_form':config.get('brief_form','B'),'label':doc['meta']['name'],
            'format_id':doc['meta']['id'],'format_revision':doc['revision'],'format_spec':spec}


def apply_format(spec,output):
    """Compose an output sheet with a document body without editing either source."""
    chosen=(output or {}).get('format_spec')
    if not chosen:return deepcopy(spec)
    chosen=validate_format(chosen)
    result=deepcopy(spec)
    result['page']=deepcopy(chosen['page'])
    try:
        from .app.spec import load_spec,parse_length
    except ImportError:
        from app.spec import load_spec,parse_length
    page=load_spec(chosen).page
    available=page.points()[0]-page.margins.length('left')-page.margins.length('right')
    def fit_nodes(nodes,width):
        for node in nodes:
            props=node.get('props',{})
            if node.get('type')=='table' and isinstance(props.get('colWidths'),list):
                widths=[parse_length(v,0) or 0 for v in props['colWidths']]
                total=sum(widths)
                if total>width:
                    props['colWidths']=[v*width/total for v in widths]
            if node.get('type')=='image':
                image_width=parse_length(props.get('width'),0) or 0
                if image_width>width:
                    props['width']=width
                    if props.get('height'):props['height']=(parse_length(props['height'],0) or 0)*width/image_width
            if node.get('type')=='table':
                children={n.get('id'):n for n in node.get('children',[])}
                for row in props.get('data',[]):
                    for index,cell in enumerate(row):
                        if isinstance(cell,dict):
                            columns=props.get('colWidths') or []
                            cell_width=parse_length(columns[index],width) if index<len(columns) else width/max(1,len(row))
                            fit_nodes([children[i] for i in cell.get('nodes',[]) if i in children],max(24,cell_width-12))
            else:fit_nodes(node.get('children',[]),width)
    fit_nodes(result.get('story',[]),available)
    for group in ('all','first','later'):
        retained=[n for n in result.setdefault('decorations',{}).get(group,[])
                  if n.get('type') not in ('document_header','din_address')]
        for node in retained:
            if node.get('type')=='word_band' and node.get('props',{}).get('footerAnchor'):
                node['props'].update(x=page.margins.length('left'),width=available)
                fit_nodes(node.get('children',[]),available)
        additions=deepcopy(chosen.get('decorations',{}).get(group,[]))
        def prefix(nodes):
            for node in nodes:
                old=node.get('id','');node['id']='output_'+old
                # Table cell references must follow renamed child IDs.
                mapping={c.get('id'): 'output_'+c.get('id','') for c in node.get('children',[])}
                if mapping:
                    def rename(v):
                        if isinstance(v,str):return mapping.get(v,v)
                        if isinstance(v,list):return [rename(x) for x in v]
                        if isinstance(v,dict):return {k:rename(x) for k,x in v.items()}
                        return v
                    node['props']=rename(node.get('props',{}))
                prefix(node.get('children',[]))
        prefix(additions)
        result['decorations'][group]=retained+additions
    result['_applied_output']=[output.get('format_id'),output.get('format_revision')]
    return result


def preview_document(spec):
    """A built-in multi-page document; never persisted in the format library."""
    spec=validate_format(spec)
    result=deepcopy(spec)
    result['story']=[{'id':'preview_title','type':'heading','props':{'text':'Rechnung · Formatvorschau','level':0},'children':[]},
        {'id':'preview_intro','type':'paragraph','props':{'text':'Beispieldokument zur Kontrolle von Briefkopf, Anschrift und Satzspiegel.'},'children':[]},
        {'id':'preview_items','type':'table','props':{'data':[['Position','Menge','Betrag'],['Beispielleistung','2','120,00 EUR'],['Material','1','35,00 EUR']], 'colWidths':['90mm','20mm','35mm'],'headerRow':True,'headerColor':'#4a145f'},'children':[]},
        {'id':'preview_end','type':'paragraph','props':{'text':'Vielen Dank für Ihren Auftrag.'},'children':[]},
        {'id':'preview_break','type':'page_break','props':{},'children':[]},
        {'id':'preview_follow','type':'heading','props':{'text':'Folgeseite','level':1},'children':[]},
        {'id':'preview_follow_text','type':'paragraph','props':{'text':'Hier sehen Sie die wiederholte Kopfzeile und den verfügbaren Platz auf Folgeseiten.'},'children':[]}]
    result.pop('output_format',None)
    for nodes in result.get('decorations',{}).values():
        for n in nodes:
            if n.get('type')=='document_header':n['props']['_output']={'art':spec['output_format']['art'],**spec['output_format'],'format_spec':spec}
    return result
