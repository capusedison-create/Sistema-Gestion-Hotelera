"""Aviso opcional de una solicitud pendiente. No envía correos por defecto."""


class AvisoReserva:
    """Prepara el mensaje y delega la entrega al proveedor recibido."""

    def __init__(self, correo):
        """Recibe un servicio con el método enviar."""
        self.correo = correo

    def notificar(self, reserva):
        """Devuelve el resultado de enviar el aviso al titular."""
        mensaje = f"Solicitud {reserva.pk} pendiente de pago."
        resultado = self.correo.enviar(reserva.huesped.correo, mensaje)
        return resultado
