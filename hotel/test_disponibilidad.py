
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Habitacion, Huesped, Reserva, TipoHabitacion


class DisponibilidadTests(TestCase):
    def setUp(self):
        self.hoy = timezone.localdate(timezone=ZoneInfo("America/Guayaquil"))
        self.inicio = self.hoy + timedelta(days=12)
        tipo = TipoHabitacion.objects.create(nombre="Doble", capacidad=2, tarifa_base=80)
        habitacion = Habitacion.objects.create(numero="101", tipo=tipo)
        Habitacion.objects.create(numero="102", tipo=tipo, condicion_operativa="mantenimiento")
        huesped = Huesped.objects.create(nombres="Ana", apellidos="López", documento="PRUEBA101", telefono="0999999999")
        self.reserva = Reserva.objects.create(habitacion=habitacion, huesped=huesped,
            fecha_entrada=self.inicio, fecha_salida=self.inicio + timedelta(days=2), tarifa_noche_acordada=80)

    def buscar(self, entrada, salida, personas=1):
        return self.client.get(reverse("hotel:disponibilidad"), {
            "entrada": entrada, "salida": salida, "personas": personas,
        })

    def test_cruces_limites_mantenimiento_y_capacidad(self):
        for comienzo, fin, personas, esperado in [
            (1, 3, 1, []), (0, 2, 2, []), (-1, 4, 1, []),
            (-1, 0, 1, ["101"]), (2, 4, 2, ["101"]), (2, 4, 3, []),
        ]:
            with self.subTest(comienzo=comienzo, fin=fin, personas=personas):
                respuesta = self.buscar(self.inicio + timedelta(days=comienzo),
                    self.inicio + timedelta(days=fin), personas)
                self.assertEqual([h.numero for h in respuesta.context["habitaciones"]], esperado)
                self.assertContains(respuesta, "Habitaciones disponibles")

    def test_aviso_distingue_capacidad_y_falta_de_cupo_en_las_fechas(self):
        tipo = TipoHabitacion.objects.create(nombre="Familiar", capacidad=4, tarifa_base=150)
        suite = Habitacion.objects.create(numero="401", tipo=tipo)
        fin = self.inicio + timedelta(days=1)

        self.assertContains(self.client.get(reverse("hotel:inicio")), "Hasta 4 huéspedes por habitación.")
        fuera_del_limite = self.buscar(self.inicio, fin, personas=5)
        self.assertContains(fuera_del_limite, "La capacidad máxima es de 4 huéspedes por habitación.")
        self.assertContains(fuera_del_limite, 'href="#id_personas"')
        self.assertNotContains(fuera_del_limite, "Cambiar fechas")

        self.assertContains(self.buscar(self.inicio, fin, personas=4), "Reservar habitación 401")
        Reserva.objects.create(habitacion=suite, huesped=self.reserva.huesped,
            fecha_entrada=self.inicio, fecha_salida=fin, tarifa_noche_acordada=150)
        sin_cupo = self.buscar(self.inicio, fin, personas=4)
        self.assertContains(sin_cupo, "No hay habitaciones disponibles para tu grupo en esas fechas.")
        self.assertContains(sin_cupo, "Cambiar fechas")

    def test_cancelar_libera_la_habitacion(self):
        self.reserva.estado = "cancelada"
        self.reserva.save(update_fields=["estado"])
        resultado = self.buscar(self.inicio, self.inicio + timedelta(days=1))
        self.assertContains(resultado, "<td>101</td>", html=True)

    def test_errores_de_formulario(self):
        for entrada, salida, personas, campo in [
            (self.hoy, self.hoy, 1, "salida"), ("", self.inicio, 1, "entrada"),
            (self.inicio, self.hoy, 1, "salida"), ("incorrecta", self.inicio, 1, "entrada"),
            (self.hoy - timedelta(days=1), self.inicio, 1, "entrada"),
            (self.hoy, self.inicio, 0, "personas"), (self.hoy, self.inicio, "2.5", "personas"),
        ]:
            with self.subTest(campo=campo):
                respuesta = self.buscar(entrada, salida, personas)
                self.assertIn(campo, respuesta.context["form"].errors)
                self.assertIsNone(respuesta.context["habitaciones"])


    def test_confirmacion_del_cliente(self):
        from django.contrib.auth import get_user_model

        usuario = get_user_model().objects.create_user("prueba")
        huesped = self.reserva.huesped
        huesped.usuario = usuario
        huesped.save(update_fields=["usuario"])
        entrada = self.reserva.fecha_salida
        fechas = {"entrada": entrada.isoformat(), "salida": (entrada + timedelta(days=2)).isoformat(), "personas": 2}
        url = reverse("hotel:confirmar_reserva", args=[self.reserva.habitacion_id])
        self.assertContains(self.client.get(url, fechas), "Datos del huésped")
        self.client.force_login(usuario)
        busqueda = self.buscar(fechas["entrada"], fechas["salida"], 2)
        self.assertContains(busqueda, url)
        compra = self.client.get(url, fechas)
        self.assertContains(compra, "Completar reserva")
        self.assertEqual(Reserva.objects.count(), 1)
        datos = {**fechas, "solicitud": compra.context["pago"].initial["solicitud"],
                 "tarifa": "80.00", "acepto": "si", "opcion": "abono", "metodo": "transferencia"}
        self.assertContains(self.client.post(url, {**datos, "tarifa": "1.00"}), "La tarifa cambió")
        respuesta = self.client.post(url, datos, follow=True)
        self.assertContains(respuesta, "Pendiente de pago")
        self.assertEqual(Reserva.objects.filter(huesped=huesped, fecha_entrada=entrada).count(), 1)
        repetida = self.client.post(url, datos, follow=True)
        self.assertContains(repetida, "Pendiente de pago")
        self.assertEqual(Reserva.objects.count(), 2)

    def test_mi_perfil_y_detalle_solo_muestran_datos_del_titular(self):
        from django.contrib.auth import get_user_model
        from .models import Pago

        usuarios = get_user_model().objects
        titular = usuarios.create_user("titular")
        otro = usuarios.create_user("otro")
        huesped = self.reserva.huesped
        huesped.usuario = titular
        huesped.save(update_fields=["usuario"])
        Pago.objects.create(reserva=self.reserva, monto=80, metodo="efectivo")
        ruta = reverse("hotel:detalle_reserva", args=[self.reserva.pk])
        self.client.force_login(otro)
        self.assertEqual(self.client.get(ruta).status_code, 404)

        self.client.force_login(titular)
        respuesta = self.client.get(ruta)
        self.assertContains(respuesta, "Efectivo")
        self.assertEqual(respuesta.context["saldo"], 80)
        perfil = reverse("hotel:perfil")
        self.assertRedirects(self.client.post(perfil, {
            "nombres": "Ana María", "apellidos": "López", "telefono": "0999999999",
        }), perfil)
        huesped.refresh_from_db()
        self.assertEqual(huesped.nombres, "Ana María")

    def test_personal_puede_abrir_listados_de_gestion(self):
        from django.contrib.auth import get_user_model

        self.client.force_login(get_user_model().objects.create_superuser("personal"))
        for pagina, enlace in (
            ("gestion", reverse("hotel:gestion_listado", args=["tipos"])),
            ("lista_habitaciones", reverse("hotel:gestion_crear", args=["habitaciones"])),
            ("lista_huespedes", reverse("hotel:gestion_crear", args=["huespedes"])),
            ("lista_reservas", reverse("hotel:gestion_crear", args=["reservas"])),
        ):
            self.assertContains(self.client.get(reverse("hotel:" + pagina)), enlace)

    def test_inicio_publica_la_ficha_editada(self):
        from .models import InformacionHotel

        ficha = InformacionHotel.objects.get(pk=1)
        ficha.direccion = "Pasaje de prueba 42"
        ficha.servicios = "Terraza"
        ficha.save()
        respuesta = self.client.get(reverse("hotel:inicio"))
        for texto in ("Pasaje de prueba 42", "Terraza", "15:00", "12:00", "reservas@hoteloliva.example"):
            self.assertContains(respuesta, texto)

    def test_gestion_crea_reserva_y_pago_desde_oliva(self):
        from django.contrib.auth import get_user_model
        from .models import Pago

        ruta = reverse("hotel:gestion_crear", args=["reservas"])
        usuarios = get_user_model().objects
        self.client.force_login(usuarios.create_user("gestion-cliente"))
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.client.force_login(usuarios.create_superuser("gestion-admin"))
        entrada = self.reserva.fecha_salida
        respuesta = self.client.post(ruta, {
            "huesped": self.reserva.huesped_id, "habitacion": self.reserva.habitacion_id,
            "fecha_entrada": entrada.isoformat(),
            "fecha_salida": (entrada + timedelta(days=2)).isoformat(),
            "estado": "confirmada", "tarifa_noche_acordada": "80",
        })
        self.assertRedirects(respuesta, reverse("hotel:lista_reservas"))
        reserva = Reserva.objects.get(fecha_entrada=entrada)
        pagos = reverse("hotel:gestion_listado", args=["pagos"])
        nuevo_pago = reverse("hotel:gestion_crear", args=["pagos"])
        self.assertRedirects(self.client.post(nuevo_pago, {
            "reserva": reserva.pk, "monto": "80", "metodo": "efectivo",
        }), pagos)
        self.assertContains(self.client.get(pagos), "Efectivo")
        pago = Pago.objects.get(reserva=reserva)
        editar = reverse("hotel:gestion_editar", args=["pagos", pago.pk])
        self.assertRedirects(self.client.post(editar, {
            "reserva": reserva.pk, "monto": "60", "metodo": "efectivo",
        }), pagos)
        pago.refresh_from_db()
        self.assertEqual(pago.monto, 80)
        reserva.refresh_from_db()
        self.assertEqual(reserva.estado, "confirmada")

    def test_pagos_rechaza_montos_invalidos_excesos_y_cancelaciones(self):
        from django.contrib.auth import get_user_model
        from .models import Pago

        self.client.force_login(get_user_model().objects.create_superuser("caja"))
        url = reverse("hotel:gestion_crear", args=["pagos"])
        seleccion = f"{url}?reserva={self.reserva.pk}"
        self.assertContains(self.client.get(seleccion), "Saldo USD 160.00")
        for monto, metodo in (
            ("0", "efectivo"), ("-4", "efectivo"), ("NaN", "efectivo"),
            ("1.001", "efectivo"), ("161", "efectivo"), ("20", "otro"),
        ):
            resultado = self.client.post(seleccion, {
                "reserva": self.reserva.pk, "monto": monto, "metodo": metodo,
            })
            self.assertTrue(resultado.context["form"].errors)
            self.assertFalse(Pago.objects.exists())

        self.assertRedirects(self.client.post(seleccion, {
            "reserva": self.reserva.pk, "monto": "160", "metodo": "tarjeta",
        }), reverse("hotel:gestion_listado", args=["pagos"]))
        self.assertContains(self.client.get(seleccion), "Saldo USD 0.00")
        self.assertContains(self.client.post(seleccion, {
            "reserva": self.reserva.pk, "monto": "1", "metodo": "efectivo",
        }), "El pago supera el saldo pendiente")
        self.reserva.estado = "cancelada"
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError) as error:
            self.reserva.full_clean()
        self.assertIn("estado", error.exception.message_dict)

    def test_revision_vencimiento_y_devolucion(self):
        from django.contrib.auth import get_user_model
        from .models import Pago

        usuario = get_user_model().objects.create_user("cliente-abono")
        huesped = self.reserva.huesped
        huesped.usuario = usuario
        huesped.save()
        self.client.force_login(usuario)
        url = reverse("hotel:operar", args=[self.reserva.pk])
        self.client.post(url, {"accion": "informar", "referencia": "DEMO-12345"})
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, "revision")
        Reserva.objects.filter(pk=self.reserva.pk).update(vence=timezone.now()-timedelta(minutes=1))
        self.assertNotContains(self.buscar(self.inicio, self.inicio+timedelta(days=1)), "<td>101</td>")
        self.assertFalse(Pago.objects.exists())
        self.client.force_login(get_user_model().objects.create_superuser("recepcion-prueba"))
        pago = reverse("hotel:gestion_crear", args=["pagos"])
        self.client.post(pago, {"reserva": self.reserva.pk, "metodo": "transferencia", "monto": "79.99"})
        self.assertFalse(Pago.objects.exists())
        self.client.post(pago, {"reserva": self.reserva.pk, "metodo": "transferencia", "monto": "160"})
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, "confirmada")
        self.client.post(url, {"accion": "cancelar"})
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.devolucion(), 160)
        self.client.post(url, {"accion": "devolver"})
        self.reserva.refresh_from_db()
        self.assertIsNotNone(self.reserva.devuelto_el)
        self.assertEqual(self.reserva.pagado(), 160)

    def test_vencida_libera_y_bloquea_pago(self):
        from django.core.exceptions import ValidationError
        from .models import Pago
        Reserva.objects.filter(pk=self.reserva.pk).update(vence=timezone.now()-timedelta(seconds=1))
        self.assertContains(self.buscar(self.inicio, self.inicio+timedelta(days=1)), "<td>101</td>")
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, "vencida")
        with self.assertRaises(ValidationError):
            Pago.objects.create(reserva=self.reserva, monto=80, metodo="transferencia")

    def test_inasistencia_retiene_una_noche(self):
        from django.contrib.auth import get_user_model
        from .models import Pago
        Pago.objects.create(reserva=self.reserva, monto=160, metodo="transferencia")
        self.client.force_login(get_user_model().objects.create_superuser("recepcion-ausencia"))
        url = reverse("hotel:operar", args=[self.reserva.pk])
        self.client.post(url, {"accion": "ausente"})
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, "confirmada")
        Reserva.objects.filter(pk=self.reserva.pk).update(
            fecha_entrada=self.hoy-timedelta(days=1), fecha_salida=self.hoy+timedelta(days=1))
        self.client.post(url, {"accion": "ausente"})
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, "ausente")
        self.assertEqual(self.reserva.cargo_final, 80)
        self.assertEqual(self.reserva.devolucion(), 80)

    def test_compra_invitado_con_tarjeta_y_codigo_privado(self):
        from django.test import override_settings
        from .models import Pago

        entrada = self.reserva.fecha_salida
        fechas = {"entrada": entrada.isoformat(), "salida": (entrada + timedelta(days=2)).isoformat(), "personas": 2}
        url = reverse("hotel:confirmar_reserva", args=[self.reserva.habitacion_id])
        with override_settings(DEBUG=True):
            compra = self.client.get(url, fechas)
            self.assertContains(compra, "Usar tarjeta de prueba")
            datos = {
                **fechas, "solicitud": compra.context["pago"].initial["solicitud"],
                "nombres": "Mónica", "apellidos": "Jiménez", "telefono": "+1 202 555 0175",
                "correo": "monica@example.com", "documento": "DEMO8000", "tarifa": "80.00",
                "opcion": "abono", "metodo": "tarjeta_demo", "acepto": "on",
            }
            for tarjeta in ("", "rechazada"):
                self.assertEqual(self.client.post(url, {**datos, "tarjeta_demo": tarjeta}).status_code, 200)
            datos["tarjeta_demo"] = "aprobada"
            self.assertContains(self.client.post(url, {**datos, "nombres": "Mónica2"}), "sin números")
            self.assertEqual(Reserva.objects.count(), 1)
            self.assertFalse(Pago.objects.exists())
            self.assertFalse(Huesped.objects.filter(documento="DEMO8000").exists())
            respuesta = self.client.post(url, datos, follow=True)
            reserva = Reserva.objects.get(solicitud_web=datos["solicitud"])
            self.assertContains(respuesta, "Confirmada")
            self.assertContains(respuesta, "Tarjeta de prueba")
            self.assertEqual(reserva.pagado(), 80)
            self.assertEqual(reserva.saldo(), 80)
            self.assertEqual(reserva.personas, 2)
            self.assertEqual(self.client.post(url, datos).status_code, 302)
            self.assertEqual(Pago.objects.count(), 1)
            salida = entrada + timedelta(days=2)
            otras_fechas = dict(entrada=salida.isoformat(),
                salida=(salida + timedelta(days=2)).isoformat(), personas=2)
            segunda_compra = self.client.get(url, otras_fechas)
            solicitud = segunda_compra.context["pago"].initial["solicitud"]
            self.assertEqual(self.client.post(url, {
                **datos, **otras_fechas, "solicitud": solicitud, "opcion": "total",
            }).status_code, 302)
            reserva_completa = Reserva.objects.get(solicitud_web=solicitud)
            self.assertEqual(reserva_completa.pagado(), 160)
            self.assertEqual(reserva_completa.saldo(), 0)

        otro = Client()
        detalle = reverse("hotel:detalle_reserva", args=[reserva.pk])
        self.assertEqual(otro.get(detalle).status_code, 404)
        self.assertEqual(otro.post(reverse("hotel:operar", args=[reserva.pk]), {"accion": "cancelar"}).status_code, 404)
        self.assertRedirects(otro.post(reverse("hotel:buscar_reserva"),
            {"codigo": reserva.codigo_invitado}), detalle)
        alta = reverse("hotel:registro")
        self.assertRedirects(otro.post(alta, {
            **datos, "codigo_reserva": reserva.codigo_invitado,
            "password1": "Maleta-demo-37!Luna", "password2": "Maleta-demo-37!Luna",
        }), reverse("hotel:registro_listo"))
        reserva.refresh_from_db()
        self.assertIsNone(reserva.codigo_invitado)
        self.assertEqual(otro.get(detalle).status_code, 404)
        otro.force_login(reserva.huesped.usuario)
        self.assertContains(otro.get(reverse("hotel:mi_cuenta")), f"Ver reserva #{reserva.pk}")
