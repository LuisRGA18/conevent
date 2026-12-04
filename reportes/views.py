import io
from django.http import HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from reportlab.lib.pagesizes import letter, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from usuarios.models import Proyecto

@login_required(login_url='/auth/login/')
def dashboard_view(request):
    """
    Renderiza la página del dashboard visual con gráficos y KPIs.
    Solo accesible para docentes (EVALUADOR) y coordinadores (ADMIN).
    """
    if request.user.rol not in ['ADMIN', 'EVALUADOR']:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('index')
    return render(request, 'reportes/dashboard.html')

@login_required(login_url='/auth/login/')
def exportar_calificaciones_pdf_view(request):
    """
    Genera un archivo PDF con la tabla consolidada de calificaciones de proyectos.
    Solo accesible para administradores (ADMIN).
    """
    if request.user.rol != 'ADMIN':
        messages.error(request, "Acceso denegado. Solo administradores pueden exportar calificaciones en PDF.")
        return redirect('index')
        
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="calificaciones_conevent.pdf"'
    
    # Usar hoja horizontal (landscape) para acomodar todas las columnas
    doc = SimpleDocTemplate(
        response, pagesize=landscape(letter),
        rightMargin=36, leftMargin=36,
        topMargin=36, bottomMargin=36
    )
    story = []
    
    styles = getSampleStyleSheet()
    
    title_style = ParagraphStyle(
        'PDFTitle',
        parent=styles['Heading1'],
        fontSize=20,
        leading=24,
        alignment=1,
        textColor=colors.HexColor('#0f172a'),
        spaceAfter=4
    )
    
    subtitle_style = ParagraphStyle(
        'PDFSubTitle',
        parent=styles['Normal'],
        fontSize=10,
        leading=12,
        alignment=1,
        textColor=colors.HexColor('#475569'),
        spaceAfter=15
    )
    
    cell_style = ParagraphStyle(
        'PDFCell',
        parent=styles['Normal'],
        fontSize=7,
        leading=9,
    )
    
    cell_header_style = ParagraphStyle(
        'PDFCellHeader',
        parent=styles['Normal'],
        fontSize=8,
        leading=10,
        fontName='Helvetica-Bold',
        textColor=colors.white
    )
    
    from usuarios.views import get_evento_activo
    evento_activo = get_evento_activo(request)

    # Título del Evento
    titulo_evento = f"CONEVENT — {evento_activo.nombre}" if evento_activo else "CONEVENT — UTEQ"
    story.append(Paragraph(titulo_evento, title_style))
    fecha_str = timezone.now().strftime("%d/%m/%Y %H:%M")
    story.append(Paragraph(f"Reporte Oficial de Calificaciones Finales · Generado el: {fecha_str}", subtitle_style))
    story.append(Spacer(1, 10))
    
    # Definición de anchos de columnas (Usable horizontal = 720)
    col_widths = [45, 130, 55, 65, 110, 85, 45, 45, 50, 90]
    
    table_data = []
    # Fila de cabecera
    table_data.append([
        Paragraph("Código", cell_header_style),
        Paragraph("Título del Proyecto", cell_header_style),
        Paragraph("Carrera / Grupo", cell_header_style),
        Paragraph("Líder / Creador", cell_header_style),
        Paragraph("Integrantes", cell_header_style),
        Paragraph("Evaluador", cell_header_style),
        Paragraph("Nota Doc.", cell_header_style),
        Paragraph("Nota Ext.", cell_header_style),
        Paragraph("Prom. Final", cell_header_style),
        Paragraph("Estatus", cell_header_style),
    ])
    
    proyectos_qs = Proyecto.objects.filter(evento=evento_activo) if evento_activo else Proyecto.objects.all()
    proyectos = proyectos_qs.select_related('carrera', 'creado_por').prefetch_related(
        'miembros', 'evaluadores', 'evaluaciones', 'evaluaciones_externas'
    ).order_by('carrera__clave', 'grupo', 'titulo')
    
    estatus_map = dict(Proyecto.ESTATUS_CHOICES)
    mapa_cualitativo = {'AU': 10.0, 'DE': 9.0, 'SA': 8.0, 'NA': 6.0}
    
    for p in proyectos:
        integrantes_list = [m.nombre_completo for m in p.miembros.all()]
        integrantes_str = ", ".join(integrantes_list)
        
        creador_str = f"{p.creado_por.first_name} {p.creado_por.last_name}" if p.creado_por and p.creado_por.first_name else (p.creado_por.username if p.creado_por else "N/A")
        evaluador_str = ", ".join([f"{ev.first_name} {ev.last_name}" if ev.first_name else ev.username for ev in p.evaluadores.all()]) or "Sin asignar"

        # Promedio Docente
        doc_vals = [float(e.calificacion_final) for e in p.evaluaciones.all() if e.calificacion_final is not None]
        prom_doc = round(sum(doc_vals) / len(doc_vals), 2) if doc_vals else (round(float(p.calificacion_final), 2) if p.calificacion_final is not None else None)

        # Promedio Externo
        ext_vals = []
        for ev in p.evaluaciones_externas.all():
            val = getattr(ev, 'puntaje', None)
            if val is not None:
                try:
                    ext_vals.append(float(val))
                    continue
                except (ValueError, TypeError):
                    pass
            cal = str(getattr(ev, 'calificacion', '') or '').strip().upper()
            if cal in mapa_cualitativo:
                ext_vals.append(mapa_cualitativo[cal])
        prom_ext = round(sum(ext_vals) / len(ext_vals), 2) if ext_vals else None

        # Promedio Final Combinado
        notas_disp = [n for n in (prom_doc, prom_ext) if n is not None]
        prom_final = round(sum(notas_disp) / len(notas_disp), 2) if notas_disp else None

        doc_str = f"{prom_doc:.2f}" if prom_doc is not None else 'Sin eval.'
        ext_str = f"{prom_ext:.2f}" if prom_ext is not None else 'Sin eval.'
        final_str = f"{prom_final:.2f}" if prom_final is not None else 'N/A'
        carrera_grupo = f"{p.carrera.clave if p.carrera else 'S/C'} - {p.grupo or 'S/G'}"
        
        table_data.append([
            Paragraph(p.codigo or f"EQU-{p.id}", cell_style),
            Paragraph(p.titulo, cell_style),
            Paragraph(carrera_grupo, cell_style),
            Paragraph(creador_str, cell_style),
            Paragraph(integrantes_str, cell_style),
            Paragraph(evaluador_str, cell_style),
            Paragraph(doc_str, cell_style),
            Paragraph(ext_str, cell_style),
            Paragraph(final_str, cell_style),
            Paragraph(estatus_map.get(p.estatus, p.estatus), cell_style),
        ])
        
    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#1e293b')),
        ('ALIGN', (0,0), (-1,-1), 'LEFT'),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#cbd5e1')),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#f8fafc')])
    ]))
    
    story.append(t)
    doc.build(story)
    return response
