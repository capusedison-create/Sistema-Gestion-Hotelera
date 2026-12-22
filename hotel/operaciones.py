from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .compra import reservas_del_cliente
from .models import MovimientoHotel, Reserva
from .views import BANDEJAS_RECEPCION


def registrar_entrada(reserva, ahora):
    hoy = timezone.localdate(ahora, Reserva.ZONA)
    if not reserva.fecha_entrada <= hoy < reserva.fecha_salida:
        raise ValidationError("Registra la entrada dentro de las fechas de la estancia.")
    llegada = reserva.llegaba_desde()
    if ahora < llegada:
        raise ValidationError(f"Puedes registrar la entrada desde las {llegada.astimezone(Reserva.ZONA):%H:%M}, hora de Cuenca.")
    if reserva.habitacion.condicion_operativa != "habilitada":
        raise ValidationError("La habitación está fuera de servicio. Revisa su condición antes de registrar la entrada.")
    if Reserva.objects.filter(habitacion=reserva.habitacion, estado="alojada").exclude(pk=reserva.pk).exists():
        raise ValidationError("Hay un huésped alojado en esta habitación. Registra su salida primero.")
    if reserva.saldo():
        raise ValidationError("Registra el saldo del alojamiento antes de la entrada.")
    reserva.estado = "alojada"
    reserva.entrada_real = ahora


@require_POST
@transaction.atomic
def operar(request, pk):
    personal = request.user.is_staff
    if personal and not request.user.has_perm("hotel.change_reserva"):
        raise PermissionDenied
    reservas = Reserva.objects.all() if personal else reservas_del_cliente(request)
    ahora = timezone.now()
    Reserva.caducar(ahora)
    reserva = get_object_or_404(reservas.select_for_update().select_related("habitacion"), pk=pk)
    accion = request.POST.get("accion")
    componentes = [reserva]
    if accion in ("informar", "rechazar", "cancelar") and reserva.es_conjunta:
        componentes = list(reserva.componentes().select_for_update().select_related("habitacion"))
        reserva = componentes[0]
    estados_anteriores = {parte.pk: parte.estado for parte in componentes}
    anterior = reserva.estado
    detalle = ""
    try:
        if accion == "informar" and not personal and all(
            parte.estado == "pendiente" and parte.vence for parte in componentes
        ):
            referencia = request.POST.get("referencia", "").strip()
            if not 4 <= len(referencia) <= 90:
                raise ValidationError("Indica la referencia de la operación (4 a 90 caracteres).")
            if Reserva.objects.exclude(pk=reserva.pk).filter(referencia__iexact=referencia).exists():
                raise ValidationError("Esa referencia ya fue informada. Revisa el número con recepción.")
            reserva.referencia = referencia
            limite = min(reserva.llegaba_desde(), ahora + Reserva.PLAZO_REVISION)
            for parte in componentes:
                parte.revision_hasta = limite
                parte.estado = "revision"
            evento = "transferencia_informada"
            detalle = f"Plazo de verificación hasta el {reserva.revision_hasta.astimezone(Reserva.ZONA):%d/%m/%Y a las %H:%M}."
        elif accion == "rechazar" and personal and all(parte.estado == "revision" for parte in componentes):
            if not request.user.has_perm("hotel.add_pago"):
                raise PermissionDenied
            for parte in componentes:
                parte.referencia = ""
                parte.revision_hasta = None
                parte.estado = "pendiente" if parte.vence and ahora < parte.vence else "vencida"
                if parte.estado == "vencida":
                    parte.cargo_final = Decimal("0.00")
            evento = "transferencia_rechazada"
        elif accion == "cancelar" and all(parte.estado in ("pendiente", "confirmada") for parte in componentes):
            anticipada = reserva.llegaba_desde() - ahora >= timedelta(hours=48)
            for parte in componentes:
                parte.cargo_final = Decimal("0.00") if anticipada else min(parte.pagado(), parte.tarifa_noche_acordada)
                parte.estado = "cancelada"
            evento = "reserva_cancelada"
        elif accion == "ausente" and personal and anterior == "confirmada":
            if timezone.localdate(ahora, Reserva.ZONA) <= reserva.fecha_entrada:
                raise ValidationError("Podrás marcar la inasistencia a partir del día siguiente a la llegada.")
            reserva.cargo_final = min(reserva.pagado(), reserva.tarifa_noche_acordada)
            reserva.estado = "ausente"
            evento = "ausencia"
            detalle = f"Importe retenido · USD {reserva.cargo_final:.2f}"
        elif accion == "entrada" and personal and anterior == "confirmada":
            registrar_entrada(reserva, ahora)
            evento = "entrada"
            detalle = str(reserva.habitacion)
        elif accion == "salida" and personal and anterior == "alojada":
            if reserva.saldo():
                raise ValidationError("Registra el saldo del alojamiento antes de la salida.")
            reserva.estado = "finalizada"
            reserva.salida_real = ahora
            evento = "salida"
            detalle = str(reserva.habitacion)
        elif accion == "devolver" and personal and not reserva.devuelto_el:
            if not request.user.has_perm("hotel.add_pago"):
                raise PermissionDenied
            importe = reserva.devolucion()
            if not importe:
                raise ValidationError("Esta reserva no tiene una devolución pendiente.")
            reserva.devuelto_el = ahora
            evento = "devolucion"
            detalle = f"USD {importe:.2f}"
        elif anterior == "vencida" and accion == "informar":
            raise ValidationError("El plazo terminó y la habitación se liberó. Si ya transferiste, comunícate con recepción.")
        else:
            raise ValidationError("Esta operación ya no está disponible para la reserva.")

        for parte in componentes:
            parte.save(update_fields=[
                "estado", "referencia", "revision_hasta", "cargo_final",
                "devuelto_el", "entrada_real", "salida_real",
            ])
            previo = estados_anteriores[parte.pk]
            MovimientoHotel.registrar(
                evento, usuario=request.user, reserva=parte,
                detalle=f"Importe retenido · USD {parte.cargo_final:.2f}" if evento == "reserva_cancelada" else detalle,
                estado_anterior=previo if previo != parte.estado else "",
            )
        messages.success(request, dict(MovimientoHotel.ACCIONES)[evento] + ".")
    except ValidationError as error:
        messages.error(request, error.messages[0])

    if personal:
        if request.user.has_perm("hotel.view_reserva"):
            bandeja = request.POST.get("bandeja")
            if bandeja in BANDEJAS_RECEPCION:
                return redirect(reverse("hotel:gestion", query={"bandeja": bandeja}))
            return redirect("hotel:lista_reservas")
        return redirect("hotel:gestion")
    return redirect("hotel:detalle_reserva", reserva.orden_id)
