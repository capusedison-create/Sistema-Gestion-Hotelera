"""Prueba sin conexión a un servidor de correo."""
from unittest.mock import Mock
from hotel.avisos import AvisoReserva
from hotel.models import Huesped, Reserva


def test_aviso_unico():
    """Comprueba destinatario, mensaje y respuesta del proveedor."""
    correo = Mock(spec=["enviar"])
    correo.enviar.return_value = "aceptado"
    titular = Huesped(correo="ana@example.com")
    reserva = Reserva(pk=7, huesped=titular)
    servicio = AvisoReserva(correo)

    resultado = servicio.notificar(reserva)

    assert resultado == "aceptado"
    correo.enviar.assert_called_once_with(
        "ana@example.com", "Solicitud 7 pendiente de pago."
    )
