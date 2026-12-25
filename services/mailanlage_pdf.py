"""Passive, druckbare E-Mail-Darstellung aus unveränderten MIME-Bytes (kein HTML-Rendern)."""
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import re
import unicodedata
from xml.sax.saxutils import escape

MAX_TEXT = 250_000


class _TextAusHTML(HTMLParser):
    _skip = {"head", "style", "script", "noscript", "template", "iframe", "object", "svg", "title", "video", "audio"}
    _block = {"div", "p", "br", "li", "td", "tr", "blockquote", "section", "header", "footer", "h1", "h2", "h3", "h4", "hr", "pre"}
    _void = {"br", "img", "hr", "input", "meta", "link", "source", "area", "base", "embed", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True); self.parts=[]; self.suppressed=[]

    def handle_starttag(self, tag, attrs):
        attr=dict(attrs); style=re.sub(r"\s+", "", str(attr.get("style") or "").lower())
        hidden=tag in self._skip or "hidden" in attr or attr.get("aria-hidden")=="true" or "display:none" in style or "visibility:hidden" in style
        if self.suppressed or hidden:
            if tag not in self._void:self.suppressed.append(tag)
            return
        if tag in self._block:self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.suppressed:
            if tag in self.suppressed:
                while self.suppressed:
                    if self.suppressed.pop()==tag:break
            return
        if tag in self._block:self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs);self.handle_endtag(tag)

    def handle_data(self,data):
        if not self.suppressed:self.parts.append(data)

    def text(self):
        return re.sub(r"\n[\t ]*\n(?:[\t ]*\n)+","\n\n","".join(self.parts)).strip()


def _clean(value):
    text=str(value or "").replace("\r\n","\n").replace("\r","\n").replace("\t","    ")
    return "".join(c for c in text if c=="\n" or unicodedata.category(c) not in ("Cc","Cf","Cs"))


def mail_inhalt(data):
    from services.dokument_anhaenge import MAX_BYTES
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_BYTES:raise ValueError("E-Mail fehlt oder ist größer als 50 MB.")
    msg=BytesParser(policy=policy.default).parsebytes(data)
    if msg.get_content_type() in ("multipart/encrypted","application/pkcs7-mime","application/x-pkcs7-mime"):
        raise ValueError("Verschlüsselte E-Mails können nur intern als Originalanlage gespeichert werden.")
    header=[(label,_clean(msg.get(key))) for key,label in (("From","Von"),("To","An"),("Cc","Cc"),("Date","Datum"),("Subject","Betreff"))]
    body=msg.get_body(preferencelist=("plain","html"))
    text=""
    if body is not None:
        try:text=_clean(body.get_content())
        except (ValueError,TypeError,LookupError) as exc:raise ValueError("Mailtext konnte nicht lesbar dekodiert werden.") from exc
        if body.get_content_type()=="text/html":
            parser=_TextAusHTML();parser.feed(text);parser.close();text=parser.text()
    names=[]
    for part in msg.walk():
        if part is msg:continue
        name=part.get_filename()
        if name or part.get_content_disposition()=="attachment":
            names.append((_clean(name or "Unbenannter Anhang"),part.get_content_type()))
    if not text.strip() and not names:
        raise ValueError("Keine druckbare Mailnachricht gefunden. Bitte intern als Originalanlage speichern.")
    if text.count("\n")>10000 or sum(len(v) for _,v in header)+len(text)+sum(len(n)+len(t) for n,t in names)>MAX_TEXT:
        raise ValueError("Die E-Mail ist für eine vollständige PDF-Anlage zu lang. Bitte intern als Originalanlage speichern.")
    return header,text,names


def pdf_bytes(data):
    header,text,names=mail_inhalt(data)
    import reportlab
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib import colors
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer
    fonts=Path(reportlab.__file__).parent/"fonts"
    for name,file in (("MailanlageSans","Vera.ttf"),("MailanlageBold","VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():pdfmetrics.registerFont(TTFont(name,str(fonts/file)))
    normal=ParagraphStyle("mail-text",fontName="MailanlageSans",fontSize=10.4,leading=14.5,spaceAfter=5,splitLongWords=True)
    small=ParagraphStyle("mail-meta",parent=normal,fontSize=9.4,leading=12.4,textColor=colors.HexColor("#404040"))
    title=ParagraphStyle("mail-title",parent=normal,fontName="MailanlageBold",fontSize=17,leading=22,spaceAfter=14)
    heading=ParagraphStyle("mail-section",parent=normal,fontName="MailanlageBold",fontSize=11.2,spaceBefore=12,keepWithNext=True)
    def p(value,style=normal):
        return Paragraph(escape(value).replace("\n","<br/>"),style)
    story=[p("E-Mail",title)]
    story.extend(p(f"{key}: {value or '–'}",small) for key,value in header)
    story.append(p("Nachricht",heading))
    # Separate physical lines allow the layout engine to split long messages safely.
    for block in (text or "Kein druckbarer Nachrichtentext.").split("\n"):
        story.append(p(block) if block else Spacer(1,7))
    story.append(p("MIME-Anhänge",heading))
    if names:
        story.append(p("Folgende Anhänge waren in der Originalmail enthalten. Ihre Dateien selbst sind nicht Bestandteil dieser PDF-Anlage.",small))
        story.extend(p(f"{name} ({kind})",small) for name,kind in names)
    else:story.append(p("Keine Dateianhänge enthalten.",small))
    buf=BytesIO();doc=SimpleDocTemplate(buf,pagesize=A4,leftMargin=42,rightMargin=42,topMargin=42,bottomMargin=44,title="E-Mail-Anlage")
    doc.build(story)
    return buf.getvalue()
