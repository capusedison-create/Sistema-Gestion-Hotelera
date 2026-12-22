from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django import forms
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_safe

from .models import Habitacion, MovimientoHotel, Pago, Reserva
from .views import solo_personal


CERO = Decimal("0.00")


class RangoReporteForm(forms.Form):
    desde = forms.DateField(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    hasta = forms.DateField(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def clean(self):
        datos = super().clean()
        desde, hasta = datos.get("desde"), datos.get("hasta")
        if desde and hasta:
            dias = (hasta - desde).days + 1
            if dias < 1:
                self.add_error("hasta", "Elige una fecha igual o posterior al inicio del reporte.")
            elif dias > 366:
                self.add_error("hasta", "Elige un rango de hasta 366 días.")
            elif hasta == date.max:
                self.add_error("hasta", "Elige una fecha dentro de un año de operación del hotel.")
        return datos


class FiltroHistorialForm(forms.Form):
    fecha = forms.DateField(label="Fecha", required=False, widget=forms.DateInput(
        format="%Y-%m-%d", attrs={"type": "date"},
    ))
    reserva = forms.IntegerField(label="Número de reserva", required=False, min_value=1, max_value=2**63-1)
    accion = forms.ChoiceField(
        label="Movimiento", required=False, choices=[("", "Todos"), *MovimientoHotel.ACCIONES],
    )


def inicio_del_dia(dia):
    return datetime.combine(dia, time.min, Reserva.ZONA)


def porcentaje(ocupadas, capacidad):
    return Decimal(ocupadas * 100) / capacidad if capacidad else None


@solo_personal("hotel.view_reserva")
@require_safe
def reporte(request):
    if not request.user.has_perm("hotel.view_pago"):
        raise PermissionDenied
    hoy = timezone.localdate(timezone=Reserva.ZONA)
    parametros = request.GET or {"desde": hoy - timedelta(days=6), "hasta": hoy + timedelta(days=6)}
    form = RangoReporteForm(parametros)
    filas = resumen = None
    if form.is_valid():
        desde, hasta = form.cleaned_data["desde"], form.cleaned_data["hasta"]
        fin = hasta + timedelta(days=1)
        capacidad = Habitacion.objects.filter(condicion_operativa="habilitada").count()
        ocupadas_por_noche = defaultdict(set)
        estancias = Reserva.objects.filter(
            estado__in=Reserva.ESTADOS_OCUPACION, habitacion__condicion_operativa="habilitada",
            fecha_entrada__lt=fin, fecha_salida__gt=desde,
        ).values_list("habitacion_id", "fecha_entrada", "fecha_salida", "salida_real")
        for habitacion, entrada, salida, salida_real in estancias:
            if salida_real:
                salida = min(salida, timezone.localdate(salida_real, Reserva.ZONA))
            primera = max(entrada, desde)
            for numero in range((min(salida, fin) - primera).days):
                ocupadas_por_noche[primera + timedelta(days=numero)].add(habitacion)

        inicio_pago = inicio_del_dia(desde)
        fin_pago = inicio_del_dia(fin)
        pagos = Pago.objects.filter(fecha__gte=inicio_pago, fecha__lt=fin_pago).annotate(
            dia=TruncDate("fecha", tzinfo=Reserva.ZONA),
        ).values("dia").annotate(
            registrados=Sum("monto", filter=Q(simulado=False), default=CERO),
            simulados=Sum("monto", filter=Q(simulado=True), default=CERO),
        ).order_by()
        pagos_por_dia = {pago["dia"]: pago for pago in pagos}
        devoluciones_por_dia = defaultdict(lambda: CERO)
        devueltas = Reserva.objects.filter(
            devuelto_el__gte=inicio_pago, devuelto_el__lt=fin_pago,
        ).annotate(importe_pagado=Sum("pagos__monto"))
        for reserva in devueltas:
            devoluciones_por_dia[timezone.localdate(reserva.devuelto_el, Reserva.ZONA)] += reserva.devolucion()

        filas = []
        for numero in range((fin - desde).days):
            dia = desde + timedelta(days=numero)
            ocupadas = len(ocupadas_por_noche[dia])
            importes = pagos_por_dia.get(dia, {})
            filas.append({
                "dia": dia, "ocupadas": ocupadas, "capacidad": capacidad,
                "ocupacion": porcentaje(ocupadas, capacidad),
                "registrados": importes.get("registrados", CERO),
                "simulados": importes.get("simulados", CERO),
                "devoluciones": devoluciones_por_dia[dia],
            })
        noches = sum(fila["ocupadas"] for fila in filas)
        resumen = {
            "noches": noches, "ocupacion": porcentaje(noches, capacidad * len(filas)),
            "registrados": sum(fila["registrados"] for fila in filas),
            "simulados": sum(fila["simulados"] for fila in filas),
            "devoluciones": sum(fila["devoluciones"] for fila in filas),
        }
    return render(request, "hotel/reporte.html", {"form": form, "filas": filas, "resumen": resumen})


@solo_personal("hotel.view_movimientohotel")
@require_safe
def historial(request):
    Reserva.caducar()
    movimientos = MovimientoHotel.objects.select_related("usuario")
    form = FiltroHistorialForm(request.GET or None)
    if form.is_valid():
        datos = form.cleaned_data
        if datos["fecha"]:
            movimientos = movimientos.annotate(
                dia_local=TruncDate("fecha", tzinfo=Reserva.ZONA),
            ).filter(dia_local=datos["fecha"])
        if datos["reserva"]:
            movimientos = movimientos.filter(reserva_id=datos["reserva"])
        if datos["accion"]:
            movimientos = movimientos.filter(accion=datos["accion"])
    elif form.is_bound:
        movimientos = movimientos.none()
    pagina = Paginator(movimientos, 30).get_page(request.GET.get("page"))
    return render(request, "hotel/historial.html", {"form": form, "pagina": pagina})
