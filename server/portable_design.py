"""Portable subset of the native ReportLab JSON spec, no path/URL/code evaluation.

The shared registry never executes a spec. Native preview validates again before
the actual ReportLab renderer; unsupported private/local resources stay local.
"""
from copy import deepcopy
from html.parser import HTMLParser
from hashlib import sha256
from io import BytesIO
import base64,json,math,re,unicodedata

MAX_BYTES=512*1024
STORY_TYPES=frozenset({"paragraph","heading","signature_block","spacer","table","page_break","image"})
DECORATION_TYPES=frozenset({"document_header","text","line","rect","image","page_number"})
FONTS=frozenset({"Helvetica","Helvetica-Bold","Helvetica-Oblique","Helvetica-BoldOblique",
                 "Times-Roman","Times-Bold","Times-Italic","Times-BoldItalic",
                 "Courier","Courier-Bold","Courier-Oblique","Courier-BoldOblique"})
NAME=re.compile(r"[A-Za-z_][A-Za-z0-9_ -]{0,79}\Z")
TYPE_CODES={"confirmation":"Bestellbestätigung","delivery":"Lieferschein","service":"Leistungsnachweis","invoice":"Rechnung"}
BASE_TYPE_CODES=dict(TYPE_CODES)
CONTRACT_TYPE_CODES={"contract_service":"Dienstleistungsvertrag","contract_custom":"Eigener Vertrag"}
TYPE_CODES.update(CONTRACT_TYPE_CODES)
TRAVEL_TYPE_CODES={"travel_planning":"Reiseplanung"}
TYPE_CODES.update(TRAVEL_TYPE_CODES)
CREDITOR_TYPE_CODES={"creditor_invoice":"Rechnung (Eingang)"}
TYPE_CODES.update(CREDITOR_TYPE_CODES)
def type_codes(contract=False,travel=False,creditor=False):
    return {**BASE_TYPE_CODES,**(CONTRACT_TYPE_CODES if contract else {}),**(TRAVEL_TYPE_CODES if travel else {}),**(CREDITOR_TYPE_CODES if creditor else {})}
COLOR=re.compile(r"#[a-fA-F0-9]{6}(?:[a-fA-F0-9]{2})?\Z")
LENGTH=re.compile(r"[0-9]{1,4}(?:[.,][0-9]{1,3})?(?:mm|cm|in|pt|px)?\Z")
PAGE_COORD=re.compile(r"\{page_[wh]\}\s*[-+]\s*[0-9]{1,3}(?:[.]\d{1,2})?\s*(?:mm|cm|pt|px)\Z")


def _bad(msg="Nicht unterstütztes portables ReportLab-Layout."):raise ValueError(msg)
def _dict(x,keys):
    if type(x) is not dict or set(x)-set(keys):_bad()
    return x
def _bool(x):
    if type(x) is not bool:_bad()
def _number(x,lo=0,hi=1000):
    if type(x) not in (int,float) or not math.isfinite(x) or not lo<=x<=hi:_bad("Ungültiges Layoutmaß.")
def _text(x,maxlen=2000):
    if type(x) is not str or len(x)>maxlen or any(unicodedata.category(c).startswith("C") and c not in "\n\r\t" for c in x):_bad("Ungültiger Vorlagentext.")
def _color(x):
    if type(x) is not str or (x not in ("","black","white","red","gray","grey","transparent") and not COLOR.fullmatch(x)):_bad("Nur feste Farben erlaubt.")
def _font(x):
    if x not in FONTS:_bad("Nur integrierte ReportLab-Schriften erlaubt.")
def _length(x):
    if type(x) in (int,float):_number(x,0,842);return
    if type(x) is not str or not LENGTH.fullmatch(x):_bad("Nur feste Längen mit Einheit erlaubt.")
    number=float(re.match(r"[0-9]+(?:[.,][0-9]+)?",x).group().replace(",","."))
    factors={"mm":2.83464567,"cm":28.3464567,"in":72,"pt":1,"px":1}
    unit=next((key for key in factors if x.endswith(key)),"pt")
    _number(number*factors[unit],0,842)
def _coord(x):
    if type(x) is str and PAGE_COORD.fullmatch(x):return
    _length(x)
def _lengthlist(x):
    if x in (None,""):return
    values=x if type(x) is list else re.split(r"[;,]",x) if type(x) is str else None
    if not values or len(values)>20:_bad()
    for v in values:_length(v.strip() if type(v) is str else v)


class _Markup(HTMLParser):
    allowed={"b","i","u","strong","em","br","font","sup","sub"}
    def __init__(self):super().__init__(convert_charrefs=False)
    def handle_starttag(self,tag,attrs):
        if tag not in self.allowed or (tag!="font" and attrs):_bad("Unzulässiges Text-Markup (Datei/URL/Code gesperrt).")
        for key,value in attrs:
            if key=="color":_color(value)
            elif key=="face":_font(value)
            elif key=="size":
                if not re.fullmatch(r"[0-9]{1,2}",value or ""):_bad()
                _number(int(value),4,72)
            else:_bad()
    def handle_startendtag(self,tag,attrs):self.handle_starttag(tag,attrs)
    def handle_endtag(self,tag):
        if tag not in self.allowed:_bad()
    def handle_decl(self,decl):_bad()
    def handle_pi(self,data):_bad()
    def handle_comment(self,data):_bad()


def _markup(value):
    _text(value);_Markup().feed(value)


def _image(value):
    if value=="":return
    if type(value) is not str or not value.startswith(("data:image/png;base64,","data:image/jpeg;base64,")):_bad("Bilder nur eingebettet als PNG/JPEG, keine Dateipfade oder URLs.")
    try:
        prefix,encoded=value.split(",",1);raw=base64.b64decode(encoded,validate=True)
        if not 1<=len(raw)<=180000 or base64.b64encode(raw).decode()!=encoded:_bad("Eingebettetes Bild zu groß.")
        from PIL import Image
        with Image.open(BytesIO(raw)) as im:
            if im.format!=("PNG" if prefix.startswith("data:image/png") else "JPEG") or im.width>2048 or im.height>2048 or getattr(im,"n_frames",1)!=1:_bad("Nur kompakte, statische Rasterbilder erlaubt.")
            im.verify()
    except Exception:raise ValueError("Ungültiges oder zu großes eingebettetes Bild.") from None


def _props(node,kind):
    typ=node["type"];p=node["props"]
    common={"spaceBefore","spaceAfter"}
    keys={
      "paragraph":common|{"text","style","align","fontName","fontSize","leading","textColor","keepWithNext","outlineLevel"},
      "heading":common|{"text","style","align","fontName","fontSize","leading","textColor","keepWithNext","level","toc","vertragAbschnitt","vertragUnterschrift"},
      "signature_block":{"title","fieldCount","layout","label1","label2","label3","label4","style","cellStyle","fieldHeight","gap","showDate","dateLabel"},
      "spacer":{"height","width"},
      "page_break":set(),
      "table":common|{"data","cellStyle","colWidths","rowHeights","headerRow","headerColor","headerTextColor","borders","borderColor","borderWidth","altRow","altColor","repeatRows","hAlign","splitInRow","commands","sortwareRows","sortwareColumns"},
      "document_header":{"company_text","recipient_text","details_text","sender_text","sortwareImageId","file","show_logo"},
      "text":{"text","x","y","align","font","size","color","rotation"},
      "page_number":{"text","x","y","align","font","size","color","rotation","format"},
      "line":{"x1","y1","x2","y2","color","thickness","dash"},
      "rect":{"x","y","width","height","fill","stroke","thickness","radius"},
      "image":{"file","sortwareImageId","x","y","width","height","align","hAlign","keepAspect","preserveAspectRatio","caption","spaceBefore","spaceAfter","mask","useDPI"},
    }[typ]
    _dict(p,keys)
    for k,v in p.items():
        if k in ("file",):_image(v)
        elif k in ("sortwareImageId",):
            if v not in ("","firma.logo"):_bad("Nur ausdrücklich eingebettete Logos in zentralen Layouts.")
        elif k in ("text","company_text","recipient_text","details_text","sender_text","caption"):_markup(v)
        elif k in ("title","label1","label2","label3","label4","dateLabel"):
            _text(v,160)
            if "{{" in v:_bad("Signature labels must be literal.")
        elif k=="fieldCount":
            if type(v) is not int or not 1<=v<=4:_bad()
        elif k=="layout":
            if v not in ("rows","columns"):_bad()
        elif k=="fieldHeight":_number(v,15,85)
        elif k=="gap":_number(v,0,36)
        elif k=="level":
            if type(v) is not int or not 0<=v<=5:_bad()
        elif k in ("toc","vertragAbschnitt","vertragUnterschrift","showDate"):_bool(v)
        elif k in ("style","cellStyle"):
            if type(v) is not str or not NAME.fullmatch(v):_bad()
        elif k in ("font","fontName"):_font(v)
        elif k in ("color","textColor","fill","stroke","headerColor","headerTextColor","borderColor","altColor"):_color(v)
        elif k in ("x","y","x1","x2","y1","y2"):_coord(v)
        elif k in ("width","height","spaceBefore","spaceAfter"):_length(v)
        elif k in ("colWidths","rowHeights"):_lengthlist(v)
        elif k in ("fontSize","leading","size","radius","thickness","borderWidth"):_number(v,0,100)
        elif k=="rotation":_number(v,-360,360)
        elif k=="outlineLevel":
            if type(v) is not int or not -1<=v<=6:_bad()
        elif k=="repeatRows":
            if type(v) is not int or not 0<=v<=10:_bad()
        elif k in ("headerRow","altRow","splitInRow","show_logo","keepAspect","preserveAspectRatio","keepWithNext","useDPI"):_bool(v)
        elif k in ("align","hAlign"):
            if v not in ("left","right","center","justify","LEFT","RIGHT","CENTER","JUSTIFY"):_bad()
        elif k=="borders":
            if v not in ("all","horizontal","vertical","outer","none"):_bad()
        elif k=="commands":
            if type(v) is not list or len(v)>5:_bad()
            for item in v:
                _dict(item,{"command","start","end","values"})
                if set(item)!={"command","start","end","values"} or item["start"]!=[0,0] or item["end"]!=[-1,-1] or any(type(i) is not int for i in item["start"]+item["end"]) or type(item["values"]) is not list or len(item["values"])!=1:_bad()
                if item["command"]=="BACKGROUND":_color(item["values"][0])
                elif item["command"] in ("LEFTPADDING","RIGHTPADDING","TOPPADDING","BOTTOMPADDING"):_number(item["values"][0],0,18)
                else:_bad("Unsupported portable table command.")
        elif k=="mask":
            if v not in ("auto","",None):_bad()
        elif k=="dash":
            if type(v) is not str or not re.fullmatch(r"[0-9. ]{0,30}",v):_bad()
        elif k=="format":_markup(v)
        elif k=="sortwareRows":
            if v not in ("","positionen"):_bad("Nur autorisierte Positionsdaten erlaubt.")
        elif k=="sortwareColumns":
            _text(v,300)
            if v and not re.fullmatch(r"[A-Za-z0-9_:; äöüÄÖÜß.%/-]{1,300}",v):_bad()
        elif k=="data":
            if type(v) is not list or not 1<=len(v)<=60:_bad()
            for row in v:
                if type(row) is not list or not 1<=len(row)<=15:_bad()
                for cell in row:_markup(cell)
    if kind=="output":
        for key in ("text","company_text","recipient_text","sender_text","caption","format"):
            if re.search(r"\{\{\s*(?!firma\.|kunde\.)[A-Za-z_]",p.get(key,"") or ""):
                _bad("Dokumentvariablen gehören in den Dokumentinhalt, nicht in den Briefkopf.")
    if typ=="document_header" and kind=="output" and p.get("details_text"):_bad("Belegdaten gehören in den Dokumentinhalt, nicht in den zentralen Briefkopf.")
    if typ=="document_header" and kind!="output":_bad("Kopfzeile im zentralen Ausgabetyp verwalten.")


def validate_design(spec,kind):
    if type(spec) is dict and "_sortware_creditor_invoice_template" in spec:
        if kind!="template":_bad()
        from server.creditor_design import validate_creditor_design
        return validate_creditor_design(spec)
    if type(spec) is dict and "_sortware_reiseplanung_template" in spec:
        if kind!="template":_bad()
        from server.travel_design import validate_travel_design
        return validate_travel_design(spec)
    if kind not in ("template","output"):_bad()
    root=_dict(spec,{"version","name","meta","page","build","fonts","styles","decorations","story","output_format"})
    if root.get("version")!="1.0":_bad()
    name=root.get("name");_text(name,160)
    if not name.strip() or name!=name.strip():_bad("Vorlagenname fehlt.")
    meta=_dict(root.get("meta",{}),{"title","author","subject"})
    for val in meta.values():_text(val,500)
    page=_dict(root.get("page"),{"size","orientation","columns","margins","gutter"})
    if page.get("size")!="A4" or page.get("orientation","portrait")!="portrait" or page.get("columns",1)!=1:_bad("Zentraler Pilot: A4 Hochformat und eine Spalte.")
    margins=_dict(page.get("margins"),{"top","right","bottom","left"})
    for val in margins.values():_length(val)
    _length(page.get("gutter","6mm"))
    build=_dict(root.get("build",{}),{"compression","pdf_version","toc"})
    if build.get("toc",False) is not False or build.get("pdf_version","1.7") not in ("1.4","1.5","1.6","1.7"):_bad()
    _bool(build.get("compression",True))
    if root.get("fonts",[])!=[]:_bad("Lokale Schriftdateien sind im zentralen Pilot nicht erlaubt.")
    styles=root.get("styles",{})
    if type(styles) is not dict or len(styles)>20:_bad()
    for label,style in styles.items():
        if not NAME.fullmatch(label):_bad()
        _dict(style,{"parent","fontName","fontSize","leading","textColor","backColor","alignment","spaceBefore","spaceAfter","leftIndent","rightIndent","firstLineIndent","keepWithNext"})
        for key,v in style.items():
            if key=="parent":
                if type(v) is not str or not NAME.fullmatch(v):_bad()
            elif key=="fontName":_font(v)
            elif key in ("textColor","backColor"):_color(v)
            elif key=="alignment":
                if v not in ("left","right","center","justify",0,1,2,4):_bad()
            elif key=="keepWithNext":_bool(v)
            else:_length(v)
    for name2 in styles:
        seen={name2};parent=styles[name2].get("parent")
        while parent in styles:
            if parent in seen:_bad("Zyklische Stilvererbung.")
            seen.add(parent);parent=styles[parent].get("parent")
    deco=_dict(root.get("decorations"),{"all","first","later"})
    story=root.get("story")
    if type(story) is not list or (kind=="output" and story):_bad()
    ids=set();headers=0
    for zone,nodes in [("story",story),*[(key,deco.get(key,[])) for key in ("all","first","later")]]:
        if type(nodes) is not list or len(nodes)>100:_bad()
        for node in nodes:
            _dict(node,{"id","type","props","children"})
            ident=node.get("id")
            if type(ident) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",ident) or ident in ids or len(ids)>=150:_bad()
            ids.add(ident)
            typ=node.get("type")
            if typ not in (STORY_TYPES if zone=="story" else DECORATION_TYPES) or node.get("children",[])!=[]:_bad()
            if typ=="document_header":headers+=1
            _props(node,kind)
    if kind=="output":
        if headers!=1:_bad("Ausgabetyp benötigt genau eine native Kopfzeile.")
        fmt=_dict(root.get("output_format"),{"art","umschlag","brief_form","positions","styles"})
        if fmt.get("art") not in ("digital","brief") or fmt.get("brief_form","B") not in ("A","B") or fmt.get("umschlag","din-lang") not in ("din-lang","c6-5","c5","c4","ohne-fenster"):_bad()
        positions=_dict(fmt.get("positions",{}),{"company_text","recipient_text","sender_text","logo"})
        for rect in positions.values():
            _dict(rect,{"x","top","width","height"})
            for val in rect.values():_number(val,0,297)
            if rect.get("width",1)<=0 or rect.get("height",1)<=0 or rect.get("x",0)+rect.get("width",0)>210 or rect.get("top",0)+rect.get("height",0)>297:_bad("Kopfbereich außerhalb A4.")
        format_styles=_dict(fmt.get("styles",{}),{"company_text","recipient_text","sender_text"})
        for style in format_styles.values():
            _dict(style,{"fontName","fontSize","color","align"})
            if "fontName" in style:_font(style["fontName"])
            if "fontSize" in style:_number(style["fontSize"],4,72)
            if "color" in style:_color(style["color"])
            if "align" in style and style["align"] not in ("left","center","right"):_bad()
    elif "output_format" in root:_bad()
    raw=canonical(root)
    if len(raw)>MAX_BYTES:_bad("Vorlage größer als 512 KiB.")
    return deepcopy(root)


def canonical(spec):
    return json.dumps(spec,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
def design_hash(spec):return sha256(canonical(spec)).hexdigest()

def starter(kind,name,code="confirmation"):
    root={"version":"1.0","name":name,"meta":{"title":name,"author":"","subject":""},
          "page":{"size":"A4","orientation":"portrait","columns":1,"margins":{"top":"20mm","right":"15mm","bottom":"20mm","left":"15mm"},"gutter":"6mm"},
          "build":{"compression":True,"pdf_version":"1.7","toc":False},"fonts":[],"styles":{},
          "decorations":{"all":[],"first":[],"later":[]},"story":[]}
    def node(ident,typ,props):return {"id":ident,"type":typ,"props":props,"children":[]}
    if kind=="output":
        root["output_format"]={"art":"digital","umschlag":"din-lang","brief_form":"B","positions":{},"styles":{}}
        root["decorations"]["all"]=[node("header","document_header",{"company_text":"<b>{{firma.name}}</b><br/>{{firma.adresse}}<br/>{{firma.kontakt}}",
            "recipient_text":"{{kunde.name}}<br/>{{kunde.adresse}}","sender_text":"{{firma.name}} | {{firma.adresse}}",
            "sortwareImageId":"firma.logo","file":"","show_logo":True})]
    else:
        if code in CREDITOR_TYPE_CODES:
            from server.creditor_design import creditor_variant
            return creditor_variant(starter("template",name,"invoice"))
        if code in TRAVEL_TYPE_CODES:
            from server.travel_design import baseline
            native=baseline();native["name"]=name;native["meta"]["title"]=name
            return validate_design(native,kind)
        if code in CONTRACT_TYPE_CODES:
            from integrations.reportlab_designer.vendor.vertrags_demo import modernes_layout
            native=modernes_layout()
            if code=="contract_custom":native["story"][0]["props"]["text"]="{{custom.vertrag.titel}}"
            root.update(native)
            return validate_design(root,kind)
        financial=code in ("confirmation","invoice")
        cols="name:Artikel;menge:Menge;einheit:Einheit"+(";preis_fmt:Einzelpreis;gesamt_fmt:Gesamt" if financial else "")
        if code=="invoice":cols="artikelnr:Nr;"+cols
        root["story"]=[node("title","paragraph",{"text":"{{beleg.titel}}","style":"Normal","fontName":"Helvetica-Bold","fontSize":12,"leading":15,"spaceAfter":"2mm","textColor":"#222222"}),
                      node("number","paragraph",{"text":"{{beleg.nummer_label}}: {{beleg.nummer}}<br/>Datum: {{beleg.datum}}<br/>Issuer: {{beleg.bearbeiter}}","style":"Normal"}),
                      node("positions","table",{"sortwareRows":"positionen","sortwareColumns":cols,"data":[[c.split(":",1)[1] for c in cols.split(";")]],
                           "headerRow":True,"headerColor":"#ffffff","headerTextColor":"#222222","borders":"horizontal","borderColor":"#9a9a9a","borderWidth":0.45,"altRow":False,"repeatRows":1,"cellStyle":"Normal"}),
                      node("details","paragraph",{"text":"{{beleg.intro_text}}","style":"Normal"}),
                      node("footer","paragraph",{"text":"{{beleg.bemerkung}}","style":"Normal"})]
        if financial:root["story"].insert(3,node("total","paragraph",{"text":"Gesamt: {{beleg.gesamt}}","style":"Normal"}))
    return validate_design(root,kind)
