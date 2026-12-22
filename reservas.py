"""Ejemplo R02 y R03. Los datos se mantienen durante la ejecución."""
from datetime import date
from threading import Lock


class Hotel:
    def __init__(self):
        self.habitaciones = [101, 102]
        self.huespedes = {"H01", "H02"}
        self.reservas = []
        self.bloqueo = Lock()

    def disponibles(self, entrada, salida):
        if salida <= entrada:
            raise ValueError("La salida debe ser posterior a la entrada")
        # Se puede volver a reservar el día en que sale el huésped anterior.
        ocupadas = set()
        for reserva in self.reservas:
            if entrada < reserva["salida"] and salida > reserva["entrada"]:
                ocupadas.add(reserva["habitacion"])
        return [h for h in self.habitaciones if h not in ocupadas]

    def reservar(self, huesped, habitacion, entrada, salida):
        if huesped not in self.huespedes:
            raise ValueError("Huésped sin registrar")
        with self.bloqueo:
            if habitacion not in self.disponibles(entrada, salida):
                raise ValueError("Habitación no disponible")
            reserva = dict(codigo=len(self.reservas) + 1, huesped=huesped,
                           habitacion=habitacion, entrada=entrada, salida=salida,
                           estado="Confirmada")
            self.reservas.append(reserva)
            return reserva.copy()


if __name__ == "__main__":
    hotel = Hotel()
    inicio, fin = date(2026, 12, 22), date(2026, 12, 24)
    print("Habitaciones libres:", hotel.disponibles(inicio, fin))
    reserva = hotel.reservar("H01", 101, inicio, fin)
    print("Reserva de la habitación 101:", reserva["estado"])
    print("Ahora quedan libres:", hotel.disponibles(inicio, fin))
