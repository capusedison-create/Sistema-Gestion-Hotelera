"""Disponibilidad y rechazo de cruces en SQLite temporal."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from hotel.models import Habitacion, Huesped, Reserva, TipoHabitacion

pytestmark = [pytest.mark.integration, pytest.mark.django_db]
ANTICIPACION = timedelta(days=12)
DURACION = timedelta(days=2)
TARIFA = Decimal("80.00")


@pytest.fixture
def solicitud():
    """Prepara una solicitud independiente en una habitación habilitada."""
    tipo = TipoHabitacion.objects.create(nombre="Doble", capacidad=2, tarifa_base=TARIFA)
    habitacion = Habitacion.objects.create(numero="101", tipo=tipo)
    titular = Huesped.objects.create(
        nombres="Ana", apellidos="López", documento="EC123", telefono="0999999999"
    )
    inicio = timezone.localdate(timezone=Reserva.ZONA) + ANTICIPACION
    return dict(habitacion=habitacion, huesped=titular, fecha_entrada=inicio,
                fecha_salida=inicio + DURACION, tarifa_noche_acordada=TARIFA)


def consultar(client, datos):
    """Consulta la vista real y devuelve los números ofrecidos."""
    fechas = {"entrada": datos["fecha_entrada"], "salida": datos["fecha_salida"],
              "personas": 1}
    respuesta = client.get(reverse("hotel:disponibilidad"), fechas)
    assert respuesta.status_code == 200
    return [h.numero for h in respuesta.context["habitaciones"]]


def test_excluir_reservada(client, solicitud):
    """R02. Una reserva activa retira la habitación de la consulta."""
    assert "101" in consultar(client, solicitud)
    Reserva.objects.create(**solicitud)
    assert "101" not in consultar(client, solicitud)


def test_reserva_superpuesta(solicitud):
    """R03. Rechaza un cruce parcial y conserva el registro inicial."""
    original = Reserva.objects.create(**solicitud)
    solicitud["fecha_entrada"] += timedelta(days=1)
    solicitud["fecha_salida"] += timedelta(days=1)

    with pytest.raises(ValidationError) as error:
        Reserva.objects.create(**solicitud)

    assert "ya tiene una reserva" in str(error.value.message_dict["habitacion"])
    assert list(Reserva.objects.values_list("pk", flat=True)) == [original.pk]
