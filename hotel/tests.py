from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .models import Habitacion, Huesped, Reserva, TipoHabitacion

Usuario = get_user_model()


class AccesoHotelTests(TestCase):
    clave = "Faro-linterna-92!Cobre"

    def datos_registro(self, **cambios):
        datos = {
            "nombres": "María José",
            "apellidos": "D’Ávila-López",
            "correo": "cliente@example.com",
            "documento": "PRUEBA15",
            "telefono": "+593 99 123 4567",
            "password1": self.clave,
            "password2": self.clave,
        }
        datos.update(cambios)
        return datos

    def registrar(self, **cambios):
        return self.client.post(
            reverse("hotel:registro"),
            self.datos_registro(**cambios),
        )

    def test_registro_asocia_cuenta_cliente_y_autentica_por_correo(self):
        respuesta = self.registrar(
            correo="Cliente@Example.COM", is_staff="on", is_superuser="on",
        )
        self.assertRedirects(respuesta, reverse("hotel:registro_listo"))
        usuario = Usuario.objects.get(username="cliente@example.com")
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertNotEqual(usuario.password, self.clave)
        self.assertTrue(usuario.check_password(self.clave))
        self.assertEqual(usuario.huesped.apellidos, "D’Ávila-López")
        respuesta = self.client.post(reverse("hotel:ingresar"), {
            "username": "CLIENTE@EXAMPLE.COM", "password": self.clave,
        })
        self.assertRedirects(respuesta, reverse("hotel:destino"), fetch_redirect_response=False)
        self.assertRedirects(
            self.client.get(reverse("hotel:destino")), reverse("hotel:mi_cuenta"),
        )

    def test_rechaza_registro_invalido_sin_guardar_cuenta_ni_ficha(self):
        casos = [
            ("nombres", "Ana123"),
            ("nombres", "   "),
            ("apellidos", "<script>"),
            ("apellidos", "Pérez-"),
            ("apellidos", "López²"),
            ("correo", "correo-invalido"),
            ("documento", "NO / VÁLIDO"),
            ("telefono", "0123ABC789"),
            ("password2", "Otro-texto-999!"),
        ]
        for campo, valor in casos:
            with self.subTest(campo=campo, valor=valor):
                respuesta = self.registrar(**{campo: valor})
                self.assertIn(campo, respuesta.context["form"].errors)
        respuesta = self.registrar(password1="12345678", password2="12345678")
        self.assertIn("password1", respuesta.context["form"].errors)
        self.assertFalse(Usuario.objects.exists())
        self.assertFalse(Huesped.objects.exists())

    def test_rechaza_duplicados_sin_entregar_fichas_existentes(self):
        ficha = Huesped.objects.create(
            nombres="Ana", apellidos="López", documento="prueba15",
            telefono="0991234567",
        )
        respuesta = self.registrar()
        self.assertIn("documento", respuesta.context["form"].errors)
        ficha.refresh_from_db()
        self.assertIsNone(ficha.usuario_id)
        self.assertFalse(Usuario.objects.exists())

        self.registrar(documento="PRUEBA16")
        respuesta = self.registrar(
            correo="Cliente@EXAMPLE.COM", documento="PRUEBA17",
        )
        self.assertIn("correo", respuesta.context["form"].errors)
        self.assertEqual(Usuario.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Huesped.objects.create(
                nombres="Ana", apellidos="López", documento="PRUEBA15",
                telefono="0991234567",
            )

    def test_el_modelo_de_huesped_valida_nombres_para_el_admin(self):
        ficha = Huesped(
            nombres="Ana42", apellidos="López", documento="PRUEBA19",
            telefono="0991234567",
        )
        with self.assertRaises(ValidationError) as error:
            ficha.full_clean()
        self.assertIn("nombres", error.exception.message_dict)

    def test_cliente_solo_ve_reservas_asociadas_a_su_propia_cuenta(self):
        self.registrar()
        cliente = Usuario.objects.get(username="cliente@example.com")
        ajeno = Huesped.objects.create(
            nombres="Luis", apellidos="Mora", documento="PRUEBA20",
            telefono="0991234567",
        )
        tipo = TipoHabitacion.objects.create(
            nombre="Individual", capacidad=1, tarifa_base=Decimal("80"),
        )
        habitacion = Habitacion.objects.create(numero="101", tipo=tipo)
        propia = Reserva.objects.create(
            huesped=cliente.huesped, habitacion=habitacion,
            fecha_entrada=date(2027, 1, 10), fecha_salida=date(2027, 1, 11),
            tarifa_noche_acordada=Decimal("80"),
        )
        Reserva.objects.create(
            huesped=ajeno, habitacion=habitacion,
            fecha_entrada=date(2027, 1, 11), fecha_salida=date(2027, 1, 12),
            tarifa_noche_acordada=Decimal("80"),
        )
        self.client.force_login(cliente)
        respuesta = self.client.get(reverse("hotel:mi_cuenta"))
        self.assertEqual(list(respuesta.context["reservas"]), [propia])
        for pagina in ("gestion", "lista_habitaciones", "lista_huespedes", "lista_reservas"):
            with self.subTest(pagina=pagina):
                self.assertEqual(self.client.get(reverse(f"hotel:{pagina}")).status_code, 403)
        self.assertRedirects(
            self.client.get(reverse("admin:index")),
            reverse("admin:login") + "?next=/admin/",
        )

    def test_personal_necesita_permiso_y_admin_conserva_su_acceso(self):
        admin = Usuario.objects.create_superuser("adminhotel", password=self.clave)
        respuesta = self.client.post(reverse("hotel:ingresar"), {
            "username": "adminhotel", "password": self.clave,
        })
        self.assertRedirects(respuesta, reverse("hotel:destino"), fetch_redirect_response=False)
        self.assertRedirects(
            self.client.get(reverse("hotel:destino")), reverse("hotel:gestion"),
        )
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)

        personal = Usuario.objects.create_user("recepcion", is_staff=True)
        self.client.force_login(personal)
        pagina = reverse("hotel:lista_huespedes")
        self.assertEqual(self.client.get(pagina).status_code, 403)
        personal.user_permissions.add(Permission.objects.get(
            content_type__app_label="hotel", codename="view_huesped",
        ))
        self.assertEqual(self.client.get(pagina).status_code, 200)

    def test_acceso_requiere_sesion_y_post_protegido(self):
        self.assertRedirects(
            self.client.get(reverse("hotel:lista_reservas")),
            reverse("hotel:ingresar") + "?next=/reservas/",
        )
        respuesta = self.client.post(reverse("hotel:ingresar"), {
            "username": "desconocido", "password": "incorrecta",
        })
        self.assertTrue(respuesta.context["form"].non_field_errors())

        navegador = Client(enforce_csrf_checks=True)
        self.assertEqual(navegador.post(
            reverse("hotel:registro"), self.datos_registro(),
        ).status_code, 403)
        self.registrar()
        navegador.force_login(Usuario.objects.get(username="cliente@example.com"))
        salida = reverse("hotel:salir")
        self.assertEqual(navegador.get(salida).status_code, 405)
        navegador.get(reverse("hotel:inicio"))
        token = navegador.cookies["csrftoken"].value
        self.assertRedirects(
            navegador.post(salida, {"csrfmiddlewaretoken": token}),
            reverse("hotel:inicio"),
        )

