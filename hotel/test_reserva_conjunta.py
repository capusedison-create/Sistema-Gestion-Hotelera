from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Habitacion, Pago, Reserva, TipoHabitacion


@override_settings(DEBUG=True)
class ReservaConjuntaTests(TestCase):
    def setUp(self):
        entrada = timezone.localdate(timezone=Reserva.ZONA) + timedelta(days=12)
        self.fechas = {"entrada": entrada.isoformat(),
            "salida": (entrada + timedelta(days=2)).isoformat(), "personas": 5}
        individual = TipoHabitacion.objects.create(nombre="Individual", capacidad=1, tarifa_base=80)
        doble = TipoHabitacion.objects.create(nombre="Doble", capacidad=2, tarifa_base=115)
        familiar = TipoHabitacion.objects.create(nombre="Suite familiar", capacidad=4, tarifa_base=150)
        self.individual = Habitacion.objects.create(numero="101", tipo=individual)
        self.doble = Habitacion.objects.create(numero="201", tipo=doble)
        self.suite = Habitacion.objects.create(numero="401", tipo=familiar)
        self.grupo = reverse("hotel:confirmar_grupo")
        self.busqueda = reverse("hotel:disponibilidad")

    def datos_compra(self, cliente, metodo="tarjeta_demo"):
        seleccion = {**self.fechas, "habitacion": [self.suite.pk, self.individual.pk]}
        compra = cliente.get(self.grupo, seleccion)
        self.assertContains(compra, "Suite familiar")
        self.assertContains(compra, "Individual")
        return {
            **seleccion, "solicitud": compra.context["pago"].initial["solicitud"],
            "nombres": "Gabriela", "apellidos": "Ortiz", "correo": "gabriela@example.com",
            "documento": "GRUPOTEST25", "telefono": "+1 202 555 0183",
            "opcion": "abono", "tarifa": "230.00", "acepto": "on",
            "metodo": metodo, "tarjeta_demo": "aprobada",
        }

    def test_busqueda_y_abono_de_cinco_personas_en_una_reserva(self):
        Habitacion.objects.create(numero="402", tipo=self.suite.tipo, condicion_operativa="mantenimiento")
        buscador = self.client.get(self.busqueda, self.fechas)
        self.assertContains(buscador, "Reservar juntas")
        combinaciones = buscador.context["combinaciones"]
        self.assertEqual(len(combinaciones), 2)
        self.assertEqual({h.numero for h in combinaciones[0].habitaciones}, {"101", "401"})
        self.assertEqual(combinaciones[0].total(), Decimal("460.00"))
        self.assertEqual({h.numero for h in combinaciones[1].habitaciones}, {"201", "401"})

        datos = self.datos_compra(self.client)
        compra = self.client.post(self.grupo, datos, follow=True)
        principal = Reserva.objects.get(solicitud_web=datos["solicitud"])
        partes = list(principal.componentes())
        self.assertEqual([(p.habitacion_id, p.personas, p.estado) for p in partes], [
            (self.suite.pk, 4, "confirmada"), (self.individual.pk, 1, "confirmada"),
        ])
        self.assertEqual(partes[0].vence, partes[1].vence)
        self.assertEqual(partes[0].huesped_id, partes[1].huesped_id)
        self.assertIsNotNone(partes[0].codigo_invitado)
        self.assertIsNone(partes[1].codigo_invitado)
        self.assertContains(compra, "Reserva conjunta")
        self.assertEqual(compra.context["pagado"], Decimal("230.00"))
        self.assertEqual(compra.context["saldo"], Decimal("230.00"))
        self.assertEqual(Pago.objects.count(), 2)
        self.assertEqual(self.client.post(self.grupo, datos).status_code, 302)
        self.assertEqual(Pago.objects.count(), 2)
        self.assertEqual(Reserva.objects.count(), 2)
        otro = Client()
        self.assertEqual(otro.get(reverse("hotel:detalle_reserva", args=[principal.pk])).status_code, 404)
        self.assertEqual(self.client.get(self.busqueda, self.fechas).context["combinaciones"], [])

        accion = reverse("hotel:operar", args=[principal.pk])
        cancelada = self.client.post(accion, {"accion": "cancelar"}, follow=True)
        self.assertContains(cancelada, "Cancelada")
        self.assertEqual(list(principal.componentes().values_list("estado", flat=True)),
            ["cancelada", "cancelada"])
        self.assertEqual(cancelada.context["por_devolver"], Decimal("230.00"))
        self.assertTrue(self.client.get(self.busqueda, self.fechas).context["combinaciones"])

    def test_confirma_todas_o_ninguna_si_una_habitacion_se_ocupa(self):
        datos = self.datos_compra(self.client)
        cliente = Client()
        seleccion = {**self.fechas, "personas": 2}
        url = reverse("hotel:confirmar_reserva", args=[self.suite.pk])
        compra = cliente.get(url, seleccion)
        compra_ajena = {
            **datos, **seleccion, "solicitud": compra.context["pago"].initial["solicitud"], "tarifa": "150.00",
            "documento": "GRUPOTEST26", "correo": "secundaria@example.com", "metodo": "transferencia",
        }
        self.assertEqual(cliente.post(url, compra_ajena).status_code, 302)

        respuesta = self.client.post(self.grupo, datos)
        self.assertContains(respuesta, "Habitación 401")
        self.assertFalse(respuesta.context["disponible"])
        self.assertEqual(Reserva.objects.count(), 1)
        self.assertFalse(Pago.objects.exists())
        libres = self.client.get(self.busqueda, {**self.fechas, "personas": 1}).context["habitaciones"]
        self.assertIn(self.individual, libres)

    def test_recepcion_verifica_la_referencia_y_registra_un_importe_para_el_grupo(self):
        invitado = Client()
        datos = self.datos_compra(invitado, metodo="transferencia")
        self.assertEqual(invitado.post(self.grupo, datos).status_code, 302)
        principal = Reserva.objects.get(solicitud_web=datos["solicitud"])
        accion = reverse("hotel:operar", args=[principal.pk])
        referencia = "OLIVA-PRUEBA-230"
        respuesta = invitado.post(accion, {"accion": "informar", "referencia": referencia}, follow=True)
        self.assertContains(respuesta, "Pago en revisión")
        partes = list(principal.componentes())
        self.assertEqual([parte.estado for parte in partes], ["revision", "revision"])
        self.assertEqual(partes[0].referencia, referencia)
        self.assertEqual(partes[1].referencia, "")
        self.assertEqual(partes[0].revision_hasta, partes[1].revision_hasta)
        self.assertFalse(Pago.objects.exists())

        pago = reverse("hotel:pago_conjunto", args=[principal.pk])
        self.client.force_login(get_user_model().objects.create_superuser("recepcion-conjunta"))
        bandeja = self.client.get(reverse("hotel:gestion"), {"bandeja": "transferencias"})
        self.assertEqual(bandeja.context["transferencias"], 1)
        self.assertContains(bandeja, pago)
        self.assertContains(self.client.get(pago), referencia)
        cobro = {"metodo": "transferencia", "operacion": uuid4()}
        for monto in ("229.99", "460.01"):
            with self.subTest(monto=monto):
                self.assertEqual(self.client.post(pago, {**cobro, "monto": monto}).status_code, 200)
                self.assertFalse(Pago.objects.exists())

        self.individual.condicion_operativa = "mantenimiento"
        self.individual.save(update_fields=["condicion_operativa"])
        intento = self.client.post(pago, {**cobro, "monto": "230"})
        self.assertContains(intento, "La habitación está fuera de servicio")
        self.assertFalse(Pago.objects.exists())
        self.assertEqual(list(principal.componentes().values_list("estado", flat=True)),
            ["revision", "revision"])

        self.individual.condicion_operativa = "habilitada"
        self.individual.save(update_fields=["condicion_operativa"])
        self.assertEqual(self.client.post(pago, {**cobro, "monto": "230"}).status_code, 302)
        self.assertEqual(list(principal.componentes().values_list("estado", flat=True)),
            ["confirmada", "confirmada"])
        self.assertEqual(sum(p.monto for p in Pago.objects.all()), Decimal("230.00"))
        self.assertEqual(self.client.post(pago, {**cobro, "monto": "230"}).status_code, 302)
        self.assertEqual(Pago.objects.count(), 2)
