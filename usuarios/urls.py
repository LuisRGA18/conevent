from django.urls import path
from . import views

urlpatterns = [
    # ── Autenticación ──────────────────────────
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('registro/', views.registro_view, name='registro'),
    path('verificar-2fa/', views.verificar_2fa_view, name='verificar_2fa'),
    path('activar-cuenta/', views.activar_cuenta_view, name='activar_cuenta'),

    # ── Eventos Académicos (Multi-Evento RF-10) ──
    path('eventos/', views.eventos_portal_view, name='eventos_portal'),
    path('eventos/seleccionar/<int:evento_id>/', views.seleccionar_evento_view, name='seleccionar_evento'),
    path('eventos/unirse/<int:evento_id>/', views.unirse_evento_view, name='unirse_evento'),
    path('eventos/crear/', views.crear_evento_view, name='crear_evento'),
    path('eventos/<int:evento_id>/publicar/', views.cambiar_estatus_evento_view, name='publicar_evento'),
    path('eventos/publicar/<int:evento_id>/', views.cambiar_estatus_evento_view, name='publicar_evento_legacy'),

    # ── Alumno ─────────────────────────────────
    path('mi-proyecto/', views.panel_alumno_view, name='mi_proyecto'),
    path('mi-proyecto/<int:pk>/editar/', views.editar_proyecto_view, name='editar_proyecto'),
    path('proyecto/registrar/', views.registrar_proyecto_view, name='registrar_proyecto'),
    path('proyecto/eliminar/<int:pk>/', views.eliminar_proyecto_view, name='eliminar_proyecto'),
    # 🟢 NUEVA RUTA AGREGADA:
    path('mis-calificaciones/', views.ver_calificacion_view, name='ver_calificacion'),
    path('mi-proyecto/solicitar-cambio-stand/', views.solicitar_cambio_stand_view, name='solicitar_cambio_stand'),

    # ── Evaluador ──────────────────────────────
    path('mis-evaluaciones/', views.proyectos_asignados_view, name='proyectos_asignados'),
    path('mis-evaluaciones/<int:pk>/evaluar/', views.evaluar_proyecto_view, name='evaluar_proyecto'),

    # ── Administrador ──────────────────────────
    path('panel-admin/', views.panel_admin_view, name='panel_admin'),
    path('equipos-registrados/', views.lista_equipos_admin_view, name='equipos_registrados'),
    path('panel-admin/criterios/', views.gestionar_criterios_view, name='gestionar_criterios'),
    path('panel-admin/estatus/<int:pk>/', views.cambiar_estatus_proyecto_view, name='cambiar_estatus_proyecto'),
    path('panel-admin/asignar/<int:pk>/', views.asignar_evaluador_view, name='asignar_evaluador'),
    path('panel-admin/desasignar/<int:pk>/', views.desasignar_evaluador_view, name='desasignar_evaluador'),
    path('panel-admin/comentario/<int:pk>/', views.guardar_comentario_admin_view, name='guardar_comentario_admin'),
    path('panel-admin/autorizar-mesas/<int:pk>/', views.autorizar_mesas_view, name='autorizar_mesas'),
    path('panel-admin/procesar-cambio-stand/<int:pk>/<str:action>/', views.procesar_cambio_stand_view, name='procesar_cambio_stand'),
    path('panel-admin/eliminar-proyecto/<int:pk>/', views.eliminar_proyecto_admin_view, name='eliminar_proyecto_admin'),
    path('admin-logs/', views.admin_logs_view, name='admin_logs'),
]