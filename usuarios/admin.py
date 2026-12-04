from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Usuario, Carrera, Proyecto, Integrante, Evaluacion

@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'rol', 'matricula_empleado', 'is_staff')
    list_filter = ('rol', 'is_staff', 'is_superuser', 'is_active')
    fieldsets = UserAdmin.fieldsets + (
        ('Información de ConEvent', {'fields': ('rol', 'matricula_empleado')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Información de ConEvent', {'fields': ('rol', 'matricula_empleado')}),
    )

@admin.register(Carrera)
class CarreraAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'clave')
    search_fields = ('nombre', 'clave')

class IntegranteInline(admin.TabularInline):
    model = Integrante
    extra = 1

@admin.register(Proyecto)
class ProyectoAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'titulo', 'creado_por', 'carrera', 'grupo', 'estatus', 'calificacion')
    list_filter = ('estatus', 'carrera', 'categoria')
    search_fields = ('titulo', 'descripcion', 'creado_por__username', 'creado_por__first_name')
    inlines = [IntegranteInline]
    raw_id_fields = ('creado_por',)
    filter_horizontal = ('evaluadores',)

@admin.register(Integrante)
class IntegranteAdmin(admin.ModelAdmin):
    list_display = ('nombre_completo', 'matricula', 'proyecto', 'correo', 'es_lider')
    list_filter = ('es_lider', 'proyecto__carrera')
    search_fields = ('nombre_completo', 'matricula', 'proyecto__titulo')

from .models import Usuario, Carrera, Proyecto, Integrante, Evaluacion, CriterioEvaluacion, DetalleEvaluacion, Evento, ParticipacionEvento, EvaluacionExterna

@admin.register(Evento)
class EventoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'estatus', 'recinto', 'clave_acceso', 'fecha_inicio', 'fecha_fin', 'creado_por')
    list_filter = ('estatus', 'recinto', 'fecha_inicio')
    search_fields = ('nombre', 'descripcion')

@admin.register(ParticipacionEvento)
class ParticipacionEventoAdmin(admin.ModelAdmin):
    list_display = ('usuario', 'evento', 'fecha_inscripcion')
    list_filter = ('evento',)
    search_fields = ('usuario__username', 'evento__nombre')

class DetalleEvaluacionInline(admin.TabularInline):
    model = DetalleEvaluacion
    extra = 0
    readonly_fields = ('calificacion_numerica',)

@admin.register(Evaluacion)
class EvaluacionAdmin(admin.ModelAdmin):
    list_display = ('proyecto', 'evaluador', 'calificacion', 'estatus_sugerido', 'fecha_evaluacion')
    list_filter = ('estatus_sugerido', 'fecha_evaluacion')
    search_fields = ('proyecto__titulo', 'evaluador__username')
    inlines = [DetalleEvaluacionInline]

@admin.register(CriterioEvaluacion)
class CriterioEvaluacionAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'evento', 'peso', 'activo')
    list_filter = ('evento', 'activo')
    search_fields = ('nombre', 'descripcion')

@admin.register(EvaluacionExterna)
class EvaluacionExternaAdmin(admin.ModelAdmin):
    list_display = ('proyecto', 'nombre_visitante', 'empresa_procedencia', 'calificacion', 'fecha_registro')
    list_filter = ('calificacion', 'proyecto__evento', 'fecha_registro')
    search_fields = ('nombre_visitante', 'empresa_procedencia', 'proyecto__titulo', 'proyecto__codigo', 'comentario')
