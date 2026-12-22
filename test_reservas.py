import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from reservas import Hotel

A, B, C, D = [date(2026, 12, dia) for dia in (22, 23, 24, 25)]


class PruebasHotel(unittest.TestCase):
    def setUp(self):
        self.hotel = Hotel()

    def test_habitacion_libre(self):
        self.assertIn(101, self.hotel.disponibles(A, C))

    def test_excluir_reservada(self):
        self.hotel.reservar("H01", 101, A, C)
        self.assertEqual(self.hotel.disponibles(B, C), [102])

    def test_fechas_invalidas(self):
        with self.assertRaises(ValueError):
            self.hotel.disponibles(C, A)

    def test_crear_reserva(self):
        reserva = self.hotel.reservar("H01", 101, A, C)
        self.assertEqual(reserva["estado"], "Confirmada")
        self.assertEqual(len(self.hotel.reservas), 1)

    def test_disponibilidad_reserva(self):
        self.hotel.reservar("H01", 101, A, C)
        self.assertNotIn(101, self.hotel.disponibles(A, C))

    def test_reserva_superpuesta(self):
        self.hotel.reservar("H01", 101, A, C)
        with self.assertRaises(ValueError):
            self.hotel.reservar("H02", 101, B, D)
        self.assertEqual(len(self.hotel.reservas), 1)

    def test_misma_fecha(self):
        with self.assertRaises(ValueError):
            self.hotel.reservar("H01", 101, A, A)
        self.assertEqual(self.hotel.reservas, [])

    def test_reservas_consecutivas(self):
        self.hotel.reservar("H01", 101, A, C)
        self.hotel.reservar("H02", 101, C, D)
        self.assertEqual(len(self.hotel.reservas), 2)

    def test_dos_solicitudes(self):
        def intentar(huesped):
            try:
                self.hotel.reservar(huesped, 101, A, C)
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as grupo:
            resultados = list(grupo.map(intentar, ["H01", "H02"]))
        self.assertEqual(sum(resultados), 1)
        self.assertEqual(len(self.hotel.reservas), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
