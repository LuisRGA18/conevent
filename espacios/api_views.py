from rest_framework import viewsets, permissions
from rest_framework.permissions import BasePermission
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action
from rest_framework.response import Response
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from django.http import JsonResponse
from .models import Stand, AsignacionStand
from .serializers import StandSerializer, AsignacionStandSerializer

class CsrfExemptSessionAuthentication(SessionAuthentication):
    def enforce_csrf(self, request):
        return  # Desactiva validación estricta de CSRF para API con sesión activa

class IsAdminUserRole(BasePermission):
    """
    Permiso personalizado que permite el acceso de escritura solo a administradores.
    """
    def has_permission(self, request, view):
        return request.user and request.user.is_authenticated and request.user.rol == 'ADMIN'

class StandViewSet(viewsets.ModelViewSet):
    serializer_class = StandSerializer
    authentication_classes = (CsrfExemptSessionAuthentication,)
    
    def get_queryset(self):
        return Stand.objects.all().select_related(
            'asignacion__proyecto__carrera',
            'asignacion__proyecto__creado_por'
        ).prefetch_related(
            'asignacion__proyecto__evaluadores'
        )
    
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [permissions.IsAuthenticated()]
        # Permitir bloquear y liberar a usuarios autenticados
        if self.action in ['bloquear', 'liberar']:
            return [permissions.IsAuthenticated()]
        return [permissions.IsAuthenticated(), IsAdminUserRole()]

    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAuthenticated])
    def mapa(self, request):
        from usuarios.models import Evento
        from espacios.models import Recinto, Planta
        from django.shortcuts import get_object_or_404
        import datetime

        evento_id = request.session.get('evento_activo_id') or request.GET.get('evento')
        recinto_id = request.GET.get('recinto')

        recinto = None
        evento = None

        if evento_id:
            try:
                evento = Evento.objects.select_related('recinto').get(pk=evento_id)
                recinto = evento.recinto
            except (Evento.DoesNotExist, ValueError):
                pass

        if not recinto and recinto_id:
            try:
                recinto = Recinto.objects.get(pk=recinto_id)
            except (Recinto.DoesNotExist, ValueError):
                pass

        if not recinto:
            evento = Evento.objects.filter(estatus__in=['PUBLICADO', 'activo']).select_related('recinto').first() or Evento.objects.select_related('recinto').first()
            if evento and evento.recinto:
                recinto = evento.recinto
            else:
                recinto, _ = Recinto.objects.get_or_create(pk=1, defaults={'nombre': 'Auditorio UTEQ'})
                if not recinto.plantas.exists():
                    Planta.objects.create(recinto=recinto, nombre='Planta Única', nivel=0, filas=10, columnas=7)
                evento, _ = Evento.objects.get_or_create(
                    pk=1,
                    defaults={
                        'nombre': 'Evento Auditorio',
                        'estatus': 'activo',
                        'recinto': recinto,
                        'fecha_inicio': datetime.date.today(),
                        'fecha_fin': datetime.date.today()
                    }
                )

        evento_filtro_id = evento.id if evento else (evento_id if evento_id else None)

        plantas = recinto.plantas.prefetch_related(
            'stands__asignacionstand_set__proyecto__carrera',
            'stands__asignacionstand_set__proyecto__creado_por',
            'stands__asignacionstand_set__proyecto__evaluadores'
        ).order_by('nivel', 'id').all()
        
        resultado = []
        for planta in plantas:
            stands_data = []
            for stand in planta.stands.filter(esta_activo=True).order_by('pos_fila', 'pos_col', 'numero'):
                # Aislamiento estricto de asignaciones por evento activo
                if evento_filtro_id:
                    asignacion = stand.asignacionstand_set.filter(
                        activa=True,
                        proyecto__evento_id=evento_filtro_id
                    ).first()
                else:
                    asignacion = stand.asignacionstand_set.filter(activa=True).first()
                proy_data = None
                if asignacion and asignacion.proyecto:
                    proy = asignacion.proyecto
                    evaluadores_list = [ev.get_full_name() or ev.username for ev in proy.evaluadores.all()]
                    eval_str = ", ".join(evaluadores_list) if evaluadores_list else "No asignado aún"
                    creador_nombre = proy.creado_por.get_full_name() or proy.creado_por.username if proy.creado_por else "Desconocido"
                    proy_data = {
                        'id': proy.id,
                        'titulo': proy.titulo,
                        'categoria': proy.categoria,
                        'carrera_clave': proy.carrera.clave if proy.carrera else 'S/C',
                        'carrera_nombre': proy.carrera.nombre if proy.carrera else 'Sin Carrera',
                        'lider_nombre': creador_nombre,
                        'evaluador_nombre': eval_str,
                        'evaluadores': evaluadores_list,
                    }

                # Verificación de bloqueo temporal (90s)
                from espacios.services import get_stand_lock
                lock = get_stand_lock(stand.pk)
                bloqueado = False
                bloqueado_por_mi = False
                segundos_restantes = 0
                if lock:
                    bloqueado = True
                    import time
                    segundos_restantes = max(0, int(lock.get('expira_en', 0) - time.time()))
                    session_key = request.session.session_key or ""
                    user_id = request.user.id if request.user.is_authenticated else None
                    if (session_key and lock.get('session_key') == session_key) or (user_id and lock.get('user_id') == user_id):
                        bloqueado_por_mi = True

                stands_data.append({
                    'id': stand.pk,
                    'numero': stand.numero,
                    'zona': stand.zona,
                    'pos_fila': stand.pos_fila,
                    'pos_col': stand.pos_col,
                    'proyecto': proy_data,
                    'proyecto_asignado': proy_data,
                    'bloqueado': bloqueado,
                    'bloqueado_por_mi': bloqueado_por_mi,
                    'segundos_restantes': segundos_restantes,
                })
            resultado.append({
                'recinto_id': recinto.pk,
                'recinto_nombre': recinto.nombre,
                'planta_id': planta.pk,
                'planta_nombre': planta.nombre,
                'nivel': planta.nivel,
                'filas': planta.filas,
                'columnas': planta.columnas,
                'geometria': planta.descripcion,
                'stands': stands_data
            })
        
        return Response(resultado)

    @action(detail=True, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def bloquear(self, request, pk=None):
        """
        Bloquea temporalmente el stand para la sesión/usuario actual durante 90 segundos.
        Acepta pk como entero o string.
        """
        from espacios.services import bloquear_stand
        if not request.session.session_key:
            request.session.save()
        session_key = request.session.session_key
        user_id = request.user.id if request.user.is_authenticated else None

        ok, resultado = bloquear_stand(pk, session_key=session_key, user_id=user_id)
        if not ok:
            return Response({'status': 'error', 'exito': False, 'mensaje': resultado}, status=400)

        import time
        segundos = max(0, int(resultado.get('expira_en', 0) - time.time()))
        try:
            stand_id_int = int(pk)
        except (ValueError, TypeError):
            stand_id_int = pk

        return Response({
            'status': 'ok',
            'exito': True,
            'mensaje': 'Stand bloqueado temporalmente por 90 segundos.',
            'stand_id': stand_id_int,
            'tiempo_limite': 90,
            'expira_en': resultado.get('expira_en'),
            'segundos_restantes': segundos,
        })

    @action(detail=True, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def liberar(self, request, pk=None):
        """
        Libera el bloqueo temporal de un stand.
        """
        from espacios.services import liberar_stand
        session_key = request.session.session_key
        user_id = request.user.id if request.user.is_authenticated else None
        liberar_stand(pk, session_key=session_key, user_id=user_id, force=(request.user.rol == 'ADMIN'))
        return Response({'status': 'ok', 'exito': True, 'mensaje': 'Stand liberado con éxito.'})


@csrf_exempt
def bloquear_stand_temporal_api(request, stand_id):
    """
    Endpoint funcional directo decorado con @csrf_exempt para reservar temporalmente un stand.
    Maneja stand_id como entero o cadena y valida la sesión activa.
    """
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'mensaje': 'Método no permitido'}, status=405)

    if not request.user.is_authenticated:
        return JsonResponse({'status': 'error', 'mensaje': 'Autenticación requerida'}, status=401)

    from espacios.services import bloquear_stand
    if not request.session.session_key:
        request.session.save()
    session_key = request.session.session_key
    user_id = request.user.id

    ok, resultado = bloquear_stand(stand_id, session_key=session_key, user_id=user_id)
    if not ok:
        return JsonResponse({'status': 'error', 'exito': False, 'mensaje': resultado}, status=400)

    import time
    segundos = max(0, int(resultado.get('expira_en', 0) - time.time()))
    try:
        s_id = int(stand_id)
    except (ValueError, TypeError):
        s_id = stand_id

    return JsonResponse({
        'status': 'ok',
        'exito': True,
        'mensaje': 'Stand bloqueado temporalmente por 90 segundos.',
        'stand_id': s_id,
        'tiempo_limite': 90,
        'expira_en': resultado.get('expira_en'),
        'segundos_restantes': segundos,
    })

class AsignacionStandViewSet(viewsets.ModelViewSet):
    queryset = AsignacionStand.objects.all()
    serializer_class = AsignacionStandSerializer
    
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [permissions.IsAuthenticated()]
        return [permissions.IsAuthenticated(), IsAdminUserRole()]
