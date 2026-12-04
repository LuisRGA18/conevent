import csv
from django.http import HttpResponse
from django.db.models import Count, Avg, Q
from rest_framework import status, permissions
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, BasePermission
from usuarios.models import Usuario, Proyecto, Carrera, Evaluacion, EvaluacionExterna
from espacios.models import Stand, AsignacionStand
from inventario.models import Incidencia

class IsAdminOrEvaluador(BasePermission):
    """
    Permiso para asegurar que solo coordinadores/administradores y docentes evaluadores
    puedan acceder a las analíticas e informes consolidados.
    """
    def has_permission(self, request, view):
        return request.user and request.user.is_authenticated and request.user.rol in ['ADMIN', 'EVALUADOR']

class DashboardReportView(APIView):
    permission_classes = [IsAuthenticated, IsAdminOrEvaluador]
    
    def get(self, request):
        from usuarios.views import get_evento_activo
        evento_activo = get_evento_activo(request)
        proyectos_base = Proyecto.objects.filter(evento=evento_activo) if evento_activo else Proyecto.objects.all()

        # 1. Métricas generales
        total_usuarios = Usuario.objects.count()
        total_proyectos = proyectos_base.count()
        proyectos_evaluados = proyectos_base.filter(
            Q(calificacion_final__isnull=False) |
            Q(evaluaciones__isnull=False) |
            Q(evaluaciones_externas__isnull=False)
        ).distinct().count()
        proyectos_sin_evaluar = max(0, total_proyectos - proyectos_evaluados)
        total_stands = Stand.objects.count()
        stands_ocupados = AsignacionStand.objects.filter(proyecto__evento=evento_activo, activa=True).count() if evento_activo else AsignacionStand.objects.filter(activa=True).count()
        stands_libres = max(0, Stand.objects.filter(esta_activo=True).count() - stands_ocupados)
        total_incidencias = Incidencia.objects.count()
        incidencias_resueltas = Incidencia.objects.filter(resuelta=True).count()
        incidencias_activas = Incidencia.objects.filter(resuelta=False).count()
        
        metricas_generales = {
            'total_usuarios': total_usuarios,
            'total_proyectos': total_proyectos,
            'proyectos_evaluados': proyectos_evaluados,
            'proyectos_sin_evaluar': proyectos_sin_evaluar,
            'total_stands': total_stands,
            'stands_ocupados': stands_ocupados,
            'stands_libres': stands_libres,
            'total_incidencias': total_incidencias,
            'incidencias_resueltas': incidencias_resueltas,
            'incidencias_activas': incidencias_activas,
        }
        
        # 2. Proyectos por categoría
        proyectos_cat = proyectos_base.values('categoria').annotate(cantidad=Count('id')).order_by('-cantidad')
        cat_map = dict(Proyecto.CATEGORIA_CHOICES)
        proyectos_por_categoria = [
            {
                'categoria_key': item['categoria'],
                'categoria_nombre': cat_map.get(item['categoria'], item['categoria']),
                'cantidad': item['cantidad']
            }
            for item in proyectos_cat
        ]
        
        # 3. Proyectos por carrera
        proyectos_carr = proyectos_base.values('carrera__nombre', 'carrera__clave').annotate(cantidad=Count('id')).order_by('-cantidad')
        proyectos_por_carrera = [
            {
                'carrera_nombre': item['carrera__nombre'] or 'Sin Carrera',
                'carrera_clave': item['carrera__clave'] or 'S/C',
                'cantidad': item['cantidad']
            }
            for item in proyectos_carr
        ]
        
        # 4. Calificación promedio por carrera (Docentes vs Externos)
        mapa_cualitativo = {'AU': 10.0, 'DE': 9.0, 'SA': 8.0, 'NA': 6.0}
        carreras_qs = Carrera.objects.all().order_by('clave')
        carreras_labels = []
        promedios_docentes = []
        promedios_externos = []
        calif_promedio_por_carrera = []

        for carr in carreras_qs:
            proys_carr = proyectos_base.filter(carrera=carr)
            if not proys_carr.exists():
                continue

            # Promedio docentes (estricto por evento activo)
            evals_doc = Evaluacion.objects.filter(proyecto__carrera=carr, calificacion_final__isnull=False)
            if evento_activo:
                evals_doc = evals_doc.filter(proyecto__evento=evento_activo)
            avg_doc = evals_doc.aggregate(prom=Avg('calificacion_final'))['prom']
            if avg_doc is None:
                avg_doc = proys_carr.filter(calificacion_final__isnull=False).aggregate(prom=Avg('calificacion_final'))['prom']
            prom_doc = round(float(avg_doc), 2) if avg_doc is not None else 0.0

            # Promedio externos (estricto por evento activo)
            evals_ext = EvaluacionExterna.objects.filter(proyecto__carrera=carr)
            if evento_activo:
                evals_ext = evals_ext.filter(proyecto__evento=evento_activo)
            vals_ext = []
            for ev in evals_ext:
                val = getattr(ev, 'puntaje', None)
                if val is not None:
                    try:
                        vals_ext.append(float(val))
                        continue
                    except (ValueError, TypeError):
                        pass
                cal = str(getattr(ev, 'calificacion', '') or '').strip().upper()
                if cal in mapa_cualitativo:
                    vals_ext.append(mapa_cualitativo[cal])
            prom_ext = round(sum(vals_ext) / len(vals_ext), 2) if vals_ext else 0.0

            clave = carr.clave or 'S/C'
            carreras_labels.append(clave)
            promedios_docentes.append(prom_doc)
            promedios_externos.append(prom_ext)
            calif_promedio_por_carrera.append({
                'carrera_nombre': carr.nombre or 'Sin Carrera',
                'carrera_clave': clave,
                'promedio': prom_doc,
                'promedio_docente': prom_doc,
                'promedio_externo': prom_ext,
            })
        
        # 5. Top 5 Proyectos mejor calificados (con desglose Docente, Externo y Grupo)
        top_proy_qs = proyectos_base.select_related('carrera').prefetch_related('evaluaciones', 'evaluaciones_externas')
        candidatos_top = []
        for p in top_proy_qs:
            doc_vals = [float(e.calificacion_final) for e in p.evaluaciones.all() if e.calificacion_final is not None]
            prom_doc_p = round(sum(doc_vals) / len(doc_vals), 2) if doc_vals else (round(float(p.calificacion_final), 2) if p.calificacion_final is not None else None)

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
            prom_ext_p = round(sum(ext_vals) / len(ext_vals), 2) if ext_vals else None

            if prom_doc_p is None and prom_ext_p is None:
                continue

            notas_disp = [n for n in (prom_doc_p, prom_ext_p) if n is not None]
            calificacion_orden = round(sum(notas_disp) / len(notas_disp), 2)

            candidatos_top.append({
                'id': p.id,
                'codigo': p.codigo or f"EQU-{str(p.id).zfill(3)}",
                'titulo': p.titulo,
                'carrera_clave': p.carrera.clave if p.carrera else 'S/C',
                'grupo': p.grupo or 'S/G',
                'promedio_docente': prom_doc_p,
                'promedio_externo': prom_ext_p,
                'calificacion': calificacion_orden,
            })

        candidatos_top.sort(key=lambda x: (-x['calificacion'], x['titulo']))
        top_proyectos = candidatos_top[:5]
        
        # 6. Distribución de stands por zona
        stands_qs = Stand.objects.values('zona').annotate(
            total=Count('id'),
            ocupados=Count('asignacion')
        )
        zona_map = dict(Stand.ZONA_CHOICES)
        stands_por_zona = [
            {
                'zona_key': item['zona'],
                'zona_nombre': zona_map.get(item['zona'], item['zona']),
                'total': item['total'],
                'ocupados': item['ocupados'],
                'libres': item['total'] - item['ocupados']
            }
            for item in stands_qs
        ]
        
        # 7. Incidencias de inventario por prioridad (activas)
        inc_qs = Incidencia.objects.filter(resuelta=False).values('prioridad').annotate(cantidad=Count('id'))
        prio_map = dict(Incidencia.PRIORIDAD_CHOICES)
        incidencias_por_prioridad = [
            {
                'prioridad_key': item['prioridad'],
                'prioridad_nombre': prio_map.get(item['prioridad'], item['prioridad']),
                'cantidad': item['cantidad']
            }
            for item in inc_qs
        ]
        
        data = {
            'metricas_generales': metricas_generales,
            'proyectos_por_categoria': proyectos_por_categoria,
            'proyectos_por_carrera': proyectos_por_carrera,
            'calif_promedio_por_carrera': calif_promedio_por_carrera,
            'carreras_labels': carreras_labels,
            'promedios_docentes': promedios_docentes,
            'promedios_externos': promedios_externos,
            'top_proyectos': top_proyectos,
            'stands_por_zona': stands_por_zona,
            'incidencias_por_prioridad': incidencias_por_prioridad,
        }
        
        return Response(data, status=status.HTTP_200_OK)

class ExportCalificacionesCSVView(APIView):
    permission_classes = [IsAuthenticated, IsAdminOrEvaluador]
    
    def get(self, request):
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="calificaciones_conevent.csv"'
        
        # Escribir el BOM de UTF-8 para compatibilidad nativa con Excel en español
        response.write('\ufeff'.encode('utf-8'))
        
        writer = csv.writer(response)
        writer.writerow([
            'Código', 'Título del Proyecto', 'Categoría', 'Carrera', 
            'Grupo', 'Líder / Creador', 'Integrantes', 
            'Evaluador Asignado', 'Calificación Final', 'Estatus'
        ])
        
        proyectos = Proyecto.objects.all().select_related('carrera', 'creado_por').prefetch_related('miembros', 'evaluadores')
        
        cat_map = dict(Proyecto.CATEGORIA_CHOICES)
        estatus_map = dict(Proyecto.ESTATUS_CHOICES)
        
        for p in proyectos:
            integrantes_list = [m.nombre_completo for m in p.miembros.all()]
            integrantes_str = "; ".join(integrantes_list)
            
            creador_str = f"{p.creado_por.first_name} {p.creado_por.last_name}" if p.creado_por.first_name else p.creado_por.username
            evaluador_str = "; ".join([f"{ev.first_name} {ev.last_name}" if ev.first_name else ev.username for ev in p.evaluadores.all()])
            
            writer.writerow([
                p.codigo,
                p.titulo,
                cat_map.get(p.categoria, p.categoria),
                p.carrera.nombre if p.carrera else 'Sin Carrera',
                p.grupo,
                creador_str,
                integrantes_str,
                evaluador_str,
                float(p.calificacion) if p.calificacion is not None else 'N/A',
                estatus_map.get(p.estatus, p.estatus)
            ])
            
        return response
