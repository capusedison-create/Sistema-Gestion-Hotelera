from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from .models import Habitacion, Pago, Reserva


CERO = Decimal("0.00")


@dataclass(frozen=True)
class Estancia:
    habitaciones: tuple[Habitacion, ...]
    fecha_entrada: date
    fecha_salida: date
    personas: int

    @property
    def tarifa_noche_acordada(self):
        return sum((habitacion.tipo.tarifa_base for habitacion in self.habitaciones), CERO)

    @property
    def capacidad(self):
        return sum(habitacion.tipo.capacidad for habitacion in self.habitaciones)

    def total(self):
        return self.tarifa_noche_acordada * (self.fecha_salida - self.fecha_entrada).days

    @property
    def consulta(self):
        return urlencode({
            "entrada": self.fecha_entrada, "salida": self.fecha_salida, "personas": self.personas,
            "habitacion": [habitacion.pk for habitacion in self.habitaciones],
        }, doseq=True)

    def componentes(self):
        pendientes = self.personas
        for restantes, habitacion in zip(range(len(self.habitaciones) - 1, -1, -1), self.habitaciones):
            ocupantes = min(habitacion.tipo.capacidad, pendientes - restantes)
            yield Reserva(
                habitacion=habitacion, fecha_entrada=self.fecha_entrada, fecha_salida=self.fecha_salida,
                personas=ocupantes, tarifa_noche_acordada=habitacion.tipo.tarifa_base,
            )
            pendientes -= ocupantes


def sugerir_estancias(habitaciones, entrada, salida, personas, limite=3):
    por_tipo = defaultdict(list)
    for habitacion in habitaciones:
        if habitacion.tipo.capacidad > 0 and habitacion.tipo.tarifa_base > 0:
            por_tipo[habitacion.tipo_id].append(habitacion)
    if sum(len(lote) * lote[0].tipo.capacidad for lote in por_tipo.values()) < personas:
        return []

    def ordenar(opcion):
        return (
            len(opcion), sum(h.tipo.tarifa_base for h in opcion),
            sum(h.tipo.capacidad for h in opcion), tuple(h.pk for h in opcion),
        )

    # Conserva las mejores opciones para cada capacidad acumulada.
    # Las habitaciones del mismo tipo se eligen por número para evitar ofertas repetidas.
    estados = {0: [()]}
    for lote in por_tipo.values():
        siguientes = {capacidad: opciones.copy() for capacidad, opciones in estados.items()}
        cupo = lote[0].tipo.capacidad
        for capacidad, opciones in estados.items():
            pendientes = personas - capacidad
            maximo = min(len(lote), (pendientes + cupo - 1) // cupo)
            for cantidad in range(1, maximo + 1):
                cupo_total = capacidad + cantidad * cupo
                objetivo = min(personas, cupo_total)
                adicionales = tuple(lote[:cantidad])
                for opcion in opciones:
                    seleccion = opcion + adicionales
                    if cupo_total - min(h.tipo.capacidad for h in seleccion) < personas:
                        siguientes.setdefault(objetivo, []).append(seleccion)
        estados = {capacidad: sorted(opciones, key=ordenar)[:limite] for capacidad, opciones in siguientes.items()}
    return [
        Estancia(opcion, entrada, salida, personas)
        for opcion in estados.get(personas, []) if len(opcion) > 1
    ]


def componentes_con_importes(reserva, bloquear=False):
    consulta = reserva.componentes().select_related("habitacion__tipo")
    if bloquear:
        return list(consulta.select_for_update())
    return list(consulta.annotate(importe_pagado=Sum("pagos__monto")))


def estado_de_orden(componentes):
    primera = componentes[0]
    if all(parte.estado == primera.estado for parte in componentes):
        return primera.estado, primera.get_estado_display()
    return "mixta", "Ver estado de cada habitación"


def minimo_del_abono(componentes):
    return sum((
        reserva.tarifa_noche_acordada
        for reserva in componentes if reserva.estado in ("pendiente", "revision")
    ), CERO)


@transaction.atomic
def registrar_pago_conjunto(principal, monto, metodo, usuario, *, simulado=False, clave=None):
    componentes = componentes_con_importes(principal, bloquear=True)
    if len(componentes) < 2:
        raise ValidationError("Selecciona una reserva conjunta.")

    if clave:
        previo = Pago.objects.select_related("reserva").filter(clave_operacion=clave).first()
        if previo:
            if previo.reserva.orden_id != principal.orden_id:
                raise ValidationError("Vuelve a abrir el formulario para registrar este pago.")
            return

    pendientes = [reserva for reserva in componentes if reserva.estado in ("pendiente", "revision")]
    if pendientes and len(pendientes) != len(componentes):
        raise ValidationError("El apartado conjunto ya no está vigente para todas las habitaciones.")
    activas = [reserva for reserva in componentes if reserva.estado not in Reserva.LIBRES]
    saldos = {reserva.pk: reserva.saldo() for reserva in activas}
    minimo = minimo_del_abono(pendientes)
    if monto <= CERO:
        raise ValidationError("El pago debe ser mayor que cero.")
    if monto < minimo:
        raise ValidationError(f"El abono debe cubrir la primera noche de todas las habitaciones (USD {minimo:.2f}).")
    if monto > sum(saldos.values(), CERO):
        raise ValidationError("El importe supera el saldo pendiente de la reserva conjunta.")

    extra = monto - minimo
    for reserva in activas:
        parte_minima = reserva.tarifa_noche_acordada if pendientes else CERO
        adicional = min(extra, saldos[reserva.pk] - parte_minima)
        parte = parte_minima + adicional
        extra -= adicional
        if parte:
            Pago(
                reserva=reserva, monto=parte, metodo=metodo, simulado=simulado, clave_operacion=clave,
            ).save(usuario=usuario, reparto_conjunto=True)
            clave = None
