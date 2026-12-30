"""Bounded passive PDF projection of an explicitly loaded plain-text message.

No network, MIME attachments, HTML render, external links, private account
metadata or Bcc fields may enter the public PDF. A separate confirmation
must occur before a derived PDF is stored as a draft attachment.
"""
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json,re,threading,unicodedata
from pathlib import Path

MAX_BODY=30000
MAX_LINES=1200
MAX_PAGES=48
MAX_BYTES=2*1024*1024  # fits bounded base64 JSON preview as well as attachment quota
FIELDS={"sender","recipient","received_at","subject","body","removed_links","omitted_attachments"}
_URI=re.compile(r"(?i)(?:\b[a-z][a-z0-9+.-]{1,15}://|\b(?:mailto|file|javascript|data|tel):|\bwww\.)[^\s<>]+")
_FONT_LOCK=threading.Lock()


class PublicMailPDFError(ValueError):
    """Safe user-facing refusal; never contains raw mail contents."""


def _text(value,limit,*,multiline=False):
    if type(value) is not str or len(value)>limit:raise PublicMailPDFError("Mail text exceeds the PDF limit")
    value=unicodedata.normalize("NFC",value.replace("\r\n","\n").replace("\r","\n").replace("\t","    "))
    if not multiline:value=value.replace("\n"," ")
    if len(value)>limit or any(unicodedata.category(c).startswith("C") and c!="\n" for c in value):raise PublicMailPDFError("Unsupported control characters in mail")
    return value


def _remove_links(value):
    return _URI.subn("[Link entfernt]",value)


def snapshot_from_plain_message(message,plain_body,*,omitted_attachments=0):
    """The caller supplies only the complete plain part already parsed for display.

    Compare against the actually previewed body before accepting, never fill
    a missing field by looking up the browser, filesystem or other mailbox.
    """
    if type(message) is not dict or type(plain_body) is not str or type(omitted_attachments) is not int or not 0<=omitted_attachments<=100:
        raise PublicMailPDFError("Invalid mail projection")
    # The main preview removes ASCII controls; refuse different or truncated
    # content rather than surprising the user with an unseen public attachment.
    plain_preview="".join(c if ord(c)>=32 and ord(c)!=127 or c in "\n\t" else " " for c in plain_body)
    if plain_preview!=message.get("body") or len(plain_body)>MAX_BODY:raise PublicMailPDFError("Open a complete plain-text message first")
    fields={};removed=0
    for output,source in (("sender","from"),("recipient","to"),("subject","subject")):
        value=message.get(source)
        # The existing header projection is bounded at 500 chars; its exact
        # limit cannot distinguish a complete header from a truncation.
        if type(value) is not str or len(value)>=500:raise PublicMailPDFError("Mail header missing or potentially truncated")
        value,n=_remove_links(_text(value,500));removed+=n;fields[output]=value or "-"
    received=message.get("date")
    try:
        if type(received) is not str or len(received)>64 or datetime.fromisoformat(received).tzinfo is None:raise ValueError
    except (ValueError,TypeError):raise PublicMailPDFError("Invalid mailbox timestamp") from None
    body,n=_remove_links(_text(plain_body,MAX_BODY,multiline=True));removed+=n
    if not body.strip() or body.count("\n")>=MAX_LINES:raise PublicMailPDFError("No complete printable mail body")
    return validate_snapshot({**fields,"received_at":received,"body":body,"removed_links":removed,"omitted_attachments":omitted_attachments})


def validate_snapshot(snapshot):
    if type(snapshot) is not dict or set(snapshot)!=FIELDS:raise PublicMailPDFError("Invalid PDF mail snapshot")
    for key in ("sender","recipient","subject"):
        if not snapshot[key] or _text(snapshot[key],600)!=snapshot[key] or _URI.search(snapshot[key]):raise PublicMailPDFError("Invalid projected mail header")
    body=snapshot["body"]
    if _text(body,MAX_BODY,multiline=True)!=body or not body.strip() or body.count("\n")>=MAX_LINES or _URI.search(body):raise PublicMailPDFError("Invalid projected mail text")
    try:
        date=snapshot["received_at"]
        if type(date) is not str or len(date)>64 or datetime.fromisoformat(date).tzinfo is None:raise ValueError
    except (ValueError,TypeError):raise PublicMailPDFError("Invalid mailbox timestamp") from None
    if type(snapshot["removed_links"]) is not int or not 0<=snapshot["removed_links"]<=MAX_BODY or type(snapshot["omitted_attachments"]) is not int or not 0<=snapshot["omitted_attachments"]<=100:raise PublicMailPDFError("Invalid projection summary")
    return dict(snapshot)


def snapshot_sha256(snapshot):
    value=validate_snapshot(snapshot)
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()


def pdf_bytes(snapshot):
    value=validate_snapshot(snapshot)
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    import reportlab
    # Bundled, fixed fonts only; never dereference a font path from mail text.
    fonts=Path(reportlab.__file__).parent/"fonts"
    names=("PublicMailPDFSans","PublicMailPDFBold")
    with _FONT_LOCK:
        for name,file in zip(names,("Vera.ttf","VeraBd.ttf")):
            if name not in pdfmetrics.getRegisteredFontNames():pdfmetrics.registerFont(TTFont(name,str(fonts/file)))
    normal,bold=names
    text_lines=[("Von: "+value["sender"],9),("An: "+value["recipient"],9),("Datum (Posteingang): "+value["received_at"],9),("Betreff: "+value["subject"],10),("Nachricht (bereinigter Klartext)",11)]
    text_lines.extend((line,10) for line in value["body"].split("\n"))
    text_lines.append(("Externe Links entfernt: "+str(value["removed_links"])+"; MIME-Anhänge nicht enthalten: "+str(value["omitted_attachments"]),9))
    # Do not silently substitute missing font glyphs, which could alter the
    # visible meaning of a public document without the owner's confirmation.
    for font in names:
        glyphs=pdfmetrics.getFont(font).face.charToGlyph
        if any(ord(c) not in glyphs for text,_ in text_lines for c in text):raise PublicMailPDFError("Mail contains characters unsupported by the PDF font")
    width,height=A4;left=42;right=width-42;bottom=45;top=height-45
    buf=BytesIO();doc=canvas.Canvas(buf,pagesize=A4,pageCompression=1,invariant=1)
    doc.setTitle("E-Mail-Anlage");doc.setAuthor("Sortware");doc.setSubject("Bereinigte E-Mail-Darstellung")
    page=0;y=0
    def start_page():
        nonlocal page,y
        if page:doc.showPage()
        page+=1
        if page>MAX_PAGES:raise PublicMailPDFError("Mail exceeds the PDF page limit")
        doc.setFillColorRGB(.08,.27,.20);doc.setFont(bold,15);doc.drawString(left,top,"E-Mail-Anlage")
        doc.setFillColorRGB(.2,.2,.2);doc.setFont(normal,8);doc.drawRightString(right,top,"Seite "+str(page))
        doc.line(left,top-6,right,top-6);y=top-29
    def wrapped(text,font,size):
        # Linear bounded glyph widths. Preserve all text; the PDF merely
        # wraps it, and drawString escapes PDF metacharacters internally.
        if not text:return [""]
        max_width=right-left;lines=[];current=[];current_width=0
        for c in text:
            w=pdfmetrics.stringWidth(c,font,size)
            if current and current_width+w>max_width:
                lines.append("".join(current));current=[];current_width=0
            current.append(c);current_width+=w
        if current:lines.append("".join(current))
        return lines
    start_page()
    for i,(text,size) in enumerate(text_lines):
        font=bold if i in (3,4) else normal
        for line in wrapped(text,font,size):
            leading=size+5
            if y-leading<bottom:start_page()
            doc.setFillColorRGB(.12,.12,.12);doc.setFont(font,size);doc.drawString(left,y,line);y-=leading
        if i in (3,4):y-=5
    doc.save();data=buf.getvalue()
    if not data.startswith(b"%PDF-") or not 1<=len(data)<=MAX_BYTES:raise PublicMailPDFError("Invalid or oversized mail PDF")
    return data
