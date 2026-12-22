from decimal import Decimal
from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, Max, OuterRef, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .compra import reservas_del_cliente
from .conjuntas import componentes_con_importes, estado_de_orden, sugerir_estancias
from .forms import (
    AccesoForm, DisponibilidadForm, FiltroReservasForm, PerfilForm, RegistroClienteForm,
)
from .models import Habitacion, Huesped, InformacionHotel, Pago, Reserva, TipoHabitacion


BANDEJAS_RECEPCION = ("llegadas", "salidas", "transferencias")


def reservas_para_gestion():
    return Reserva.objects.select_related("huesped", "habitacion").annotate(
        importe_pagado=Sum("pagos__monto"),
        tiene_adicionales=Exists(Reserva.objects.filter(reserva_principal_id=OuterRef("pk"))),
    )


def solo_personal(permiso=None):
    def decorar(vista):
        @never_cache
        @login_required
        @wraps(vista)
        def protegida(request, *args, **kwargs):
            if not request.user.is_staff:
                raise PermissionDenied
            if permiso and not request.user.has_perm(permiso):
                raise PermissionDenied
            return vista(request, *args, **kwargs)
        return protegida
    return decorar


class AccesoView(LoginView):
    template_name = "hotel/acceso.html"
    authentication_form = AccesoForm


def inicio(request):
    informacion = InformacionHotel.actual()
    tipos_habilitados = Habitacion.objects.filter(
        condicion_operativa="habilitada",
    ).values("tipo_id")
    tipos = list(TipoHabitacion.objects.filter(
        pk__in=tipos_habilitados,
    ).order_by("tarifa_base", "nombre"))
    capacidad_maxima = max((tipo.capacidad for tipo in tipos), default=None)
    return render(request, "hotel/inicio.html", {
        "form": DisponibilidadForm(informacion=informacion, capacidad_maxima=capacidad_maxima),
        "tipos": tipos,
        "informacion": informacion,
    })


@require_http_methods(["GET", "POST"])
@never_cache
def registro(request):
    if request.user.is_authenticated:
        return redirect("hotel:destino")
    form = RegistroClienteForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid() and form.crear_cliente():
        return redirect("hotel:registro_listo")
    return render(request, "hotel/registro.html", {"form": form})


@never_cache
@login_required
def destino(request):
    if request.user.is_staff:
        return redirect("hotel:gestion")
    return redirect("hotel:mi_cuenta")


@never_cache
@login_required
def mi_cuenta(request):
    Reserva.caducar()
    if request.user.is_staff:
        return redirect("hotel:gestion")
    reservas = reservas_para_gestion().filter(
        huesped__usuario=request.user, reserva_principal__isnull=True,
    ).order_by("-fecha_entrada", "-id")
    for reserva in reservas:
        partes = componentes_con_importes(reserva) if reserva.es_conjunta else [reserva]
        reserva.numero_habitaciones = len(partes)
        reserva.estado_orden, reserva.etiqueta_orden = estado_de_orden(partes)
        reserva.saldo_orden = sum((parte.saldo() for parte in partes), Decimal("0.00"))
    return render(request, "hotel/mi_cuenta.html", {"reservas": reservas})


@solo_personal()
@require_safe
def gestion(request):
    ahora = timezone.now()
    hoy = timezone.localdate(ahora, Reserva.ZONA)
    contexto = {"hoy": hoy}
    if request.user.has_perm("hotel.view_reserva"):
        Reserva.caducar(ahora)
        base = reservas_para_gestion()
        bandejas = {
            "llegadas": base.filter(estado="confirmada", fecha_entrada=hoy).order_by("id"),
            "salidas": base.filter(estado="alojada", fecha_salida__lte=hoy).order_by("fecha_salida", "id"),
            "transferencias": base.filter(estado="revision", reserva_principal__isnull=True).order_by("revision_hasta", "id"),
        }
        bandeja = request.GET.get("bandeja")
        if bandeja not in BANDEJAS_RECEPCION:
            bandeja = "llegadas"
        contexto.update(
            reservas=list(bandejas[bandeja]),
            bandeja=bandeja,
            llegadas=bandejas["llegadas"].count(),
            salidas=bandejas["salidas"].count(),
            transferencias=bandejas["transferencias"].count(),
        )
    return render(request, "hotel/gestion.html", contexto)


@solo_personal("hotel.view_habitacion")
def lista_habitaciones(request):
    habitaciones = Habitacion.objects.select_related("tipo").order_by("numero")
    return render(
        request,
        "hotel/habitaciones.html",
        {"habitaciones": habitaciones},
    )


@solo_personal("hotel.view_huesped")
def lista_huespedes(request):
    huespedes = Huesped.objects.order_by("apellidos", "nombres")
    return render(
        request,
        "hotel/huespedes.html",
        {"huespedes": huespedes},
    )


@solo_personal("hotel.view_reserva")
def lista_reservas(request):
    Reserva.caducar()
    reservas = reservas_para_gestion().order_by("-fecha_entrada", "-id")
    filtro = FiltroReservasForm(request.GET or None)
    if filtro.is_valid():
        reservas = filtro.aplicar(reservas)
    elif filtro.is_bound:
        reservas = reservas.none()
    return render(request, "hotel/reservas.html", {"reservas": reservas, "filtro": filtro})


@require_http_methods(["GET"])
def disponibilidad(request):
    ahora = timezone.now()
    Reserva.caducar(ahora)
    informacion = InformacionHotel.actual()
    habilitadas = Habitacion.objects.filter(condicion_operativa="habilitada")
    capacidad_maxima = habilitadas.aggregate(maxima=Max("tipo__capacidad"))["maxima"]
    form = DisponibilidadForm(
        request.GET or None, informacion=informacion, capacidad_maxima=capacidad_maxima,
    )
    habitaciones = None
    combinaciones = []
    noches = None
    if form.is_valid():
        datos = form.cleaned_data
        noches = (datos["salida"] - datos["entrada"]).days
        ocupadas = Reserva.que_bloquean_habitaciones(
            datos["entrada"], datos["salida"], ahora, informacion,
        ).values("habitacion_id")
        libres = habilitadas.exclude(pk__in=ocupadas).select_related("tipo").order_by("numero")
        habitaciones = list(libres.filter(tipo__capacidad__gte=datos["personas"]))
        if not habitaciones:
            combinaciones = sugerir_estancias(libres, datos["entrada"], datos["salida"], datos["personas"])
    return render(request, "hotel/disponibilidad.html", {
        "form": form, "habitaciones": habitaciones, "combinaciones": combinaciones, "noches": noches,
        "capacidad_maxima": capacidad_maxima,
        "consulta": urlencode(form.cleaned_data) if habitaciones is not None else "",
    })



@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def perfil(request):
    if request.user.is_staff:
        return redirect("hotel:gestion")
    huesped = get_object_or_404(Huesped, usuario=request.user)
    form = PerfilForm(request.POST if request.method == "POST" else None, instance=huesped)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Cambios guardados.")
        return redirect("hotel:perfil")
    return render(request, "hotel/perfil.html", {"form": form})


class ContrasenaView(PasswordChangeView):
    template_name = "hotel/contrasena.html"
    success_url = reverse_lazy("hotel:perfil")

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        messages.success(self.request, "Contraseña actualizada.")
        return respuesta


@never_cache
@require_http_methods(["GET"])
def detalle_reserva(request, reserva_id):
    Reserva.caducar()
    reserva = get_object_or_404(
        reservas_del_cliente(request).select_related("habitacion__tipo"),
        pk=reserva_id,
    )
    if reserva.reserva_principal_id:
        return redirect("hotel:detalle_reserva", reserva.reserva_principal_id)
    partes = componentes_con_importes(reserva)
    pagos = Pago.objects.filter(reserva__in=partes).select_related("reserva__habitacion").order_by("-fecha", "-pk")
    estado, etiqueta = estado_de_orden(partes)
    return render(request, "hotel/detalle_reserva.html", {
        "reserva": reserva, "partes": partes, "es_conjunta": len(partes) > 1, "pagos": pagos,
        "estado": estado, "etiqueta": etiqueta,
        "personas": sum((parte.personas or 0 for parte in partes)),
        "total": sum(parte.total() for parte in partes),
        "pagado": sum(parte.pagado() for parte in partes),
        "saldo": sum(parte.saldo() for parte in partes),
        "abono_elegido": sum(parte.importe_inicial() for parte in partes),
        "puede_cancelar": all(parte.estado in ("pendiente", "confirmada") for parte in partes),
        "cargo_final": sum((parte.cargo_final or Decimal("0.00") for parte in partes)),
        "hay_cargo_final": any(parte.cargo_final is not None for parte in partes),
        "devuelto": sum(parte.devolucion() for parte in partes if parte.devuelto_el),
        "por_devolver": sum(parte.devolucion() for parte in partes if not parte.devuelto_el),
    })
