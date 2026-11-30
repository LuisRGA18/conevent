import time
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from espacios.models import Stand, AsignacionStand

CACHE_LOCK_PREFIX = 'stand_lock_'
LOCK_DURATION_SECONDS = 90

def get_stand_lock(stand_id):
    """
    Retorna el diccionario de bloqueo si el stand está actualmente bloqueado por algún usuario/sesión,
    o None si está libre o expiró.
    """
    key = f"{CACHE_LOCK_PREFIX}{stand_id}"
    data = cache.get(key)
    if not data:
        return None
    ahora = time.time()
    if data.get('expira_en', 0) <= ahora:
        cache.delete(key)
        return None
    return data

def bloquear_stand(stand_id, session_key, user_id=None):
    """
    Intenta bloquear temporalmente un stand para la sesión/usuario por 90 segundos.
    Retorna (True, data) si tuvo éxito o si ya estaba bloqueado por el mismo usuario/sesión.
    Retorna (False, "motivo") si no está disponible.
    """
    try:
        stand_pk = int(str(stand_id).strip())
    except (ValueError, TypeError):
        return False, "Identificador de stand inválido."

    try:
        stand = Stand.objects.get(pk=stand_pk, esta_activo=True)
    except Stand.DoesNotExist:
        return False, "El stand no existe o está inactivo."

    # Verificar si ya tiene asignación activa en base de datos
    if AsignacionStand.objects.filter(stand=stand, activa=True).exists():
        return False, "El stand ya se encuentra ocupado por otro proyecto."

    lock_existente = get_stand_lock(stand_pk)
    ahora = time.time()
    
    # Si ya está bloqueado por otra sesión
    if lock_existente:
        misma_sesion = lock_existente.get('session_key') == session_key
        mismo_usuario = user_id and lock_existente.get('user_id') == user_id
        if not (misma_sesion or mismo_usuario):
            tiempo_restante = int(lock_existente.get('expira_en', 0) - ahora)
            return False, f"El stand está temporalmente reservado por otro usuario ({tiempo_restante}s restantes)."

    # Liberar cualquier otro stand que tuviera previamente bloqueado esta sesión
    liberar_bloqueo_de_sesion(session_key, except_stand_id=stand_pk)

    expira_en = ahora + LOCK_DURATION_SECONDS
    lock_data = {
        'stand_id': stand_pk,
        'session_key': session_key,
        'user_id': user_id,
        'expira_en': expira_en,
        'bloqueado_hasta': expira_en,
    }
    key = f"{CACHE_LOCK_PREFIX}{stand_pk}"
    cache.set(key, lock_data, timeout=LOCK_DURATION_SECONDS)
    return True, lock_data

def liberar_stand(stand_id, session_key=None, user_id=None, force=False):
    """
    Libera el bloqueo temporal de un stand si pertenece a la sesión/usuario o si force=True.
    """
    key = f"{CACHE_LOCK_PREFIX}{stand_id}"
    lock_existente = cache.get(key)
    if not lock_existente:
        return True

    if force:
        cache.delete(key)
        return True

    misma_sesion = session_key and lock_existente.get('session_key') == session_key
    mismo_usuario = user_id and lock_existente.get('user_id') == user_id
    if misma_sesion or mismo_usuario:
        cache.delete(key)
        return True

    return False

def liberar_bloqueo_de_sesion(session_key, except_stand_id=None):
    """
    Busca y libera cualquier bloqueo asociado a una clave de sesión.
    """
    if not session_key:
        return
    # Recorremos los stands activos para limpiar
    # Al ser típicamente decenas o cientos, revisamos las llaves activas
    for s in Stand.objects.filter(esta_activo=True).values_list('id', flat=True):
        if except_stand_id and s == except_stand_id:
            continue
        key = f"{CACHE_LOCK_PREFIX}{s}"
        data = cache.get(key)
        if data and data.get('session_key') == session_key:
            cache.delete(key)


def asignar_stand_a_proyecto(proyecto, stand_id=None, session_key=None, user_id=None):
    """
    Intenta asignar un stand específico (si fue seleccionado manual y válidamente)
    o asigna automáticamente mediante la lógica de distribución contigua/disponible.
    
    Retorna (True, asignacion/mensaje) o (False, mensaje_error).
    """
    from usuarios.models import Evento

    evento = proyecto.evento
    mesas = proyecto.mesas_requeridas or 1

    # 1. Intento de Asignación Manual si se pasó stand_id
    if stand_id:
        try:
            stand = Stand.objects.get(pk=stand_id, esta_activo=True)
            # Verificar si está bloqueado por el alumno actual o no tiene bloqueo ajeno
            lock = get_stand_lock(stand_id)
            if lock:
                misma_sesion = session_key and lock.get('session_key') == session_key
                mismo_user = user_id and lock.get('user_id') == user_id
                if not (misma_sesion or mismo_user):
                    # No pertenece a este alumno, fallback a automático
                    stand = None
            else:
                # Si no hay lock en cache, asegurar que no esté asignado en BD
                if AsignacionStand.objects.filter(stand=stand, activa=True).exists():
                    stand = None

            if stand:
                with transaction.atomic():
                    # Desactivar asignaciones previas si tuviera
                    AsignacionStand.objects.filter(proyecto=proyecto, activa=True).update(activa=False)
                    asignacion = AsignacionStand.objects.create(
                        stand=stand,
                        proyecto=proyecto,
                        activa=True
                    )
                    # Liberar el bloqueo en cache
                    liberar_stand(stand.pk, force=True)
                    return True, f"Stand {stand.numero} asignado exitosamente."
        except Exception:
            pass

    # 2. Asignación Automática (Fallback o elección voluntaria)
    return asignar_automatico_proyecto(proyecto)


def asignar_automatico_proyecto(proyecto):
    """
    Ejecuta el algoritmo de asignación automática para un proyecto individual aprobado.
    Busca stands disponibles en el recinto del evento, respetando los bloqueos temporales de otros alumnos.
    """
    evento = proyecto.evento
    mesas = proyecto.mesas_requeridas or 1

    # Verificar autorización para 3 mesas
    if mesas == 3 and not proyecto.mesas_autorizadas:
        return False, "La solicitud de 3 mesas requiere autorización del administrador."

    # Stands disponibles en el recinto del evento
    stands_disponibles = Stand.objects.filter(esta_activo=True)
    if evento and evento.recinto:
        stands_recinto = stands_disponibles.filter(planta__recinto=evento.recinto)
        if stands_recinto.exists():
            stands_disponibles = stands_recinto

    stands_disponibles = stands_disponibles.exclude(
        asignacion__activa=True
    ).order_by('planta__nivel', 'pos_fila', 'pos_col')

    # Filtrar aquellos que no tengan un lock temporal activo de otro usuario
    stands_libres = []
    for s in stands_disponibles:
        lock = get_stand_lock(s.id)
        if not lock:
            stands_libres.append(s)

    if not stands_libres or len(stands_libres) < mesas:
        return False, "No hay stands libres disponibles en este momento para la asignación automática."

    # Intentar asignar los stands necesarios
    with transaction.atomic():
        AsignacionStand.objects.filter(proyecto=proyecto, activa=True).update(activa=False)
        stands_asignados = []
        for i in range(mesas):
            s = stands_libres[i]
            AsignacionStand.objects.create(
                stand=s,
                proyecto=proyecto,
                activa=True
            )
            stands_asignados.append(s.numero)
            liberar_stand(s.id, force=True)

        return True, f"Stands {', '.join(stands_asignados)} asignados automáticamente."
