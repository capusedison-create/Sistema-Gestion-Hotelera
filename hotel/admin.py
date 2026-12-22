from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from .auditoria import registrar_cambio_gestion
from .forms import UsuarioAltaForm, UsuarioEdicionForm
from .models import (
    TipoHabitacion,
    Habitacion,
    InformacionHotel,
    Huesped,
    Reserva,
    Pago,
)

class AuditoriaAdmin:
    def save_model(self, request, obj, form, change):
        if isinstance(obj, (Reserva, Pago)):
            obj.save(usuario=request.user)
        else:
            super().save_model(request, obj, form, change)
        registrar_cambio_gestion(form, obj, request.user, creado=not change)


@admin.register(TipoHabitacion, Habitacion)
class InventarioAdmin(AuditoriaAdmin, admin.ModelAdmin):
    pass


@admin.register(Huesped)
class HuespedAdmin(AuditoriaAdmin, admin.ModelAdmin):
    readonly_fields = ("usuario",)


Usuario = get_user_model()
admin.site.unregister(Usuario)


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    form = UsuarioEdicionForm
    add_form = UsuarioAltaForm


@admin.register(Reserva)
class ReservaAdmin(AuditoriaAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "huesped",
        "habitacion",
        "fecha_entrada",
        "fecha_salida",
        "estado",
        "tarifa_noche_acordada",
        "total",
        "pagado",
        "saldo",
    )
    readonly_fields = ("estado",)

    def get_readonly_fields(self, request, obj=None):
        if obj and (obj.vence or obj.entrada_real or obj.cargo_final is not None):
            return tuple(f.name for f in Reserva._meta.fields)
        return super().get_readonly_fields(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    list_filter = ("estado",)
    search_fields = (
        "huesped__nombres",
        "huesped__apellidos",
        "huesped__documento",
        "habitacion__numero",
    )
@admin.register(Pago)
class PagoAdmin(AuditoriaAdmin, admin.ModelAdmin):
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "reserva":
            kwargs["queryset"] = Reserva.objects.filter(
                reserva_principal__isnull=True, habitaciones_adicionales__isnull=True,
            )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    list_display = ("id", "reserva", "fecha", "monto", "metodo_mostrado")
    list_filter = ("metodo",)

    def has_change_permission(self, request, obj=None):
        if obj and obj.reserva.vence:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InformacionHotel)
class InformacionHotelAdmin(AuditoriaAdmin, admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
