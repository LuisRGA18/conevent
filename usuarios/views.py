from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Avg, Count
from django.db import transaction
from decimal import Decimal
import re
import unicodedata
import random
from django.core.mail import send_mail
from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils import timezone

# Imports de ReportLab y QRCode
import qrcode
from io import BytesIO
from django.core.files.base import ContentFile
from reportlab.lib.pagesizes import letter, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.platypus import Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors

# 🟢 Aseguramos todos los modelos importados correctamente
from .models import (
    Usuario,
    Evento,
    ParticipacionEvento,
    Proyecto,
    Carrera,
    Integrante,
    CriterioEvaluacion,
    Evaluacion,
    DetalleEvaluacion,
    EvaluacionExterna,
    LogActividad,
)
from espacios.models import Recinto, Planta, Stand
from .forms import (
    ProyectoForm, RegistroForm,
    IntegranteFormSet, EvaluacionForm, AsignacionEvaluadorForm,
    CriterioEvaluacionForm, BaseCriterioFormSet
)

def get_client_ip(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0].strip()
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip

# ──────────────────────────────────────────────────────────────
# AUTENTICACIÓN
# ──────────────────────────────────────────────────────────────

def login_view(request):
    if request.user.is_authenticated:
        return redirect('index')

    if request.method == 'POST':
        usuario = request.POST.get('username')
        clave   = request.POST.get('password')
        user    = authenticate(request, username=usuario, password=clave)

        if user is not None:
            if user.is_active:
                if user.is_superuser:
                    login(request, user, backend='usuarios.backends.EmailOrUsernameBackend')
                    request.session['mostrar_bienvenida'] = True
                    LogActividad.objects.create(
                        usuario=user,
                        tipo='login',
                        descripcion="Inicio de sesión directo (superusuario)",
                        ip=get_client_ip(request)
                    )
                    return redirect('index')

                if request.COOKIES.get(f'dispositivo_seguro_{user.id}') == 'true':
                    login(request, user)
                    request.session['mostrar_bienvenida'] = True
                    LogActividad.objects.create(
                        usuario=user,
                        tipo='login',
                        descripcion="Inicio de sesión directo (dispositivo seguro)",
                        ip=get_client_ip(request)
                    )
                    return redirect('index')

                codigo_generado = str(random.randint(100000, 999999))
                request.session['pre_auth_user_id']    = user.id
                request.session['codigo_2fa_correcto'] = codigo_generado

                send_mail(
                    subject="Tu código de verificación — CONEVENT",
                    message=f"Tu código de verificación de inicio de sesión de dos factores es: {codigo_generado}",
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=False,
                )

                return redirect('verificar_2fa')
            else:
                messages.error(request, "Esta cuenta se encuentra desactivada.")
                LogActividad.objects.create(
                    usuario=user,
                    tipo='login_fallido',
                    descripcion="Intento de inicio de sesión fallido: cuenta desactivada",
                    ip=get_client_ip(request)
                )
        else:
            messages.error(request, "Usuario o contraseña incorrectos.")
            LogActividad.objects.create(
                usuario=None,
                tipo='login_fallido',
                descripcion=f"Intento de inicio de sesión fallido para el usuario/correo: '{usuario}'",
                ip=get_client_ip(request)
            )

    return render(request, 'usuarios/login.html')


def verificar_2fa_view(request):
    user_id        = request.session.get('pre_auth_user_id')
    codigo_correcto = request.session.get('codigo_2fa_correcto')

    if not user_id or not codigo_correcto:
        return redirect('login')

    user = get_object_or_404(Usuario, id=user_id)
    if user.is_superuser:
        login(request, user, backend='usuarios.backends.EmailOrUsernameBackend')
        return redirect('index')

    if request.method == 'POST':
        codigo_ingresado = request.POST.get('codigo_2fa', '').strip()
        recordar         = request.POST.get('recordar_dispositivo')

        if codigo_ingresado == codigo_correcto:
            request.session.pop('pre_auth_user_id', None)
            request.session.pop('codigo_2fa_correcto', None)

            login(request, user, backend='usuarios.backends.EmailOrUsernameBackend')
            request.session['mostrar_bienvenida'] = True

            LogActividad.objects.create(
                usuario=user,
                tipo='2fa_exitoso',
                descripcion="Verificación 2FA exitosa",
                ip=get_client_ip(request)
            )
            LogActividad.objects.create(
                usuario=user,
                tipo='login',
                descripcion="Inicio de sesión completado tras 2FA",
                ip=get_client_ip(request)
            )

            response = redirect('index')
            if recordar == 'si':
                response.set_cookie(
                    f'dispositivo_seguro_{user.id}', 'true',
                    max_age=24 * 60 * 60, httponly=True
                )
            return response
        else:
            messages.error(request, "Código de verificación incorrecto.")
            LogActividad.objects.create(
                usuario=user,
                tipo='2fa_fallido',
                descripcion="Código 2FA incorrecto ingresado",
                ip=get_client_ip(request)
            )

    return render(request, 'usuarios/verificar_2fa.html')


def logout_view(request):
    logout(request)
    return redirect('login')


def limpiar_texto(texto):
    return unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode('utf-8').lower().strip()


def registro_view(request):
    if request.user.is_authenticated:
        return redirect('index')

    if request.method == 'POST':
        form = RegistroForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)

            nombres   = form.cleaned_data['first_name']
            apellidos = form.cleaned_data['last_name']
            primer_nombre   = limpiar_texto(nombres.split()[0])
            primer_apellido = limpiar_texto(apellidos.split()[0])
            username_base   = f"{primer_nombre}.{primer_apellido}"

            contador = 1
            username_final = username_base
            while Usuario.objects.filter(username=username_final).exists():
                username_final = f"{username_base}{contador}"
                contador += 1

            user.username   = username_final
            user.first_name = nombres
            user.last_name  = apellidos
            user.email      = form.cleaned_data['email']

            # Sanitización estricta de rol en registro público
            if user.rol == 'ADMIN' or user.rol not in ('ALUMNO', 'EVALUADOR'):
                user.rol = 'ALUMNO'
                user.is_staff = False

            # Extraer matrícula del correo institucional si aplica (ej. 2023123456@uteq.edu.mx)
            matricula_match = re.search(r'\d+', user.email.split('@')[0])
            if matricula_match and not user.matricula_empleado:
                user.matricula_empleado = matricula_match.group(0)

            user.set_password(form.cleaned_data['password'])
            user.is_active  = False   
            user.save()

            LogActividad.objects.create(
                usuario=user,
                tipo='registro',
                descripcion=f"Registro de nuevo usuario creado (pendiente activación): {user.username} (rol: {user.rol})",
                ip=get_client_ip(request)
            )

            codigo_activacion = str(random.randint(100000, 999999))
            request.session['id_usuario_pendiente']     = user.id
            request.session['codigo_activacion_correcto'] = codigo_activacion

            send_mail(
                subject="Tu código de verificación — CONEVENT",
                message=f"Tu código de activación de cuenta es: {codigo_activacion}",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[user.email],
                fail_silently=False,
            )

            return redirect('activar_cuenta')
    else:
        form = RegistroForm()

    return render(request, 'usuarios/registro.html', {'form': form})


def activar_cuenta_view(request):
    user_id         = request.session.get('id_usuario_pendiente')
    codigo_correcto = request.session.get('codigo_activacion_correcto')

    if not user_id or not codigo_correcto:
        return redirect('registro')

    user = get_object_or_404(Usuario, id=user_id)

    if request.method == 'POST':
        codigo_ingresado = request.POST.get('codigo_activacion', '').strip()

        if codigo_ingresado == codigo_correcto:
            user.is_active = True
            user.save()
            del request.session['id_usuario_pendiente']
            del request.session['codigo_activacion_correcto']
            messages.success(
                request,
                f"¡Cuenta verificada! Tu usuario es: {user.username}. Ya puedes iniciar sesión."
            )
            return redirect('login')
        else:
            messages.error(request, "Código de validación incorrecto.")

    return render(request, 'usuarios/activar_cuenta.html')


# ──────────────────────────────────────────────────────────────
# LANDING PAGE DE BIENVENIDA (PÚBLICA)
# ──────────────────────────────────────────────────────────────

def landing_home_view(request):
    if request.user.is_authenticated:
        return redirect('index')
    return render(request, 'landing_home.html')

def landing_funciona_view(request):
    return render(request, 'landing_funciona.html')

def landing_faq_view(request):
    return render(request, 'landing_faq.html')

def landing_contacto_view(request):
    return render(request, 'landing_contacto.html')


# ──────────────────────────────────────────────────────────────
# HELPER Y GESTIÓN DE EVENTOS MULTI-EVENTO (RF-10)
# ──────────────────────────────────────────────────────────────

def get_evento_activo(request):
    """Obtiene el objeto Evento activo configurado en la sesión del usuario."""
    evento_id = request.session.get('evento_activo_id')
    if evento_id:
        try:
            return Evento.objects.select_related('recinto').get(pk=evento_id)
        except Evento.DoesNotExist:
            pass
    return None


def eventos_portal_view(request):
    """Portal público/inicio de selección de eventos académicos con verificación de acceso."""
    if not request.user.is_authenticated:
        return redirect('landing')

    # Solo eventos con estatus publicado/activo son visibles para Alumnos y Evaluadores
    eventos = Evento.objects.filter(
        Q(estatus='PUBLICADO') | Q(estatus='activo')
    ).select_related('recinto').order_by('-fecha_inicio')
    
    # Obtener los IDs de eventos en los que el usuario ya participa activamente
    eventos_usuario_ids = set()
    
    if request.user.rol == 'ADMIN':
        # El Admin tiene acceso automático a todos los eventos publicados
        eventos_usuario_ids = set(eventos.values_list('id', flat=True))
    else:
        # 1. Por inscripción previa guardada
        inscritos = ParticipacionEvento.objects.filter(usuario=request.user).values_list('evento_id', flat=True)
        eventos_usuario_ids.update(inscritos)
        
        # 2. Por ser creador de un proyecto en el evento
        proyectos_propios = Proyecto.objects.filter(creado_por=request.user).values_list('evento_id', flat=True)
        eventos_usuario_ids.update(proyectos_propios)
        
        # 3. Por ser integrante de un proyecto en el evento
        integraciones = Integrante.objects.filter(matricula=request.user.username).values_list('proyecto__evento_id', flat=True)
        eventos_usuario_ids.update(integraciones)
        
        # 4. Por ser evaluador asignado en el evento
        evaluaciones = Proyecto.objects.filter(evaluadores=request.user).values_list('evento_id', flat=True)
        eventos_usuario_ids.update(evaluaciones)

    # Adjuntar bandera de acceso a cada objeto evento
    for e in eventos:
        e.tiene_acceso = (e.id in eventos_usuario_ids)

    eventos_borrador = []
    if request.user.rol == 'ADMIN':
        eventos_borrador = Evento.objects.filter(
            Q(estatus='BORRADOR') | Q(estatus='borrador') | Q(estatus='INACTIVO') | Q(estatus='inactivo')
        ).select_related('recinto')

    return render(request, 'usuarios/eventos_portal.html', {
        'eventos': eventos,
        'eventos_borrador': eventos_borrador,
    })


@login_required(login_url='login')
def cambiar_estatus_evento_view(request, evento_id):
    """Permite al Administrador cambiar el estatus de un evento a PUBLICADO (soporta GET y POST)."""
    if request.user.rol != 'ADMIN':
        messages.error(request, "Acceso restringido a administradores.")
        return redirect('index')

    evento = get_object_or_404(Evento, pk=evento_id)
    evento.estatus = 'PUBLICADO'
    evento.save(update_fields=['estatus'])

    LogActividad.objects.create(
        usuario=request.user,
        tipo='cambio_estatus',
        descripcion=f"Evento '{evento.nombre}' publicado para toda la comunidad.",
        ip=get_client_ip(request)
    )
    messages.success(request, 'El evento ha sido publicado exitosamente.')

    next_url = request.POST.get('next') or request.GET.get('next')
    if next_url:
        return redirect(next_url)
    return redirect('eventos_portal')


# Alias de compatibilidad
publicar_evento_view = cambiar_estatus_evento_view


def seleccionar_evento_view(request, evento_id):
    """Selecciona un evento y lo guarda en la sesión HTTP si el usuario tiene acceso."""
    evento = get_object_or_404(Evento, pk=evento_id)

    if request.user.rol != 'ADMIN':
        # Los usuarios no administradores no pueden acceder a eventos en borrador
        if evento.estatus in ['borrador', 'BORRADOR']:
            messages.error(request, "Este evento aún no ha sido publicado.")
            return redirect('eventos_portal')

        tiene_acceso = (
            ParticipacionEvento.objects.filter(usuario=request.user, evento=evento).exists() or
            Proyecto.objects.filter(creado_por=request.user, evento=evento).exists() or
            Integrante.objects.filter(matricula=request.user.username, proyecto__evento=evento).exists() or
            Proyecto.objects.filter(evaluadores=request.user, evento=evento).exists()
        )
        if not tiene_acceso:
            return redirect('unirse_evento', evento_id=evento.id)

    request.session['evento_activo_id'] = evento_id
    request.session['evento_activo_nombre'] = evento.nombre
    return redirect('index')


@login_required(login_url='login')
def unirse_evento_view(request, evento_id):
    evento = get_object_or_404(Evento, pk=evento_id)

    # Si el evento no está publicado y el usuario no es admin, denegar acceso
    if request.user.rol != 'ADMIN' and evento.estatus in ['borrador', 'BORRADOR']:
        messages.error(request, "Este evento se encuentra en borrador y no admite registros aún.")
        return redirect('eventos_portal')

    # Si ya tiene acceso o es admin, redirigir directo
    if request.user.rol == 'ADMIN':
        request.session['evento_activo_id'] = evento.id
        request.session['evento_activo_nombre'] = evento.nombre
        return redirect('index')

    tiene_acceso_previo = (
        ParticipacionEvento.objects.filter(usuario=request.user, evento=evento).exists() or
        Proyecto.objects.filter(creado_por=request.user, evento=evento).exists() or
        Integrante.objects.filter(matricula=request.user.username, proyecto__evento=evento).exists() or
        Proyecto.objects.filter(evaluadores=request.user, evento=evento).exists()
    )
    if tiene_acceso_previo:
        request.session['evento_activo_id'] = evento.id
        request.session['evento_activo_nombre'] = evento.nombre
        return redirect('index')

    if request.method == 'POST':
        clave_ingresada = request.POST.get('clave_acceso', '').strip()

        # Si el evento no requiere clave o la clave coincide
        if not evento.clave_acceso or clave_ingresada == evento.clave_acceso:
            ParticipacionEvento.objects.get_or_create(usuario=request.user, evento=evento)
            request.session['evento_activo_id'] = evento.id
            request.session['evento_activo_nombre'] = evento.nombre
            messages.success(request, f'¡Te has unido exitosamente a "{evento.nombre}"!')
            return redirect('index')
        else:
            messages.error(request, 'La clave de acceso del evento es incorrecta.')

    return render(request, 'usuarios/unirse_evento.html', {'evento': evento})


def crear_evento_view(request):
    """Permite al administrador crear un nuevo evento en estado borrador."""
    if request.user.rol != 'ADMIN':
        return redirect('index')

    recintos = Recinto.objects.all()

    if request.method == 'POST':
        nombre = request.POST.get('nombre')
        descripcion = request.POST.get('descripcion', '')
        fecha_inicio = request.POST.get('fecha_inicio')
        fecha_fin = request.POST.get('fecha_fin')
        recinto_id = request.POST.get('recinto_id')
        clave_acceso = request.POST.get('clave_acceso', '').strip() or None

        evento = Evento.objects.create(
            nombre=nombre,
            descripcion=descripcion,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
            recinto_id=recinto_id,
            clave_acceso=clave_acceso,
            creado_por=request.user,
            estatus='borrador'
        )

        # 🟢 Poblado automático de los 3 criterios predeterminados para el nuevo evento
        CriterioEvaluacion.objects.create(
            evento=evento,
            nombre="Presentación y Exposición",
            descripcion="Claridad, desenvolvimiento, apoyo visual y respuesta a preguntas.",
            peso=Decimal('0.25'),
            activo=True
        )
        CriterioEvaluacion.objects.create(
            evento=evento,
            nombre="Funcionalidad Técnica",
            descripcion="Operatividad del proyecto, arquitectura y buenas prácticas técnicas.",
            peso=Decimal('0.25'),
            activo=True
        )
        CriterioEvaluacion.objects.create(
            evento=evento,
            nombre="Innovación y Propuesta de Valor",
            descripcion="Originalidad, impacto, viabilidad y relevancia de la solución.",
            peso=Decimal('0.50'),
            activo=True
        )

        messages.success(request, f'Evento "{evento.nombre}" creado exitosamente con sus 3 criterios base.')
        return redirect('seleccionar_evento', evento_id=evento.pk)

    return render(request, 'usuarios/crear_evento.html', {
        'recintos': recintos,
    })


# ──────────────────────────────────────────────────────────────
# DASHBOARD PRINCIPAL (CON CONTADORES REALES FILTRADOS POR EVENTO)
# ──────────────────────────────────────────────────────────────

def index_view(request):
    if not request.user.is_authenticated:
        return redirect('landing')

    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    if request.session.pop('mostrar_bienvenida', False):
        nombre = request.user.first_name or request.user.username
        messages.success(request, f"¡Bienvenido de nuevo, {nombre}!")

    context = {'evento_activo': evento}
    rol = request.user.rol

    if request.user.es_admin or rol == 'ADMIN':
        context['stats'] = {
            'total_usuarios': Usuario.objects.filter(is_active=True).count(),
            'total_proyectos': Proyecto.objects.filter(evento=evento).count(),
            'evaluados': Proyecto.objects.filter(evento=evento, calificacion_final__isnull=False).count(),
            'sin_evaluador': Proyecto.objects.filter(evento=evento, evaluadores__isnull=True).count()
        }

    elif rol == 'ALUMNO':
        proyecto = get_proyecto_alumno(request.user, evento)

        context['proyecto'] = proyecto
        context['tiene_proyecto'] = proyecto is not None

        if proyecto:
            context['num_integrantes'] = proyecto.miembros.count()
            context['calificacion'] = proyecto.calificacion_final
            context['estatus'] = proyecto.get_estatus_display()

    elif rol == 'EVALUADOR':
        proyectos_asignados = Proyecto.objects.filter(
            evento=evento,
            evaluadores=request.user
        ).count()
        proyectos_evaluados = request.user.evaluaciones.filter(
            proyecto__evento=evento,
            calificacion_final__isnull=False
        ).count()
        context['proyectos_asignados'] = proyectos_asignados
        context['proyectos_evaluados'] = proyectos_evaluados
        context['proyectos_pendientes'] = proyectos_asignados - proyectos_evaluados

    return render(request, 'seguridad/index.html', context)


# ──────────────────────────────────────────────────────────────
# VISTAS ALUMNO (REGISTRO, PANEL Y CONTROL TOTAL)
# ──────────────────────────────────────────────────────────────

def generar_qr_externo_proyecto(proyecto, base_url):
    qr_url = f"{base_url.rstrip('/')}/proyectos/{proyecto.id}/evaluar-externo/"
    qr = qrcode.QRCode(version=1, box_size=10, border=4)
    qr.add_data(qr_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    
    filename = f"qr_{proyecto.id}.png"
    proyecto.qr_evaluacion_externa.save(filename, ContentFile(buffer.getvalue()), save=True)


def get_proyecto_alumno(user, evento):
    """
    Obtiene el proyecto correspondiente a un alumno en el evento activo:
    1. Si es el creador del proyecto.
    2. Si su matrícula o correo institucional está registrado en los integrantes del proyecto.
    3. Si su username coincide con la matrícula de un integrante.
    """
    if not user or not evento:
        return None

    # 1. Búsqueda directa por creador
    proy = Proyecto.objects.filter(creado_por=user, evento=evento).prefetch_related('miembros').first()
    if proy:
        return proy

    # 2. Criterios de coincidencia por usuario
    identificadores = set()
    if getattr(user, 'username', None):
        identificadores.add(user.username.strip().lower())
    if getattr(user, 'matricula_empleado', None):
        identificadores.add(user.matricula_empleado.strip().lower())
    if getattr(user, 'email', None):
        user_email = user.email.strip().lower()
        identificadores.add(user_email)
        # Extraer números antes del @ si representa matrícula
        match_digits = re.search(r'\d+', user_email.split('@')[0])
        if match_digits:
            identificadores.add(match_digits.group(0))

    filtro_q = Q(proyecto__evento=evento)
    sub_q = Q()
    if getattr(user, 'email', None):
        sub_q |= Q(correo__iexact=user.email.strip())

    for ident in identificadores:
        sub_q |= Q(matricula__iexact=ident)

    integrante = Integrante.objects.filter(filtro_q & sub_q).select_related('proyecto').first()
    if integrante and integrante.proyecto:
        return integrante.proyecto

    return None


def vincular_datos_usuario_integrante(matricula_o_correo):
    """
    Busca si existe un Usuario en el sistema coincidiendo por matrícula o correo.
    Retorna un diccionario con datos actualizados si se encuentra.
    """
    if not matricula_o_correo:
        return None
    val = str(matricula_o_correo).strip().lower()
    user = Usuario.objects.filter(
        Q(email__iexact=val) |
        Q(username__iexact=val) |
        Q(matricula_empleado__iexact=val)
    ).first()
    if not user:
        # Intentar extraer dígitos si es correo institucional
        match_digits = re.search(r'\d+', val.split('@')[0])
        if match_digits:
            mat = match_digits.group(0)
            user = Usuario.objects.filter(
                Q(username__iexact=mat) |
                Q(matricula_empleado__iexact=mat)
            ).first()

    return user


@login_required(login_url='login')
def panel_alumno_view(request):
    """🟢 Home/Dashboard del Alumno: Resuelve el bug del POST y envía variables exactas."""
    if request.user.rol != 'ALUMNO':
        return redirect('index')

    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    if request.method == 'POST':
        # Procesamos la creación/edición del proyecto delegando a la vista unificada
        return registrar_proyecto_view(request)

    proyecto = get_proyecto_alumno(request.user, evento)
    carreras = Carrera.objects.all()

    form = ProyectoForm(instance=proyecto) if proyecto else None
    formset = IntegranteFormSet(instance=proyecto) if proyecto else None

    return render(request, 'usuarios/registrar_proyecto.html', {
        'proyecto': proyecto,
        'proyecto_registrado': proyecto,
        'miembros': proyecto.miembros.all() if proyecto else [],
        'carreras': carreras,
        'form': form,
        'formset': formset,
        'evento_activo': evento,
    })


@login_required(login_url='login')
def registrar_proyecto_view(request):
    """🟢 Vista unificada de Gestión y Formulario: Remueve restricciones de estatus e inyecta al líder y compañeros."""
    if request.user.rol != 'ALUMNO':
        messages.error(request, "Solo los alumnos pueden acceder a esta sección.")
        return redirect('index')

    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    # Contingencia carreras vacías
    if not Carrera.objects.exists():
        messages.error(request, "No hay carreras registradas. Contacta al administrador del evento.")

    proyecto = get_proyecto_alumno(request.user, evento)

    if request.method == 'POST':
        # Caso A: El proyecto ya existe y se está editando
        if proyecto:
            form = ProyectoForm(request.POST, request.FILES, instance=proyecto)
            formset = IntegranteFormSet(request.POST, instance=proyecto)
            if form.is_valid() and formset.is_valid():
                # Enforce that the leader is NOT deleted and es_lider remains True
                for f in formset.forms:
                    if f.instance.pk and f.instance.es_lider:
                        f.cleaned_data['DELETE'] = False
                        f.cleaned_data['es_lider'] = True

                with transaction.atomic():
                    proy_edit = form.save(commit=False)
                    proy_edit.mesas_requeridas = 1
                    proy_edit.save()
                    instancias = formset.save(commit=False)
                    for obj in formset.deleted_objects:
                        obj.delete()
                    for integrante in instancias:
                        # Auto-vinculación si el usuario ya existe en ConEvent
                        usuario_encontrado = vincular_datos_usuario_integrante(integrante.correo or integrante.matricula)
                        if usuario_encontrado:
                            if usuario_encontrado.email and not integrante.correo:
                                integrante.correo = usuario_encontrado.email
                            if usuario_encontrado.get_full_name() and not integrante.nombre_completo:
                                integrante.nombre_completo = usuario_encontrado.get_full_name()
                            if usuario_encontrado.matricula_empleado and not integrante.matricula:
                                integrante.matricula = usuario_encontrado.matricula_empleado
                        integrante.save()
                    formset.save_m2m()
                messages.success(request, "¡Los datos de tu proyecto se actualizaron con éxito!")
                return redirect('mi_proyecto')
            else:
                messages.error(request, "Por favor, corrige los errores en el formulario.")

        # Caso B: El proyecto no existe y se está creando desde cero
        else:
            titulo = request.POST.get('titulo')
            descripcion = request.POST.get('descripcion')
            carrera_id = request.POST.get('carrera')
            grupo = request.POST.get('grupo', '').strip().upper()
            categoria = request.POST.get('categoria')
            logo = request.FILES.get('logo')
            mesas = 1

            if titulo and descripcion and carrera_id and grupo:
                carrera_obj = Carrera.objects.get(id=carrera_id)

                with transaction.atomic():
                    # 1. Creamos el proyecto limpio asociado al evento con estatus Aprobado por defecto
                    nuevo_proyecto = Proyecto.objects.create(
                        evento=evento,
                        titulo=titulo,
                        descripcion=descripcion,
                        carrera=carrera_obj,
                        grupo=grupo,
                        categoria=categoria,
                        logo=logo,
                        creado_por=request.user,
                        mesas_requeridas=mesas,
                        estatus='aprobado'
                    )

                    # 2. AUTOMÁTICO: Insertamos al creador logueado como Integrante Líder
                    # Obtener matrícula real: desde matricula_empleado o extrayendo dígitos de email/username
                    matricula_lider = request.user.matricula_empleado
                    if not matricula_lider and request.user.email:
                        match_mat = re.search(r'\d+', request.user.email.split('@')[0])
                        if match_mat:
                            matricula_lider = match_mat.group(0)
                    if not matricula_lider:
                        matricula_lider = request.user.username

                    Integrante.objects.create(
                        proyecto=nuevo_proyecto,
                        nombre_completo=f"{request.user.first_name} {request.user.last_name}".strip() or request.user.username,
                        matricula=matricula_lider,
                        correo=request.user.email,
                        es_lider=True
                    )

                    # 3. ADICIONALES: Procesamos los integrantes extras del wizard
                    extra_matriculas = request.POST.getlist('extra_matricula[]')
                    extra_nombres = request.POST.getlist('extra_nombres[]')
                    extra_apellidos = request.POST.getlist('extra_apellidos[]')
                    
                    for i in range(len(extra_matriculas)):
                        mat = extra_matriculas[i].strip()
                        nom = extra_nombres[i].strip()
                        ape = extra_apellidos[i].strip()
                        
                        if mat and nom:
                            nombre_completo = f"{nom} {ape}".strip()
                            correo_integrante = f"{mat}@alumnos.uteq.edu.mx"

                            # Auto-vinculación si el usuario ya existe en ConEvent
                            usuario_encontrado = vincular_datos_usuario_integrante(mat)
                            if usuario_encontrado:
                                if usuario_encontrado.email:
                                    correo_integrante = usuario_encontrado.email
                                if usuario_encontrado.get_full_name():
                                    nombre_completo = usuario_encontrado.get_full_name()
                                if usuario_encontrado.matricula_empleado:
                                    mat = usuario_encontrado.matricula_empleado

                            Integrante.objects.create(
                                proyecto=nuevo_proyecto,
                                nombre_completo=nombre_completo,
                                matricula=mat,
                                correo=correo_integrante,
                                es_lider=False
                            )

                    # 4. Asignación de Stand (Manual con temporizador o Automática por fallback/elección)
                    from espacios.services import asignar_stand_a_proyecto, get_stand_lock, liberar_stand
                    modo_asignacion = request.POST.get('modo_asignacion_stand', 'manual')
                    stand_seleccionado_id = request.POST.get('stand_seleccionado_id')
                    timer_expirado = request.POST.get('timer_expirado') == '1'

                    if not request.session.session_key:
                        request.session.save()
                    session_key = request.session.session_key
                    user_id = request.user.id

                    asignado_ok = False
                    msg_asignacion = ""

                    if modo_asignacion == 'manual' and stand_seleccionado_id and not timer_expirado:
                        try:
                            s_id = int(stand_seleccionado_id)
                            asignado_ok, msg_asignacion = asignar_stand_a_proyecto(
                                nuevo_proyecto,
                                stand_id=s_id,
                                session_key=session_key,
                                user_id=user_id
                            )
                        except (ValueError, TypeError):
                            asignado_ok = False

                    if not asignado_ok:
                        # Fallback a automático (ya sea porque eligió automático, expiró el temporizador, o el stand ya no estaba disponible)
                        if stand_seleccionado_id:
                            liberar_stand(stand_seleccionado_id, session_key=session_key, user_id=user_id, force=True)

                        asignado_ok, msg_asignacion = asignar_stand_a_proyecto(
                            nuevo_proyecto,
                            stand_id=None,
                            session_key=session_key,
                            user_id=user_id
                        )
                        if timer_expirado:
                            messages.warning(
                                request,
                                "El tiempo de selección expiró (1:30 min). Tu proyecto se ha guardado exitosamente y el lugar se asignó mediante la distribución automática del sistema."
                            )
                        elif modo_asignacion == 'automatico':
                            messages.info(
                                request,
                                f"Lugar asignado automáticamente: {msg_asignacion}"
                            )

                    # 5. Generación automática de QR para evaluación externa
                    base_url = request.build_absolute_uri('/')
                    generar_qr_externo_proyecto(nuevo_proyecto, base_url)

                messages.success(request, "¡Proyecto registrado con éxito! Te hemos asignado automáticamente como líder de equipo.")
                return redirect('mi_proyecto')
            else:
                messages.error(request, "Por favor, completa todos los campos obligatorios.")

    # GET response (or invalid POST)
    carreras = Carrera.objects.all()
    if request.method == 'POST' and proyecto:
        # form and formset are already bound with errors
        pass
    else:
        form = ProyectoForm(instance=proyecto) if proyecto else None
        formset = IntegranteFormSet(instance=proyecto) if proyecto else None

    return render(request, 'usuarios/registrar_proyecto.html', {
        'proyecto_registrado': proyecto,
        'proyecto': proyecto,
        'carreras': carreras,
        'form': form,
        'formset': formset,
    })


@login_required(login_url='login')
def eliminar_proyecto_view(request, pk):
    """🟢 Endpoint POST definitivo para eliminar el proyecto y limpiar el flujo."""
    if request.user.rol != 'ALUMNO':
        return redirect('index')
        
    proyecto = get_object_or_404(Proyecto, pk=pk, creado_por=request.user)
    
    if request.method == 'POST':
        proyecto.delete()
        messages.success(request, "Tu proyecto fue eliminado correctamente del sistema ConEvent.")
        return redirect('mi_proyecto')
        
    return redirect('mi_proyecto')


@login_required(login_url='login')
def ver_calificacion_view(request):
    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    proyecto = get_proyecto_alumno(request.user, evento)

    evaluaciones = list(proyecto.evaluaciones.select_related('evaluador').all()) if proyecto else []
    evaluaciones_externas = list(proyecto.evaluaciones_externas.all().order_by('-id')) if proyecto else []

    mapa_cualitativo = {'AU': 10.0, 'DE': 9.0, 'SA': 8.0, 'NA': 6.0}
    ext_vals = []
    for ev in evaluaciones_externas:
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
    promedio_externo = round(sum(ext_vals) / len(ext_vals), 2) if ext_vals else None

    doc_vals = [float(e.calificacion_final) for e in evaluaciones if e.calificacion_final is not None]
    promedio_docente = round(sum(doc_vals) / len(doc_vals), 2) if doc_vals else None

    context = {
        'proyecto': proyecto,
        'evaluaciones': evaluaciones,
        'evaluaciones_docentes': evaluaciones,
        'evaluacion': evaluaciones[0] if evaluaciones else None,
        'evaluaciones_externas': evaluaciones_externas,
        'promedio_docente': promedio_docente,
        'promedio_externo': promedio_externo,
        'evento_activo': evento,
    }
    return render(request, 'seguridad/mis_calificaciones.html', context)


# ──────────────────────────────────────────────────────────────
# VISTAS EVALUADOR
# ──────────────────────────────────────────────────────────────

@login_required(login_url='login')
def proyectos_asignados_view(request):
    if not request.user.es_evaluador:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('index')

    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    proyectos = Proyecto.objects.filter(
        evento=evento,
        evaluadores=request.user
    ).prefetch_related('miembros', 'evaluaciones').select_related('carrera')

    proyectos_list = list(proyectos)
    for proyecto in proyectos_list:
        proyecto.calificacion_display = proyecto.get_calificacion_promedio()
        proyecto.mi_evaluacion = proyecto.evaluaciones.filter(evaluador=request.user).first()

    return render(request, 'usuarios/proyectos_asignados.html', {
        'proyectos': proyectos_list,
        'evento_activo': evento,
    })


@login_required(login_url='login')
def evaluar_proyecto_view(request, pk):
    if not request.user.es_evaluador:
        messages.error(request, "No tienes permiso.")
        return redirect('index')

    proyecto = get_object_or_404(Proyecto, pk=pk, evaluadores=request.user)
    criterios = CriterioEvaluacion.objects.filter(evento=proyecto.evento, activo=True)
    if not criterios.exists():
        criterios = CriterioEvaluacion.objects.filter(activo=True)
    
    # Buscar/crear evaluación existente de ESTE evaluador específico
    evaluacion, created = Evaluacion.objects.get_or_create(
        proyecto=proyecto,
        evaluador=request.user,
        defaults={'comentarios': ''}
    )
    
    # Cargar detalles existentes de este evaluador
    detalles_existentes = {}
    for detalle in evaluacion.detalles.all():
        detalles_existentes[detalle.criterio_id] = detalle.calificacion_cualitativa

    if request.method == 'POST':
        form = EvaluacionForm(request.POST, instance=evaluacion)
        
        # Si hay criterios, la calificación numérica se calculará por lo que prellenamos con 0.0
        if criterios.exists():
            post_data = request.POST.copy()
            post_data['calificacion'] = '0.00'
            form = EvaluacionForm(post_data, instance=evaluacion)

        if form.is_valid():
            error_rubrica = False
            respuestas_criterios = {}
            if criterios.exists():
                for c in criterios:
                    clave_post = f"criterio_{c.id}"
                    valor = request.POST.get(clave_post)
                    if not valor or valor not in ['AU', 'DE', 'SA', 'NA']:
                        error_rubrica = True
                        messages.error(request, f"Por favor, selecciona una calificación para el criterio: {c.nombre}")
                    else:
                        respuestas_criterios[c.id] = valor
            
            if not error_rubrica:
                with transaction.atomic():
                    # 1. Guardar o actualizar la evaluación base usando update_or_create
                    comentarios = form.cleaned_data.get('comentarios') or request.POST.get('comentarios', '').strip() or request.POST.get('comentarios_evaluador', '').strip() or ''
                    from django.utils import timezone
                    evaluacion, created = Evaluacion.objects.update_or_create(
                        proyecto=proyecto,
                        evaluador=request.user,
                        defaults={
                            'comentarios': comentarios,
                            'fecha_evaluacion': timezone.now(),
                        }
                    )

                    # 2. Guardar detalles de la rúbrica si existen
                    if criterios.exists():
                        calificacion_total = Decimal('0')
                        peso_total = Decimal('0')
                        
                        mapa = {
                            'AU': Decimal('10'),
                            'DE': Decimal('9'),
                            'SA': Decimal('8'),
                            'NA': Decimal('6')
                        }
                        
                        for c_id, val_cualitativo in respuestas_criterios.items():
                            criterio_obj = CriterioEvaluacion.objects.get(id=c_id)
                            valor = mapa.get(val_cualitativo, Decimal('0'))
                            DetalleEvaluacion.objects.update_or_create(
                                evaluacion=evaluacion,
                                criterio=criterio_obj,
                                defaults={
                                    'calificacion_cualitativa': val_cualitativo,
                                    'calificacion_numerica': valor
                                }
                            )
                            calificacion_total += valor * Decimal(str(criterio_obj.peso))
                            peso_total += Decimal(str(criterio_obj.peso))
                            
                        if peso_total > 0:
                            evaluacion.calificacion_final = round(calificacion_total, 2)

                    # Después de guardar evaluacion
                    evaluacion.save()

                    # Recargar el proyecto desde BD y recalcular
                    proyecto.refresh_from_db()
                    proyecto.actualizar_calificacion_final()

                    # 🟢 Registrar log de auditoría
                    evaluacion.refresh_from_db()
                    LogActividad.objects.create(
                        usuario=request.user,
                        tipo='evaluacion',
                        descripcion=f"Evaluación registrada/actualizada para proyecto '{proyecto.titulo}' (Código: {proyecto.codigo}) con calificación: {evaluacion.calificacion_final}",
                        ip=get_client_ip(request)
                    )

                messages.success(request, f'Evaluación guardada con éxito para "{proyecto.titulo}".')
                return redirect('proyectos_asignados')
    else:
        form = EvaluacionForm(instance=evaluacion)

    return render(request, 'usuarios/evaluar_proyecto.html', {
        'form':       form,
        'proyecto':   proyecto,
        'integrantes': proyecto.miembros.all(),  
        'ya_evaluado': not created,
        'criterios':  criterios,
        'detalles_existentes': detalles_existentes,
    })


# ──────────────────────────────────────────────────────────────
# VISTAS ADMINISTRADOR
# ──────────────────────────────────────────────────────────────

@login_required(login_url='login')
def panel_admin_view(request):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        messages.error(request, "No tienes permiso.")
        return redirect('index')

    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    from django.db.models import Count, Avg, Case, When, Value, FloatField

    calificacion_numerica_expr = Case(
        When(evaluaciones_externas__calificacion='AU', then=Value(10.0)),
        When(evaluaciones_externas__calificacion='DE', then=Value(9.0)),
        When(evaluaciones_externas__calificacion='SA', then=Value(8.0)),
        When(evaluaciones_externas__calificacion='NA', then=Value(6.0)),
        default=Value(0.0),
        output_field=FloatField()
    )

    qs = Proyecto.objects.filter(evento=evento).select_related(
        'creado_por', 'carrera'
    ).prefetch_related('miembros', 'evaluadores', 'asignaciones_stands__stand').annotate(
        num_externas=Count('evaluaciones_externas', distinct=True),
        promedio_externa=Avg(calificacion_numerica_expr)
    )

    q       = request.GET.get('q', '').strip()
    estatus = request.GET.get('estatus', '').strip()
    filtro  = request.GET.get('filtro', '').strip()

    # Filtros desde las tarjetas del dashboard
    if filtro == 'evaluados':
        qs = qs.filter(calificacion_final__isnull=False)
    elif filtro == 'sin_evaluador':
        qs = qs.filter(evaluadores__isnull=True)

    if q:
        qs = qs.filter(
            Q(titulo__icontains=q) | 
            Q(creado_por__username__icontains=q) |
            Q(creado_por__first_name__icontains=q)
        )
    if estatus:
        qs = qs.filter(estatus=estatus)

    qs = qs.order_by('-id')

    proyectos_list = list(qs)
    for proyecto in proyectos_list:
        proyecto.calificacion_display = proyecto.get_calificacion_promedio()

    from espacios.models import AsignacionStand
    solicitudes_cambio = AsignacionStand.objects.filter(
        proyecto__evento=evento,
        cambio_solicitado=True,
        cambio_autorizado__isnull=True
    ).select_related('proyecto', 'stand')

    # Métricas del Dashboard Admin
    total_usuarios = Usuario.objects.filter(is_active=True).count()
    total_proyectos = Proyecto.objects.filter(evento=evento).count()
    proyectos_evaluados = Proyecto.objects.filter(evento=evento, calificacion_final__isnull=False).count()
    sin_evaluador_count = Proyecto.objects.filter(evento=evento, evaluadores__isnull=True).count()

    criterios_evento = CriterioEvaluacion.objects.filter(evento=evento, activo=True)
    suma_rubrica = sum(c.peso for c in criterios_evento)
    porcentaje_rubrica = int(suma_rubrica * 100)

    return render(request, 'usuarios/panel_admin.html', {
        'todos_los_proyectos': proyectos_list,
        'todos_los_docentes':  Usuario.objects.filter(rol='EVALUADOR'),
        'q':               q,
        'estatus_filtro':  estatus,
        'estatus_choices': Proyecto.ESTATUS_CHOICES,
        'solicitudes_cambio': solicitudes_cambio,
        'total_usuarios':  total_usuarios,
        'total_proyectos': total_proyectos,
        'proyectos_evaluados': proyectos_evaluados,
        'sin_evaluador':   sin_evaluador_count,
        'filtro_activo':   filtro,
        'evento_activo':   evento,
        'criterios_evento': criterios_evento,
        'porcentaje_rubrica': porcentaje_rubrica,
    })


@login_required(login_url='login')
def cambiar_estatus_proyecto_view(request, pk):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        return redirect('index')
        
    proyecto = get_object_or_404(Proyecto, pk=pk)
    if request.method == 'POST':
        nuevo_estatus = request.POST.get('nuevo_estatus')
        if nuevo_estatus in ['revision', 'aprobado', 'rechazado']:
            proyecto.estatus = nuevo_estatus
            proyecto.save(update_fields=['estatus'])
            LogActividad.objects.create(
                usuario=request.user,
                tipo='cambio_estatus',
                descripcion=f"Estatus del proyecto '{proyecto.titulo}' cambiado a: {proyecto.get_estatus_display()}",
                ip=get_client_ip(request)
            )
            messages.success(request, f'Estatus del proyecto "{proyecto.titulo}" cambiado a: {proyecto.get_estatus_display()}.')
    return redirect('panel_admin')


@login_required(login_url='login')
def eliminar_proyecto_admin_view(request, pk):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        return redirect('index')
    
    if request.method == 'POST':
        proyecto = get_object_or_404(Proyecto, pk=pk)
        titulo = proyecto.titulo
        proyecto.delete()
        messages.success(request, f'Proyecto "{titulo}" eliminado correctamente.')
    
    return redirect('panel_admin')


@login_required(login_url='login')
def gestionar_criterios_view(request):
    """Permite al administrador configurar, editar y añadir criterios para el evento activo."""
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('index')

    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    # Si el evento no tiene criterios registrados, inicializar automáticamente los 3 predeterminados
    if not evento.criterios.exists():
        CriterioEvaluacion.objects.bulk_create([
            CriterioEvaluacion(
                evento=evento,
                nombre="Presentación y Exposición",
                descripcion="Claridad, desenvolvimiento, apoyo visual y respuesta a preguntas.",
                peso=Decimal('0.25'),
                activo=True
            ),
            CriterioEvaluacion(
                evento=evento,
                nombre="Funcionalidad Técnica",
                descripcion="Operatividad del proyecto, arquitectura y buenas prácticas técnicas.",
                peso=Decimal('0.25'),
                activo=True
            ),
            CriterioEvaluacion(
                evento=evento,
                nombre="Innovación y Propuesta de Valor",
                descripcion="Originalidad, impacto, viabilidad y relevancia de la solución.",
                peso=Decimal('0.50'),
                activo=True
            ),
        ])

    num_criterios = evento.criterios.count()
    extra_forms = 1 if num_criterios < 10 else 0

    from django.forms import inlineformset_factory
    CriterioFormSet = inlineformset_factory(
        Evento,
        CriterioEvaluacion,
        form=CriterioEvaluacionForm,
        formset=BaseCriterioFormSet,
        extra=extra_forms,
        can_delete=True,
        max_num=10,
        validate_max=True
    )

    if request.method == 'POST':
        formset = CriterioFormSet(request.POST, instance=evento)
        if formset.is_valid():
            formset.save()
            criterios_activos = evento.criterios.filter(activo=True)
            suma_pesos = sum(c.peso for c in criterios_activos)
            if suma_pesos != Decimal('1.00'):
                messages.warning(
                    request,
                    f"Criterios guardados. Atención: Las ponderaciones activas suman {int(suma_pesos * 100)}% (deben sumar 100%)."
                )
            else:
                messages.success(request, "Criterios de evaluación actualizados exitosamente (Suma: 100%).")
            return redirect('gestionar_criterios')
        else:
            messages.error(request, "Por favor corrige los errores indicados en el formulario de criterios.")
    else:
        formset = CriterioFormSet(instance=evento)

    criterios_activos = evento.criterios.filter(activo=True)
    suma_pesos = sum(c.peso for c in criterios_activos)
    porcentaje_actual = int(suma_pesos * 100)

    return render(request, 'usuarios/gestionar_criterios.html', {
        'evento': evento,
        'evento_activo': evento,
        'formset': formset,
        'total_criterios': evento.criterios.count(),
        'porcentaje_actual': porcentaje_actual,
        'puede_agregar': evento.criterios.count() < 10,
    })



@login_required(login_url='login')
def asignar_evaluador_view(request, pk):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        return redirect('index')

    proyecto = get_object_or_404(Proyecto, pk=pk)
    
    if request.method == 'POST':
        evaluador_id = request.POST.get('evaluador_id') or request.POST.get('docente_id')
        if evaluador_id:
            evaluador = get_object_or_404(Usuario, pk=evaluador_id, rol='EVALUADOR')
            # Agregar sin reemplazar — ManyToMany permite múltiples
            proyecto.evaluadores.add(evaluador)
            messages.success(request, 
                f'Evaluador {evaluador.get_full_name()} agregado correctamente.')
        return redirect('panel_admin')
    
    # Evaluadores disponibles — mostrar todos incluso si ya están en otros proyectos
    evaluadores_disponibles = Usuario.objects.filter(rol='EVALUADOR', is_active=True)
    evaluadores_actuales = proyecto.evaluadores.all()
    
    return render(request, 'usuarios/asignar_evaluador.html', {
        'proyecto': proyecto,
        'evaluadores': evaluadores_disponibles,
        'evaluadores_actuales': evaluadores_actuales
    })

@login_required(login_url='login')
def desasignar_evaluador_view(request, pk):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        return redirect('index')

    if request.method == 'POST':
        proyecto = get_object_or_404(Proyecto, pk=pk)
        evaluador_id = request.POST.get('evaluador_id') or request.POST.get('docente_id')
        if evaluador_id:
            evaluador = get_object_or_404(Usuario, pk=evaluador_id)
            proyecto.evaluadores.remove(evaluador)
            messages.success(request, 
                f'Evaluador {evaluador.get_full_name()} desasignado correctamente.')
    return redirect('panel_admin')


@login_required(login_url='login')
def guardar_comentario_admin_view(request, pk):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        return redirect('index')

    proyecto = get_object_or_404(Proyecto, pk=pk)
    if request.method == 'POST':
        comentarios = request.POST.get('comentarios', '').strip()
        proyecto.comentarios_evaluador = comentarios
        proyecto.save(update_fields=['comentarios_evaluador'])
        messages.success(request, f'Comentarios actualizados para "{proyecto.titulo}".')
    return redirect('panel_admin')


@login_required(login_url='login')
def editar_proyecto_view(request, pk):
    """
    Permite al alumno creador editar su proyecto si se encuentra en revisión o aprobado,
    y al administrador editar cualquier proyecto independientemente de su estado.
    """
    if request.user.rol == 'ADMIN':
        proyecto = get_object_or_404(Proyecto, pk=pk)
    else:
        if request.user.rol != 'ALUMNO':
            messages.error(request, "Solo los alumnos o administradores pueden acceder a esta sección.")
            return redirect('index')
        proyecto = get_object_or_404(Proyecto, pk=pk, creado_por=request.user)
        if proyecto.estatus == 'rechazado':
            messages.error(request, 'No puedes editar un proyecto que ha sido rechazado.')
            return redirect('mi_proyecto')

    if request.method == 'POST':
        form = ProyectoForm(request.POST, request.FILES, instance=proyecto)
        formset = IntegranteFormSet(request.POST, instance=proyecto)
        if form.is_valid() and formset.is_valid():
            # Enforce that the leader is NOT deleted and es_lider remains True
            for f in formset.forms:
                if f.instance.pk and f.instance.es_lider:
                    f.cleaned_data['DELETE'] = False
                    f.cleaned_data['es_lider'] = True
            with transaction.atomic():
                form.save()
                instancias = formset.save(commit=False)
                for obj in formset.deleted_objects:
                    obj.delete()
                for integrante in instancias:
                    # Auto-vinculación si el usuario ya existe en ConEvent
                    usuario_encontrado = vincular_datos_usuario_integrante(integrante.correo or integrante.matricula)
                    if usuario_encontrado:
                        if usuario_encontrado.email and not integrante.correo:
                            integrante.correo = usuario_encontrado.email
                        if usuario_encontrado.get_full_name() and not integrante.nombre_completo:
                            integrante.nombre_completo = usuario_encontrado.get_full_name()
                        if usuario_encontrado.matricula_empleado and not integrante.matricula:
                            integrante.matricula = usuario_encontrado.matricula_empleado
                    integrante.save()
                formset.save_m2m()
            messages.success(request, "¡Los datos del proyecto se actualizaron con éxito!")
            if request.user.rol == 'ADMIN':
                return redirect('panel_admin')
            return redirect('mi_proyecto')
        else:
            messages.error(request, "Por favor, corrige los errores en el formulario.")
    else:
        form = ProyectoForm(instance=proyecto)
        formset = IntegranteFormSet(instance=proyecto)

    return render(request, 'usuarios/editar_proyecto.html', {
        'proyecto': proyecto,
        'form': form,
        'formset': formset,
    })


# ──────────────────────────────────────────────────────────────
# EVALUACION EXTERNA PÚBLICA Y ENLACES QR
# ──────────────────────────────────────────────────────────────

def evaluar_externo_view(request, proyecto_id):
    from decouple import config
    proyecto = get_object_or_404(Proyecto, id=proyecto_id)
    error_msg = None
    exito = False

    # Consultar los criterios de evaluación activos para el evento del proyecto
    criterios = CriterioEvaluacion.objects.filter(evento=proyecto.evento, activo=True).order_by('id')
    if not criterios.exists():
        criterios = CriterioEvaluacion.objects.filter(activo=True).order_by('id')

    if request.method == 'POST':
        nombre_visitante = request.POST.get('nombre_visitante', '').strip()
        empresa_procedencia = request.POST.get('empresa_procedencia', '').strip()
        correo_contacto = request.POST.get('correo_contacto', '').strip().lower()
        telefono_contacto = request.POST.get('telefono_contacto', '').strip()
        comentario = request.POST.get('comentario', '').strip()
        codigo_acceso = request.POST.get('codigo_acceso', '').strip()

        codigo_correcto = config('CODIGO_EVALUACION_EXTERNA', default='1407')
        if not nombre_visitante or not empresa_procedencia or not correo_contacto or not codigo_acceso:
            error_msg = "Por favor, completa todos los campos obligatorios."
        elif codigo_acceso != codigo_correcto:
            error_msg = "Código de acceso incorrecto. Solicita el código correcto en el stand del proyecto."
        elif EvaluacionExterna.objects.filter(proyecto=proyecto, correo_contacto=correo_contacto).exists():
            error_msg = "Este correo electrónico ya ha registrado una evaluación para este proyecto."
        else:
            # Procesar criterios dinámicos si existen
            mapa_valores = {
                'AU': Decimal('10'),
                'DE': Decimal('9'),
                'SA': Decimal('8'),
                'NA': Decimal('6')
            }

            calificacion_final_externa = None
            if criterios.exists():
                suma_ponderada = Decimal('0')
                peso_total = Decimal('0')
                faltan_criterios = False

                for c in criterios:
                    val_crit = request.POST.get(f'criterio_{c.id}', '').strip()
                    if not val_crit or val_crit not in mapa_valores:
                        faltan_criterios = True
                        break
                    peso = Decimal(str(c.peso)) if c.peso else Decimal('1')
                    suma_ponderada += mapa_valores[val_crit] * peso
                    peso_total += peso

                if faltan_criterios:
                    error_msg = "Por favor, evalúa todos los criterios de la rúbrica."
                elif peso_total > Decimal('0'):
                    promedio_ponderado = suma_ponderada / peso_total
                    # Determinar escala cualitativa equivalente
                    if promedio_ponderado >= Decimal('9.5'):
                        calificacion_final_externa = 'AU'
                    elif promedio_ponderado >= Decimal('8.5'):
                        calificacion_final_externa = 'DE'
                    elif promedio_ponderado >= Decimal('7.5'):
                        calificacion_final_externa = 'SA'
                    else:
                        calificacion_final_externa = 'NA'
            else:
                # Fallback selector directo si no hay criterios parametrizados
                calificacion_directa = request.POST.get('calificacion', '').strip()
                if calificacion_directa in ['AU', 'DE', 'SA', 'NA']:
                    calificacion_final_externa = calificacion_directa
                else:
                    error_msg = "Por favor, selecciona una calificación para el proyecto."

            if not error_msg and calificacion_final_externa:
                EvaluacionExterna.objects.create(
                    proyecto=proyecto,
                    nombre_visitante=nombre_visitante,
                    empresa_procedencia=empresa_procedencia,
                    correo_contacto=correo_contacto,
                    telefono_contacto=telefono_contacto,
                    calificacion=calificacion_final_externa,
                    comentario=comentario,
                    codigo_acceso_usado=codigo_acceso
                )
                LogActividad.objects.create(
                    usuario=None,
                    tipo='evaluacion_externa',
                    descripcion=f"Evaluación externa registrada por '{nombre_visitante}' ({empresa_procedencia}) para proyecto '{proyecto.titulo}' con resultado: {calificacion_final_externa}",
                    ip=get_client_ip(request)
                )
                exito = True

    return render(request, 'usuarios/evaluar_externo.html', {
        'proyecto': proyecto,
        'criterios': criterios,
        'error_msg': error_msg,
        'exito': exito,
    })


@login_required(login_url='login')
def qr_externo_view(request, proyecto_id):
    if request.user.rol != 'ADMIN' and not request.user.es_admin:
        return HttpResponse("Acceso denegado", status=403)
        
    proyecto = get_object_or_404(Proyecto, id=proyecto_id)
    url = request.build_absolute_uri(f"/proyectos/{proyecto.id}/evaluar-externo/")
    
    qr = qrcode.QRCode(version=1, box_size=10, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    
    response = HttpResponse(content_type="image/png")
    img.save(response, "PNG")
    return response


@login_required(login_url='login')
def qr_externo_lote_view(request):
    if request.user.rol != 'ADMIN' and not request.user.es_admin:
        return HttpResponse("Acceso denegado", status=403)
        
    proyectos = Proyecto.objects.all().exclude(estatus='rechazado').order_by('titulo')
    
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="qr_externos_lote.pdf"'
    
    doc = SimpleDocTemplate(
        response, pagesize=letter,
        rightMargin=36, leftMargin=36,
        topMargin=36, bottomMargin=36
    )
    story = []
    
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'TitleStyle',
        parent=styles['Heading1'],
        fontSize=18,
        leading=22,
        alignment=1,
        spaceAfter=15
    )
    label_style = ParagraphStyle(
        'LabelStyle',
        parent=styles['Normal'],
        fontSize=8,
        leading=10,
        alignment=1
    )
    
    story.append(Paragraph("Códigos QR de Evaluación Externa - Proyectos", title_style))
    story.append(Spacer(1, 10))
    
    data = []
    row = []
    
    for proyecto in proyectos:
        url = request.build_absolute_uri(f"/proyectos/{proyecto.id}/evaluar-externo/")
        
        qr = qrcode.QRCode(version=1, box_size=3, border=2)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        
        buf = BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        
        rl_img = RLImage(buf, width=110, height=110)
        
        carrera_name = proyecto.carrera.clave if proyecto.carrera else "Sin carrera"
        label_text = f"<b>{proyecto.titulo}</b><br/>Carrera: {carrera_name}<br/>Código: {proyecto.codigo}"
        label_p = Paragraph(label_text, label_style)
        
        cell_table = Table([[rl_img], [label_p]], colWidths=[160])
        cell_table.setStyle(TableStyle([
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2),
            ('TOPPADDING', (0,0), (-1,-1), 2),
        ]))
        
        row.append(cell_table)
        
        if len(row) == 3:
            data.append(row)
            row = []
            
    if row:
        while len(row) < 3:
            row.append("")
        data.append(row)
        
    if data:
        t = Table(data, colWidths=[180, 180, 180])
        t.setStyle(TableStyle([
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('GRID', (0,0), (-1,-1), 0.5, colors.lightgrey),
            ('TOPPADDING', (0,0), (-1,-1), 8),
            ('BOTTOMPADDING', (0,0), (-1,-1), 8),
        ]))
        story.append(t)
    else:
        story.append(Paragraph("No hay proyectos registrados.", styles['Normal']))
        
    doc.build(story)
    return response


@login_required(login_url='login')
def admin_logs_view(request):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        messages.error(request, "No tienes permiso.")
        return redirect('index')

    tipo_filtro = request.GET.get('tipo', '').strip()
    logs = LogActividad.objects.all().select_related('usuario')

    if tipo_filtro:
        logs = logs.filter(tipo=tipo_filtro)

    from django.core.paginator import Paginator
    paginator = Paginator(logs, 50)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'usuarios/admin_logs.html', {
        'page_obj': page_obj,
        'tipo_filtro': tipo_filtro,
        'tipo_choices': LogActividad.TIPO_CHOICES,
    })


@login_required(login_url='login')
def solicitar_cambio_stand_view(request):
    from espacios.models import AsignacionStand
    if request.user.rol != 'ALUMNO':
        messages.error(request, "Solo los alumnos pueden solicitar cambios de stand.")
        return redirect('index')
        
    proyecto = Proyecto.objects.filter(creado_por=request.user).first()
    if not proyecto:
        messages.error(request, "No tienes un proyecto registrado.")
        return redirect('mi_proyecto')
        
    asignaciones = proyecto.asignaciones_stands.all()
    if not asignaciones.exists():
        messages.error(request, "Tu proyecto no tiene stands asignados.")
        return redirect('mi_proyecto')
        
    if request.method == 'POST':
        motivo = request.POST.get('motivo_cambio', '').strip()
        if not motivo:
            messages.error(request, "Debes proporcionar un motivo para el cambio.")
            return redirect('mi_proyecto')
            
        with transaction.atomic():
            for asignacion in asignaciones:
                asignacion.cambio_solicitado = True
                asignacion.motivo_cambio = motivo
                asignacion.cambio_autorizado = None
                asignacion.motivo_rechazo = ''
                asignacion.save(update_fields=['cambio_solicitado', 'motivo_cambio', 'cambio_autorizado', 'motivo_rechazo'])
                
        messages.success(request, "Tu solicitud de cambio de stand ha sido enviada con éxito.")
        
    return redirect('mi_proyecto')


@login_required(login_url='login')
def autorizar_mesas_view(request, pk):
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        messages.error(request, "No tienes permiso.")
        return redirect('index')
        
    proyecto = get_object_or_404(Proyecto, pk=pk)
    if request.method == 'POST':
        if proyecto.mesas_requeridas == 3:
            proyecto.mesas_autorizadas = True
            proyecto.save(update_fields=['mesas_autorizadas'])
            messages.success(request, f"Se autorizó la solicitud de 3 mesas para el proyecto '{proyecto.titulo}'.")
        else:
            messages.error(request, "Este proyecto no requiere autorización de mesas.")
            
    return redirect('panel_admin')


@login_required(login_url='login')
def procesar_cambio_stand_view(request, pk, action):
    from espacios.models import AsignacionStand
    if not request.user.es_admin and request.user.rol != 'ADMIN':
        messages.error(request, "No tienes permiso.")
        return redirect('index')
        
    asignacion = get_object_or_404(AsignacionStand, pk=pk)
    
    if request.method == 'POST':
        if action == 'aprobar':
            proyecto = asignacion.proyecto
            with transaction.atomic():
                proyecto.asignaciones_stands.all().delete()
            messages.success(request, f"Se ha liberado el stand del proyecto '{proyecto.titulo}'.")
        elif action == 'rechazar':
            motivo_rechazo = request.POST.get('motivo_rechazo', '').strip()
            if not motivo_rechazo:
                messages.error(request, "Debes proporcionar un motivo de rechazo.")
                return redirect('panel_admin')
                
            proyecto = asignacion.proyecto
            with transaction.atomic():
                for asig in proyecto.asignaciones_stands.all():
                    asig.cambio_solicitado = True
                    asig.cambio_autorizado = False
                    asig.motivo_rechazo = motivo_rechazo
                    asig.save(update_fields=['cambio_solicitado', 'cambio_autorizado', 'motivo_rechazo'])
            messages.info(request, f"Se rechazó la solicitud de cambio para el proyecto '{proyecto.titulo}'.")
            
    return redirect('panel_admin')


def contacto_view(request):
    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        correo = request.POST.get('correo', '').strip()
        asunto = request.POST.get('asunto', '').strip()
        mensaje = request.POST.get('mensaje', '').strip()
        if nombre and correo and mensaje:
            try:
                send_mail(
                    subject=f'[ConEvent] Contacto: {asunto}',
                    message=f'De: {nombre} <{correo}>\n\n{mensaje}',
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=['equipo.soporte.oasis@gmail.com'],
                    fail_silently=True,
                )
                return JsonResponse({'ok': True})
            except Exception:
                return JsonResponse({'ok': False, 'error': 'Error al enviar'})
        return JsonResponse({'ok': False, 'error': 'Campos incompletos'})
    return JsonResponse({'ok': False, 'error': 'Método no permitido'})


@login_required(login_url='login')
def lista_equipos_admin_view(request):
    """Vista detallada de todos los equipos/proyectos registrados en el evento activo para el Administrador."""
    if request.user.rol != 'ADMIN' and not request.user.is_staff:
        messages.error(request, "Acceso denegado. Solo administradores.")
        return redirect('index')

    evento = get_evento_activo(request)
    if not evento:
        return redirect('eventos_portal')

    q = request.GET.get('q', '').strip()
    carrera_id = request.GET.get('carrera', '').strip()
    grupo_filtro = request.GET.get('grupo', '').strip()

    proyectos_qs = Proyecto.objects.filter(evento=evento).select_related(
        'carrera', 'creado_por'
    ).prefetch_related(
        'miembros', 'evaluadores', 'evaluaciones', 'evaluaciones_externas', 'asignaciones_stands__stand'
    ).order_by('carrera__clave', 'grupo', 'titulo')

    if q:
        proyectos_qs = proyectos_qs.filter(
            Q(titulo__icontains=q) |
            Q(codigo__icontains=q) |
            Q(grupo__icontains=q) |
            Q(miembros__nombre_completo__icontains=q) |
            Q(miembros__matricula__icontains=q)
        ).distinct()

    if carrera_id:
        proyectos_qs = proyectos_qs.filter(carrera_id=carrera_id)

    if grupo_filtro:
        proyectos_qs = proyectos_qs.filter(grupo__icontains=grupo_filtro)

    mapa_cualitativo = {'AU': 10.0, 'DE': 9.0, 'SA': 8.0, 'NA': 6.0}
    proyectos = list(proyectos_qs)
    for proy in proyectos:
        evals_ext = list(proy.evaluaciones_externas.all())
        proy.num_externas = len(evals_ext)
        valores = []
        for ev in evals_ext:
            val = getattr(ev, 'puntaje', None)
            if val is not None:
                try:
                    valores.append(float(val))
                    continue
                except (ValueError, TypeError):
                    pass
            cal = str(getattr(ev, 'calificacion', '') or '').strip().upper()
            if cal in mapa_cualitativo:
                valores.append(mapa_cualitativo[cal])
            elif cal:
                try:
                    valores.append(float(cal))
                except (ValueError, TypeError):
                    pass
        proy.promedio_externa = (sum(valores) / len(valores)) if valores else None

    carreras = Carrera.objects.all().order_by('nombre')

    return render(request, 'usuarios/equipos_registrados.html', {
        'evento_activo': evento,
        'proyectos': proyectos,
        'carreras': carreras,
        'q': q,
        'carrera_id': carrera_id,
        'grupo_filtro': grupo_filtro,
    })
