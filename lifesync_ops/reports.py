"""Internal audit records for the synthetic test store, not food-safety certificates."""
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,KeepTogether


def make_incident_pdf(snapshot):
    buffer=BytesIO();styles=getSampleStyleSheet()
    styles.add(ParagraphStyle(name='ReportTitle',parent=styles['Title'],fontSize=16,leading=20,textColor=colors.HexColor('#143b48')))
    styles.add(ParagraphStyle(name='ReportBody',parent=styles['BodyText'],fontSize=9,leading=13,spaceAfter=4))
    doc=SimpleDocTemplate(buffer,pagesize=A4,leftMargin=18*mm,rightMargin=18*mm,topMargin=20*mm,bottomMargin=18*mm)
    el=[Paragraph('LifeSync Ops | Incident Evidence Record',styles['ReportTitle']),Spacer(1,7*mm),
        Paragraph('<b>SYNTHETIC TEST DATA - NOT A FOOD SAFETY CERTIFICATION OR REGULATORY REPORT.</b>',styles['ReportBody']),
        Paragraph('Site: '+escape(snapshot['store']['store']),styles['ReportBody']),
        Paragraph('Incident plan revision: '+str(snapshot['version']),styles['ReportBody']),
        Spacer(1,4*mm),Paragraph('Operational summary',styles['Heading2']),
        Paragraph(escape(snapshot['risk_summary']),styles['ReportBody'])]
    ops=snapshot['operations'];metrics=ops['metrics']
    data=[['Metric','Synthetic ledger value'],['Held units',str(metrics['held_units'])],
        ['Orders needing review',str(metrics['orders_need_review'])],
        ['Open tasks',str(metrics['open_tasks'])],
        ['Open work orders',str(metrics['open_work_orders'])]]
    t=Table(data,colWidths=[75*mm,83*mm],hAlign='LEFT');t.setStyle(TableStyle([
        ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e9f3f4')),('LINEBELOW',(0,0),(-1,-1),.25,colors.grey),
        ('VALIGN',(0,0),(-1,-1),'TOP'),('BOTTOMPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),6)]))
    el.extend([t,Spacer(1,5*mm),Paragraph('Reported observations (unverified)',styles['Heading2'])])
    for ev in snapshot['active_events']:
        desc=escape(ev['kind']+' | '+ev['id']+' | '+ev['recorded_at'])
        el.append(Paragraph(desc,styles['ReportBody']))
        for key,val in ev['details'].items():
            if val is not None and key!='note':el.append(Paragraph(escape(f'{key}: {val}'),styles['ReportBody']))
    el.extend([Spacer(1,4*mm),Paragraph('Decision and action history',styles['Heading2'])])
    for a in snapshot['history'][-35:]:
        txt=f"{a['created_at']} | {a['title']} | status={a['status']} | actor={a['approved_by'] or 'not approved'}"
        el.append(Paragraph(escape(txt),styles['ReportBody']))
    el.extend([Spacer(1,4*mm),Paragraph('Internal effects (synthetic)',styles['Heading2'])])
    for ef in ops['recent_effects']:
        el.append(Paragraph(escape(ef['at']+' | '+ef['kind']+' | '+'; '.join(ef['changes'])),styles['ReportBody']))
    el.append(Spacer(1,7*mm))
    el.append(Paragraph('WARNING: Product release, discard, and food safety decisions are never delegated to this demo. Physical checks and authorized records are required.',styles['ReportBody']))
    doc.build(el)
    buffer.seek(0);return buffer.getvalue()
