from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .models import Habitacion, Huesped, InformacionHotel, MovimientoHotel, Pago, Reserva, TipoHabitacion


class OperacionHotelTests(TestCase):
    def setUp(self):
        reloj = patch("django.utils.timezone.now")
        self.ahora = reloj.start()
        self.addCleanup(reloj.stop)
        self.base = datetime(2030, 5, 10, 9, tzinfo=Reserva.ZONA)
        self.ahora.return_value = self.base
        self.llegada = (self.base + timedelta(days=2)).date()
        self.tipo = TipoHabitacion.objects.create(nombre="Individual", capacidad=1, tarifa_base=80)
        self.habitacion = Habitacion.objects.create(numero="101", tipo=self.tipo)
        self.huesped = Huesped.objects.create(
            nombres="Ana", apellidos="Bravo", documento="PRUEBA2030", telefono="+1 202 555 0181",
        )
        self.personal = get_user_model().objects.create_superuser("recepcion-prueba")
        self.client.force_login(self.personal)

    def crear_reserva(self, entrada=None, noches=1, habitacion=None):
        entrada = entrada or self.llegada
        return Reserva.objects.create(
            fecha_entrada=entrada, fecha_salida=entrada + timedelta(days=noches),
            huesped=self.huesped, habitacion=habitacion or self.habitacion, tarifa_noche_acordada=80,
        )

    def pagar(self, reserva, monto="80.00", **opciones):
        metodo = opciones.pop("metodo", "efectivo")
        pago = Pago(reserva=reserva, metodo=metodo, monto=Decimal(monto), **opciones)
        pago.save(usuario=self.personal)
        reserva.refresh_from_db()
        return pago

    def operar(self, reserva, accion):
        respuesta = self.client.post(
            reverse("hotel:operar", args=[reserva.pk]), {"accion": accion}, follow=True,
        )
        reserva.refresh_from_db()
        return respuesta

    def mover_reloj(self, dia, hora, minutos=0):
        self.ahora.return_value = datetime.combine(dia, time(hora, minutos), Reserva.ZONA)

    def test_entrada_respeta_horario_condicion_y_saldo(self):
        reserva = self.crear_reserva(noches=2)
        self.pagar(reserva)
        self.mover_reloj(self.llegada, 14, 59)
        self.assertContains(self.operar(reserva, "entrada"), "desde las 15:00")
        self.assertIsNone(reserva.entrada_real)
        self.assertEqual(reserva.estado, "confirmada")

        self.mover_reloj(self.llegada, 15)
        Habitacion.objects.filter(pk=self.habitacion.pk).update(condicion_operativa="mantenimiento")
        self.assertContains(self.operar(reserva, "entrada"), "fuera de servicio")
        self.assertEqual(reserva.estado, "confirmada")
        Habitacion.objects.filter(pk=self.habitacion.pk).update(condicion_operativa="habilitada")
        self.assertContains(self.operar(reserva, "entrada"), "Registra el saldo")
        self.pagar(reserva)
        self.assertContains(self.operar(reserva, "entrada"), "Entrada registrada")
        self.assertEqual(reserva.estado, "alojada")
        self.assertEqual(reserva.entrada_real, self.ahora.return_value)
        self.operar(reserva, "entrada")
        eventos = reserva.historial.filter(accion="entrada")
        self.assertEqual(eventos.count(), 1)
        self.assertEqual(eventos.get().usuario, self.personal)

    def test_salida_previa_y_restriccion_de_estancia_unica(self):
        primera = self.crear_reserva()
        siguiente = self.crear_reserva(entrada=primera.fecha_salida)
        self.pagar(primera)
        self.pagar(siguiente)
        self.mover_reloj(self.llegada, 15)
        self.operar(primera, "entrada")

        self.mover_reloj(primera.fecha_salida, 15)
        self.assertContains(self.operar(siguiente, "entrada"), "Registra su salida primero")
        self.assertEqual(siguiente.estado, "confirmada")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Reserva.objects.filter(pk=siguiente.pk).update(estado="alojada")
        self.operar(primera, "salida")
        self.assertEqual(primera.estado, "finalizada")
        self.assertEqual(primera.salida_real, self.ahora.return_value)
        self.operar(siguiente, "entrada")
        self.assertEqual(siguiente.estado, "alojada")

    def test_disponibilidad_y_compra_aplican_el_mismo_cierre(self):
        InformacionHotel.objects.filter(pk=1).update(entrada=time(16, 30))
        publico = Client()
        self.mover_reloj(self.llegada, 16, 29)
        fechas = {"entrada": str(self.llegada), "salida": str(self.llegada + timedelta(days=1)), "personas": 1}
        busqueda = reverse("hotel:disponibilidad")
        compra = reverse("hotel:confirmar_reserva", args=[self.habitacion.pk])
        self.assertContains(publico.get(busqueda, fechas), "<td>101</td>", html=True)
        solicitud = publico.get(compra, fechas)
        self.assertContains(solicitud, "Completar reserva")

        self.mover_reloj(self.llegada, 16, 30)
        for respuesta in (publico.get(busqueda, fechas), publico.post(compra, fechas)):
            self.assertContains(respuesta, "Las reservas para hoy cerraron a las 16:30")
            self.assertNotContains(respuesta, "Completar reserva")
        self.assertFalse(Reserva.objects.exists())

    def test_disponibilidad_de_hoy_detecta_salida_pendiente(self):
        reserva = self.crear_reserva()
        self.pagar(reserva)
        self.mover_reloj(self.llegada, 15)
        self.operar(reserva, "entrada")
        self.mover_reloj(reserva.fecha_salida, 12)
        fechas = {
            "entrada": str(reserva.fecha_salida),
            "salida": str(reserva.fecha_salida + timedelta(days=1)),
            "personas": 1,
        }
        vista = reverse("hotel:disponibilidad")
        self.assertNotContains(Client().get(vista, fechas), "<td>101</td>", html=True)
        self.operar(reserva, "salida")
        self.assertContains(Client().get(vista, fechas), "<td>101</td>", html=True)

    def test_transferencia_vencida_libera_y_conserva_evidencia(self):
        cliente = get_user_model().objects.create_user("cliente-prueba")
        self.huesped.usuario = cliente
        self.huesped.save(update_fields=["usuario"])
        publico = Client()
        publico.force_login(cliente)
        reserva = self.crear_reserva()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Reserva.objects.filter(pk=reserva.pk).update(estado="revision")
        self.ahora.return_value = self.base + timedelta(hours=8)
        accion = reverse("hotel:operar", args=[reserva.pk])
        referencia = "TRANSFER-2030-01"
        publico.post(accion, {"accion": "informar", "referencia": referencia})
        reserva.refresh_from_db()
        self.assertEqual(reserva.estado, "revision")
        limite = self.base + timedelta(hours=32)
        self.assertEqual(reserva.revision_hasta, limite)
        detail = reverse("hotel:detalle_reserva", args=[reserva.pk])
        self.assertContains(publico.get(detail), "Plazo hasta el")
        self.assertEqual(reserva.historial.get(accion="transferencia_informada").usuario, cliente)

        registro = reverse("hotel:gestion_crear", args=["pagos"]) + f"?reserva={reserva.pk}"
        incorrecto = self.client.post(registro, {"reserva": reserva.pk, "monto": "80", "metodo": "efectivo"})
        self.assertContains(incorrecto, "registra un pago por transferencia")
        self.ahora.return_value = limite - timedelta(seconds=1)
        fechas = {"entrada": str(reserva.fecha_entrada), "salida": str(reserva.fecha_salida), "personas": 1}
        vista = reverse("hotel:disponibilidad")
        self.assertNotContains(publico.get(vista, fechas), "<td>101</td>", html=True)
        self.ahora.return_value = limite
        self.assertContains(publico.get(vista, fechas), "<td>101</td>", html=True)
        self.assertContains(publico.get(detail), referencia)
        reserva.refresh_from_db()
        self.assertEqual(reserva.estado, "vencida")
        self.assertEqual(reserva.referencia, referencia)
        self.assertEqual(reserva.historial.get(accion="transferencia_vencida").origen, "sistema")
        respuesta = self.client.post(registro, {"reserva": reserva.pk, "monto": "80", "metodo": "transferencia"})
        self.assertTrue(respuesta.context["form"].errors)
        self.assertFalse(Pago.objects.filter(reserva=reserva).exists())
        self.assertEqual(reserva.historial.filter(accion="transferencia_vencida").count(), 1)

    def test_reporte_usa_noches_y_fecha_local_de_pago_o_devolucion(self):
        self.mover_reloj(self.base.date(), 23, 45)
        confirmada = self.crear_reserva(noches=2)
        self.pagar(confirmada, simulado=True, metodo="tarjeta")
        otra = Habitacion.objects.create(numero="102", tipo=self.tipo)
        pendiente = self.crear_reserva(habitacion=otra)
        cancelada = self.crear_reserva(habitacion=otra, entrada=self.llegada + timedelta(days=2))
        self.pagar(cancelada)
        self.operar(cancelada, "cancelar")
        self.operar(cancelada, "devolver")

        reporte = reverse("hotel:reporte")
        desde = self.base.date().isoformat()
        hasta = (self.llegada + timedelta(days=2)).isoformat()
        r = self.client.get(reporte, {"desde": desde, "hasta": hasta})
        self.assertContains(r, "Detalle por día")
        filas = r.context["filas"]
        self.assertEqual([f["ocupadas"] for f in filas], [0, 0, 1, 1, 0])
        self.assertEqual([f["capacidad"] for f in filas], [2] * 5)
        self.assertEqual(filas[2]["ocupacion"], 50)
        self.assertEqual(filas[0]["registrados"], 80)
        self.assertEqual(filas[0]["simulados"], 80)
        self.assertEqual(filas[0]["devoluciones"], 80)
        self.assertEqual(filas[1]["simulados"], 0)
        self.assertEqual(r.context["resumen"]["ocupacion"], 20)
        pendiente.refresh_from_db()
        self.assertEqual(pendiente.estado, "pendiente")

        invalido = self.client.get(reporte, {"desde": hasta, "hasta": desde})
        self.assertIn("hasta", invalido.context["form"].errors)

    def test_historial_del_panel_filtros_y_permisos(self):
        reserva = self.crear_reserva()
        self.pagar(reserva)
        url = reverse("hotel:gestion_editar", args=["habitaciones", self.habitacion.pk])
        r = self.client.post(url, {
            "numero": self.habitacion.numero, "tipo": self.tipo.pk, "condicion_operativa": "mantenimiento",
        })
        self.assertRedirects(r, reverse("hotel:lista_habitaciones"))
        movimiento = MovimientoHotel.objects.get(accion="registro_editado")
        self.assertEqual(movimiento.usuario, self.personal)
        self.assertIn("Habilitada → En mantenimiento", movimiento.detalle)

        historial = reverse("hotel:historial")
        filtros = {"reserva": reserva.pk, "accion": "pago_registrado", "fecha": self.base.date()}
        r = self.client.get(historial, filtros)
        self.assertContains(r, "recepcion-prueba")
        self.assertContains(r, "Pendiente de pago → Confirmada")
        self.assertEqual(r.context["pagina"].paginator.count, 1)
        self.assertNotContains(r, "Habilitada → En mantenimiento")
        cliente = Client()
        cliente.force_login(get_user_model().objects.create_user("otro-cliente"))
        self.assertEqual(cliente.get(historial, filtros).status_code, 403)
        self.assertEqual(cliente.get(reverse("hotel:reporte")).status_code, 403)


    def test_recepcion_muestra_bandejas_y_vuelve_al_registrar_transferencia(self):
        llegada = self.crear_reserva(entrada=self.base.date())
        self.pagar(llegada)
        otra = Habitacion.objects.create(numero="102", tipo=self.tipo)
        transferencia = self.crear_reserva(habitacion=otra)
        Reserva.objects.filter(pk=transferencia.pk).update(
            estado="revision", referencia="REF-DISENO-01",
            revision_hasta=self.base + timedelta(hours=8),
        )

        recepcion = reverse("hotel:gestion")
        entrada = self.client.get(recepcion)
        self.assertEqual(entrada.context["bandeja"], "llegadas")
        self.assertEqual(entrada.context["llegadas"], 1)
        self.assertEqual(entrada.context["transferencias"], 1)
        self.assertEqual(entrada.context["reservas"], [llegada])
        self.assertContains(entrada, "Ver detalle")

        bandeja = reverse("hotel:gestion", query={"bandeja": "transferencias"})
        consulta = self.client.get(bandeja)
        self.assertEqual(consulta.context["reservas"], [transferencia])
        self.assertContains(consulta, "Verificar transferencia")
        pago = reverse("hotel:gestion_crear", args=["pagos"],
            query={"reserva": transferencia.pk, "bandeja": "transferencias"})
        guardada = self.client.post(pago, {
            "reserva": transferencia.pk, "monto": "80", "metodo": "transferencia",
        })
        self.assertRedirects(guardada, bandeja)
        self.assertContains(self.client.get(bandeja), "No hay transferencias por revisar")
        transferencia.refresh_from_db()
        self.assertEqual(transferencia.estado, "confirmada")

    def test_entrada_desde_recepcion_regresa_a_su_bandeja(self):
        reserva = self.crear_reserva()
        self.pagar(reserva)
        self.mover_reloj(self.llegada, 15)
        operar = reverse("hotel:operar", args=[reserva.pk])
        recepcion = reverse("hotel:gestion", query={"bandeja": "llegadas"})
        respuesta = self.client.post(operar, {"accion": "entrada", "bandeja": "llegadas"})
        self.assertRedirects(respuesta, recepcion)
        reserva.refresh_from_db()
        self.assertEqual(reserva.estado, "alojada")
