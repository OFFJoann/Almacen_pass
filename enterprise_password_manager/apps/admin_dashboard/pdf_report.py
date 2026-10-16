"""Generación del 'Informe Detallado de Estado de Usuarios' en PDF.

Usa ReportLab (Platypus) para construir un documento con encabezado, tarjetas
de resumen, hallazgos destacados y tablas de detalle con el estilo visual de la
plataforma (paleta base-nova).
"""
import io
import os

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    BaseDocTemplate, Frame, Image, KeepTogether, PageTemplate, Paragraph,
    Spacer, Table, TableStyle,
)
from xml.sax.saxutils import escape

# --- Paleta base-nova -------------------------------------------------------
NAVY = colors.HexColor('#0f1926')
PRIMARY = colors.HexColor('#0065cd')
BORDER = colors.HexColor('#dbdee1')
MUTED = colors.HexColor('#6a727d')
CARD = colors.HexColor('#f6f8fa')
HEAD = colors.HexColor('#eef2f7')
DANGER = colors.HexColor('#cc272e')
WARNING = colors.HexColor('#b76a00')
SUCCESS = colors.HexColor('#1a7f37')
INFO = colors.HexColor('#0969da')
WHITE = colors.white

RISK_COLORS = {
    'danger': DANGER,
    'warning': WARNING,
    'success': SUCCESS,
    'info': INFO,
}

MAX_ROWS = 50

PAGE_MARGIN = 15 * mm
PAGE_W, PAGE_H = A4
CONTENT_W = PAGE_W - (2 * PAGE_MARGIN)


def _esc(value):
    return escape(str(value if value is not None else ''))


def _fmt_dt(value):
    if not value:
        return '—'
    try:
        from django.utils import timezone
        value = timezone.localtime(value)
    except Exception:  # noqa: BLE001
        pass
    return value.strftime('%d/%m/%Y %H:%M')


def _user_name(row):
    user = row['user']
    return _esc(user.full_name or user.email)


def _user_email(row):
    return _esc(row['user'].email)


def _styles():
    return {
        'title': ParagraphStyle('title', fontName='Helvetica-Bold', fontSize=19,
                                leading=23, textColor=NAVY),
        'subtitle': ParagraphStyle('subtitle', fontName='Helvetica', fontSize=9.5,
                                   leading=13, textColor=MUTED),
        'section': ParagraphStyle('section', fontName='Helvetica-Bold', fontSize=12.5,
                                  leading=16, textColor=NAVY),
        'kpi_value': ParagraphStyle('kpi_value', fontName='Helvetica-Bold', fontSize=18,
                                    leading=21, alignment=TA_CENTER, textColor=NAVY),
        'kpi_label': ParagraphStyle('kpi_label', fontName='Helvetica', fontSize=8,
                                    leading=10, alignment=TA_CENTER, textColor=MUTED),
        'alert_title': ParagraphStyle('alert_title', fontName='Helvetica-Bold', fontSize=11,
                                      leading=14, textColor=NAVY),
        'alert_body': ParagraphStyle('alert_body', fontName='Helvetica', fontSize=9.5,
                                     leading=13, textColor=NAVY),
        'th': ParagraphStyle('th', fontName='Helvetica-Bold', fontSize=8.5,
                             leading=11, textColor=WHITE),
        'td': ParagraphStyle('td', fontName='Helvetica', fontSize=8.5,
                             leading=11, textColor=NAVY),
        'td_small': ParagraphStyle('td_small', fontName='Helvetica', fontSize=7.6,
                                   leading=10, textColor=MUTED),
        'pill': ParagraphStyle('pill', fontName='Helvetica-Bold', fontSize=8.5,
                               leading=11, alignment=TA_CENTER, textColor=WHITE),
        'note': ParagraphStyle('note', fontName='Helvetica-Oblique', fontSize=8,
                               leading=11, textColor=MUTED),
    }


def _section(title, S, color=PRIMARY):
    table = Table([[Paragraph(_esc(title), S['section'])]], colWidths=[CONTENT_W])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), HEAD),
        ('LINEBEFORE', (0, 0), (0, -1), 3, color),
        ('LEFTPADDING', (0, 0), (-1, -1), 9),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    return table


def _kpi_box(value, label, color, S):
    inner = Table(
        [[Paragraph(_esc(value), S['kpi_value'])],
         [Paragraph(_esc(label), S['kpi_label'])]],
        colWidths=[CONTENT_W / 4 - 8],
    )
    inner.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), CARD),
        ('LINEABOVE', (0, 0), (-1, 0), 3, color),
        ('BOX', (0, 0), (-1, -1), 0.5, BORDER),
        ('TOPPADDING', (0, 0), (0, 0), 8),
        ('BOTTOMPADDING', (0, 1), (0, 1), 8),
        ('TOPPADDING', (0, 1), (0, 1), 0),
    ]))
    return inner


def _kpi_grid(items, S):
    boxes = [_kpi_box(v, l, c, S) for v, l, c in items]
    rows = [boxes[i:i + 4] for i in range(0, len(boxes), 4)]
    while rows and len(rows[-1]) < 4:
        rows[-1].append('')
    table = Table(rows, colWidths=[CONTENT_W / 4] * 4)
    table.setStyle(TableStyle([
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    return table


def _alert(title, lines, S, color=DANGER):
    content = [Paragraph(_esc(title), S['alert_title'])]
    for line in lines:
        content.append(Paragraph(line, S['alert_body']))
    table = Table([[content]], colWidths=[CONTENT_W])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#fdf3f3')),
        ('LINEBEFORE', (0, 0), (0, -1), 4, color),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#f2d6d6')),
        ('LEFTPADDING', (0, 0), (-1, -1), 10),
        ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    ]))
    return table


def _table(header, rows, widths, S):
    data = [[Paragraph(_esc(h), S['th']) for h in header]]
    data.extend(rows)
    table = Table(data, colWidths=widths, repeatRows=1)

    style = [
        ('BACKGROUND', (0, 0), (-1, 0), PRIMARY),
        ('TEXTCOLOR', (0, 0), (-1, 0), WHITE),
        ('GRID', (0, 0), (-1, -1), 0.4, BORDER),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(('BACKGROUND', (0, i), (-1, i), CARD))
    table.setStyle(TableStyle(style))
    return table


def _pill(text, color, S):
    p = Paragraph(_esc(text), S['pill'])
    wrap = Table([[p]], colWidths=[34])
    wrap.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), color),
        ('LEFTPADDING', (0, 0), (-1, -1), 2),
        ('RIGHTPADDING', (0, 0), (-1, -1), 2),
        ('TOPPADDING', (0, 0), (-1, -1), 1),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
    ]))
    return wrap


def _ranking_rows(rows, S):
    out = []
    for r in rows:
        out.append([
            Paragraph(f"<b>{_user_email(r)}</b><br/><font size=7 color='#6a727d'>{_user_name(r)}</font>", S['td']),
            Paragraph(_esc(r['user'].get_role_display()), S['td']),
            _pill(f"{r['total_risk_score']}%", RISK_COLORS.get(r['risk_color'], MUTED), S),
            Paragraph(f"{r['robustness_pct']}%", S['td']),
            Paragraph(str(r['weak_passwords_count']), S['td']),
            Paragraph(str(r['compromised_count']), S['td']),
            Paragraph('Sí' if r['has_duplicates'] else 'No', S['td']),
            Paragraph('Sí' if r['user'].mfa_enabled else 'No', S['td']),
        ])
    return out


def _ranking_table(rows, S):
    header = ['Usuario', 'Rol', 'Riesgo', 'Robustez', 'Débiles', 'DarkWeb', 'Duplic.', 'MFA']
    widths = [150, 62, 48, 55, 46, 50, 46, 53]
    return _table(header, _ranking_rows(rows, S), widths, S)


def _darkweb_users_table(rows, S):
    header = ['Usuario', 'Rol', 'Riesgo', 'Expuestas', 'Débiles']
    data = []
    for r in rows:
        data.append([
            Paragraph(f"<b>{_user_email(r)}</b><br/><font size=7 color='#6a727d'>{_user_name(r)}</font>", S['td']),
            Paragraph(_esc(r['user'].get_role_display()), S['td']),
            _pill(f"{r['total_risk_score']}%", RISK_COLORS.get(r['risk_color'], MUTED), S),
            _pill(str(r['compromised_count']), DANGER, S),
            Paragraph(str(r['weak_passwords_count']), S['td']),
        ])
    widths = [190, 80, 60, 80, 100]
    return _table(header, data, widths, S)


def _darkweb_entries_table(entries, S):
    header = ['Registro', 'Propietario', 'Veces expuesta', 'Última verificación']
    data = []
    for e in entries:
        owner = ''
        if e.vault and e.vault.user:
            owner = f"<b>{_esc(e.vault.user.email)}</b><br/><font size=7 color='#6a727d'>{_esc(e.vault.user.full_name)}</font>"
        data.append([
            Paragraph(_esc(e.name), S['td']),
            Paragraph(owner, S['td']),
            Paragraph(str(e.compromised_count), S['td']),
            Paragraph(_fmt_dt(e.compromised_checked_at), S['td']),
        ])
    widths = [170, 160, 85, 95]
    return _table(header, data, widths, S)


def _no_mfa_table(rows, S):
    header = ['Usuario', 'Rol', 'Riesgo', 'Contraseñas']
    data = []
    for r in rows:
        data.append([
            Paragraph(f"<b>{_user_email(r)}</b><br/><font size=7 color='#6a727d'>{_user_name(r)}</font>", S['td']),
            Paragraph(_esc(r['user'].get_role_display()), S['td']),
            _pill(f"{r['total_risk_score']}%", RISK_COLORS.get(r['risk_color'], MUTED), S),
            Paragraph(str(r['total_entries']), S['td']),
        ])
    widths = [220, 100, 90, 100]
    return _table(header, data, widths, S)


def _duplicate_table(rows, S):
    header = ['Usuario', 'Rol', 'Riesgo', 'Contraseñas', 'Contraseñas repetidas']
    data = []
    for r in rows:
        data.append([
            Paragraph(f"<b>{_user_email(r)}</b><br/><font size=7 color='#6a727d'>{_user_name(r)}</font>", S['td']),
            Paragraph(_esc(r['user'].get_role_display()), S['td']),
            _pill(f"{r['total_risk_score']}%", RISK_COLORS.get(r['risk_color'], MUTED), S),
            Paragraph(str(r['total_entries']), S['td']),
            Paragraph('Sí', S['td']),
        ])
    widths = [180, 90, 70, 80, 90]
    return _table(header, data, widths, S)


def _failed_by_user_table(rows, S):
    header = ['Usuario', 'Intentos fallidos']
    data = [[
        Paragraph(f"<b>{_esc(row['user__email'])}</b><br/><font size=7 color='#6a727d'>{_esc(row['user__full_name'])}</font>", S['td']),
        _pill(str(row['count']), DANGER, S),
    ] for row in rows]
    widths = [360, 150]
    return _table(header, data, widths, S)


def _recent_failed_table(rows, S):
    header = ['Usuario', 'IP', 'País', 'Fecha']
    data = []
    for a in rows:
        country = ''
        if getattr(a, 'country', None):
            country = a.country.get('country_name') or a.country.get('country_code') or ''
        data.append([
            Paragraph(_user_email_simple(a), S['td']),
            Paragraph(_esc(a.ip_address or '—'), S['td']),
            Paragraph(_esc(country or 'Desconocido'), S['td']),
            Paragraph(_fmt_dt(a.login_at), S['td']),
        ])
    widths = [190, 120, 100, 100]
    return _table(header, data, widths, S)


def _user_email_simple(attempt):
    return _esc(attempt.user.email) if attempt.user else '—'


def _find_logo():
    try:
        from django.contrib.staticfiles import finders
        return finders.find('img/logo.png')
    except Exception:  # noqa: BLE001
        return None


def _logo_image(display_height=40):
    """Devuelve (flowable, ancho) del logo, reducido para no engordar el PDF."""
    path = _find_logo()
    if not path or not os.path.exists(path):
        return None, 0
    try:
        from PIL import Image as PILImage
        img = PILImage.open(path).convert('RGBA')
        width_px, height_px = img.size
        target = 320
        if height_px > target:
            scale = target / height_px
            img = img.resize((max(1, int(width_px * scale)), target), PILImage.LANCZOS)
        buffer = io.BytesIO()
        img.save(buffer, format='PNG', optimize=True)
        buffer.seek(0)
        width_px, height_px = img.size
        width = min(width_px * display_height / height_px, 44 * mm)
        return Image(buffer, width=width, height=display_height), width
    except Exception:  # noqa: BLE001
        try:
            reader = ImageReader(path)
            width_px, height_px = reader.getSize()
            width = min(width_px * display_height / height_px, 44 * mm)
            return Image(path, width=width, height=display_height), width
        except Exception:  # noqa: BLE001
            return None, 0


def _header(data, S):
    title_cells = [
        [Paragraph('Informe Detallado de Estado de Usuarios', S['title'])],
        [Paragraph(f"Alcance: <b>{_esc(data['scope_label'])}</b>", S['subtitle'])],
        [Paragraph(
            f"Generado: {_fmt_dt(data['generated_at'])}"
            + (f" · Por: {_esc(data['generated_by'].email)}" if data.get('generated_by') else ''),
            S['subtitle'],
        )],
    ]
    title_table = Table(title_cells, colWidths=[CONTENT_W - (46 * mm)])
    title_table.setStyle(TableStyle([
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
    ]))

    logo_img, logo_w = _logo_image()
    if logo_img is not None:
        head = Table([[logo_img, '', title_table]],
                     colWidths=[logo_w, 6 * mm, CONTENT_W - logo_w - 6 * mm])
    else:
        head = Table([[title_table]], colWidths=[CONTENT_W])

    head.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ('LINEBELOW', (0, 0), (-1, -1), 1.2, PRIMARY),
    ]))
    return head


def _footer(canvas, doc, data):
    canvas.saveState()
    canvas.setStrokeColor(BORDER)
    canvas.setLineWidth(0.5)
    canvas.line(PAGE_MARGIN, PAGE_MARGIN - 6, PAGE_W - PAGE_MARGIN, PAGE_MARGIN - 6)
    canvas.setFont('Helvetica', 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(PAGE_MARGIN, PAGE_MARGIN - 16,
                      f"TICO BOX · Informe de Seguridad Empresarial · {_fmt_dt(data['generated_at'])}")
    canvas.drawRightString(PAGE_W - PAGE_MARGIN, PAGE_MARGIN - 16, f"Página {doc.page}")
    canvas.restoreState()


def build_pdf(data):
    """Construye el PDF y devuelve los bytes."""
    S = _styles()
    buffer = io.BytesIO()

    doc = BaseDocTemplate(
        buffer, pagesize=A4,
        leftMargin=PAGE_MARGIN, rightMargin=PAGE_MARGIN,
        topMargin=PAGE_MARGIN, bottomMargin=PAGE_MARGIN + 8,
        title='Informe Detallado de Estado de Usuarios',
        author='TICO BOX',
    )
    frame = Frame(PAGE_MARGIN, PAGE_MARGIN + 8, CONTENT_W,
                  PAGE_H - (2 * PAGE_MARGIN) - 8, id='main')
    doc.addPageTemplates([PageTemplate(id='main', frames=[frame],
                                       onPage=lambda c, d: _footer(c, d, data))])

    story = []
    story.append(_header(data, S))
    story.append(Spacer(1, 8))
    story.append(_section('Resumen ejecutivo', S))
    story.append(Spacer(1, 8))

    story.append(_kpi_grid([
        (data['total_users'], 'Usuarios', PRIMARY),
        (data['active_users'], 'Activos', SUCCESS),
        (data['users_with_mfa'], 'Con MFA', INFO),
        (f"{data['general_risk']}%", f"Riesgo general ({data['general_risk_label']})",
         RISK_COLORS.get(data['general_risk_color'], MUTED)),
    ], S))
    story.append(Spacer(1, 6))
    story.append(_kpi_grid([
        (data['total_passwords'], 'Contraseñas', PRIMARY),
        (data['weak_total'], 'Débiles', WARNING),
        (data['compromised_total'], 'En Dark Web', DANGER),
        (f"{data['avg_robustness']}%", f"Robustez ({data['avg_robustness_label']})",
         RISK_COLORS.get(data['avg_robustness_color'], MUTED)),
    ], S))

    story.append(Spacer(1, 12))

    highlights = []
    if data['most_insecure']:
        r = data['most_insecure']
        highlights.append(
            f"<b>Usuario más inseguro:</b> {_user_email(r)} ({_user_name(r)}) — "
            f"riesgo <b>{r['total_risk_score']}%</b> ({_esc(r['risk_label'])}), "
            f"{r['weak_passwords_count']} contraseñas débiles, "
            f"{r['compromised_count']} comprometidas, "
            f"{'con' if r['has_duplicates'] else 'sin'} duplicadas y "
            f"{'con' if r['user'].mfa_enabled else 'SIN'} MFA."
        )
    if data['most_darkweb']:
        r = data['most_darkweb']
        highlights.append(
            f"<b>Más contraseñas en Dark Web:</b> {_user_email(r)} ({_user_name(r)}) — "
            f"<b>{r['compromised_count']}</b> contraseñas expuestas en filtraciones."
        )
    if data['mfa_missing_count']:
        highlights.append(
            f"<b>Cobertura de MFA:</b> {data['mfa_missing_count']} de {data['total_users']} "
            f"usuarios no tienen doble factor activado."
        )
    if data['duplicate_users_count']:
        highlights.append(
            f"<b>Contraseñas duplicadas:</b> {data['duplicate_users_count']} usuarios "
            f"reutilizan la misma contraseña en varios registros."
        )
    if highlights:
        story.append(_alert('Hallazgos principales', highlights, S))
        story.append(Spacer(1, 12))

    story.append(_section('Usuarios con mayor riesgo', S, color=DANGER))
    story.append(Spacer(1, 6))
    top = data['least_secure_users']
    story.append(_ranking_table(top, S))
    if len(data['user_risks']) > len(top):
        story.append(Spacer(1, 4))
        story.append(Paragraph(
            f"Se muestran los {len(top)} usuarios con mayor riesgo de un total de "
            f"{len(data['user_risks'])}. Consulta el informe en pantalla para el detalle completo.",
            S['note'],
        ))
    story.append(Spacer(1, 12))

    if data['darkweb_users']:
        story.append(_section('Usuarios con más contraseñas en Dark Web', S, color=DANGER))
        story.append(Spacer(1, 6))
        story.append(_darkweb_users_table(data['darkweb_users'][:MAX_ROWS], S))
        story.append(Spacer(1, 12))

    if data['darkweb_entries']:
        story.append(_section('Contraseñas detectadas en filtraciones (Dark Web)', S, color=DANGER))
        story.append(Spacer(1, 6))
        story.append(_darkweb_entries_table(data['darkweb_entries'][:MAX_ROWS], S))
        story.append(Spacer(1, 12))

    if data['users_without_mfa']:
        story.append(_section('Usuarios sin doble factor (MFA)', S, color=WARNING))
        story.append(Spacer(1, 6))
        story.append(_no_mfa_table(data['users_without_mfa'][:MAX_ROWS], S))
        if len(data['users_without_mfa']) > MAX_ROWS:
            story.append(Spacer(1, 4))
            story.append(Paragraph(
                f"Se muestran {MAX_ROWS} de {len(data['users_without_mfa'])} usuarios sin MFA.",
                S['note'],
            ))
        story.append(Spacer(1, 12))

    if data['duplicate_users']:
        story.append(_section('Usuarios con contraseñas duplicadas', S, color=WARNING))
        story.append(Spacer(1, 6))
        story.append(_duplicate_table(data['duplicate_users'][:MAX_ROWS], S))
        story.append(Spacer(1, 12))

    if data['failed_by_user']:
        story.append(_section(
            f"Intentos de inicio de sesión fallidos (últimos {data['days']} días)",
            S, color=INFO,
        ))
        story.append(Spacer(1, 6))
        if data['recent_failed']:
            story.append(KeepTogether([_failed_by_user_table(data['failed_by_user'], S)]))
            story.append(Spacer(1, 8))
            story.append(Paragraph('Últimos intentos fallidos', S['td_small']))
            story.append(Spacer(1, 4))
            story.append(_recent_failed_table(data['recent_failed'], S))
        else:
            story.append(Paragraph('Sin intentos fallidos en el periodo.', S['td']))
        story.append(Spacer(1, 12))

    story.append(Paragraph(
        'Documento generado automáticamente por TICO BOX. La información es confidencial '
        'y está destinada exclusivamente al personal autorizado.',
        S['note'],
    ))

    doc.build(story)
    pdf = buffer.getvalue()
    buffer.close()
    return pdf
