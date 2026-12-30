"""Eindeutig nicht zahlbare PDF-Sammelübersicht aus eingefrorenen Original-Steuergruppen."""
from decimal import Decimal
from xml.sax.saxutils import escape
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle


def render(record,path):
    if not record.get("sammelrechnung_zahlungsuebersicht") or not record.get("sammelrechnung_quellen"):
        raise ValueError("Historischer Sammelbeleg benötigt eine manuelle Prüfung; keine automatische Neuerstellung.")
    style=ParagraphStyle("normal",fontName="Helvetica",fontSize=9.8,leading=13)
    bold=ParagraphStyle("bold",parent=style,fontName="Helvetica-Bold")
    title=ParagraphStyle("title",parent=bold,fontSize=17,leading=22)
    def p(value,st=style):return Paragraph(escape(str(value or "")).replace("\n","<br/>"),st)
    def euro(wert):return f"{Decimal(str(wert)):.2f}".replace(".",",")+" EUR"
    firma=record.get("firma_snapshot") or {};emp=record.get("empfaenger") or {}
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    story=[p("Sammelübersicht",title),p("Keine zusätzliche Rechnung · keine zusätzliche Zahlungsforderung",bold),Spacer(1,10),
           p(f"Übersicht {record.get('rechnungsnummer','')} · Stand {record.get('datum','')}"),
           p(f"Aussteller: {firma.get('name') or record.get('unternehmen_profil') or ''}"),
           p("Issuer: " + dokument_issuer(record)),
           p(f"Empfänger: {emp.get('name','')}")]
    for zeile in emp.get("adresse_zeilen") or []:story.append(p(zeile))
    story.extend([Spacer(1,12),p("Nur die unten genannten Originalbelege bleiben einzeln zahlbar. Die Übersicht gibt deren Beträge und Steueraufteilung zum Erstellungszeitpunkt wieder.",bold),Spacer(1,8)])
    rows=[[p(x,bold) for x in ("Originalbeleg","Satz","Netto","MwSt","Brutto")]]
    netto=steuer=brutto=Decimal(0)
    for q in record["sammelrechnung_quellen"]:
        for g in q["steuergruppen"]:
            vals=[Decimal(str(g[k])) for k in ("netto","mwst","brutto")]
            netto+=vals[0];steuer+=vals[1];brutto+=vals[2]
            rows.append([p(f"{q['nummer']} · {q.get('datum','')}"),p(f"{g['rate']:g} %"),*(p(euro(v)) for v in vals)])
    rows.append([p("Summe Originalbelege",bold),p(""),p(euro(netto),bold),p(euro(steuer),bold),p(euro(brutto),bold)])
    if brutto != Decimal(str(record["gesamtbetrag"])):
        raise ValueError("Summen der Originalbelege stimmen nicht überein.")
    table=Table(rows,colWidths=[172,49,92,92,92],repeatRows=1,hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("BACKGROUND",(0,0),(-1,0),colors.HexColor("#e9ecef")),("LINEABOVE",(0,-1),(-1,-1),.7,colors.HexColor("#666666")),("BOTTOMPADDING",(0,0),(-1,-1),6)]))
    story.extend([table,Spacer(1,10),p("Keine neue Rechnung. Keine Zahlung auf diese Übersichtsnummer leisten.",bold)])
    SimpleDocTemplate(str(path),pagesize=A4,leftMargin=48,rightMargin=48,topMargin=46,bottomMargin=46,title="Sammelübersicht – keine zusätzliche Rechnung").build(story)
    return str(path)
