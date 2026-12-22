from urllib.parse import urlencode
from uuid import uuid4

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .conjuntas import Estancia, registrar_pago_conjunto
from .forms import DisponibilidadForm
from .models import Habitacion, Huesped, InformacionHotel, Pago, Reserva
from .validadores import validar_documento, validar_nombre, validar_telefono


def reservas_del_cliente(request):
    if request.user.is_authenticated:
        return Reserva.objects.filter(huesped__usuario=request.user)
    return Reserva.objects.filter(
        codigo_invitado__in=request.session.get("reservas_invitado", []),
    )


def habilitar_reserva_invitado(request, codigo):
    codigos = request.session.get("reservas_invitado", [])
    codigo = str(codigo)
    if codigo not in codigos:
        request.session["reservas_invitado"] = [*codigos, codigo]


class DatosHuespedForm(forms.Form):
    nombres = forms.CharField(max_length=100, validators=[validar_nombre],
        widget=forms.TextInput(attrs={"autocomplete": "given-name"}))
    apellidos = forms.CharField(max_length=100, validators=[validar_nombre],
        widget=forms.TextInput(attrs={"autocomplete": "family-name"}))
    correo = forms.EmailField(label="Correo electrónico", max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    documento = forms.CharField(label="Documento de identidad", max_length=30,
        validators=[validar_documento])
    telefono = forms.CharField(label="Teléfono", max_length=25, validators=[validar_telefono],
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}))

    def clean_telefono(self):
        telefono = self.cleaned_data["telefono"]
        digitos = {caracter for caracter in telefono if caracter.isdecimal()}
        if len(digitos) == 1:
            raise ValidationError("Introduce un teléfono con dígitos válidos.")
        return telefono

    def guardar_huesped(self):
        datos = self.cleaned_data.copy()
        datos["correo"] = datos["correo"].lower()
        datos["documento"] = datos["documento"].upper()
        ficha = Huesped.objects.filter(documento__iexact=datos["documento"]).first()
        if ficha is None:
            ficha = Huesped(**datos)
            ficha.full_clean()
            ficha.save()
        elif (
            ficha.correo.casefold() != datos["correo"].casefold()
            or ficha.nombres.casefold() != datos["nombres"].casefold()
            or ficha.apellidos.casefold() != datos["apellidos"].casefold()
        ):
            raise ValidationError("Revisa que el documento, los nombres y el correo coincidan con tu ficha. Si cambiaste tus datos, comunícate con recepción.")
        return ficha


class PagoReservaForm(forms.Form):
    solicitud = forms.UUIDField(widget=forms.HiddenInput)
    tarifa = forms.DecimalField(max_digits=16, decimal_places=2, widget=forms.HiddenInput)
    opcion = forms.ChoiceField(label="Cuánto deseas pagar", widget=forms.RadioSelect)
    metodo = forms.ChoiceField(label="Método de pago", choices=[
        ("tarjeta_demo", "Tarjeta de prueba"), ("transferencia", "Transferencia simulada"),
    ])
    tarjeta_demo = forms.ChoiceField(required=False, widget=forms.HiddenInput, choices=[
        ("aprobada", "Aprobada"), ("rechazada", "Rechazada"),
    ])
    acepto = forms.BooleanField(label="Acepto las condiciones de reserva y cancelación.")

    def __init__(self, *args, reserva, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["opcion"].choices = [
            ("abono", f"Abonar la primera noche · USD {reserva.tarifa_noche_acordada:.2f}"),
            ("total", f"Pagar toda la estancia · USD {reserva.total():.2f}"),
        ]
        if not settings.DEBUG:
            self.fields["metodo"].choices = [("transferencia", "Transferencia")]
            self.initial["metodo"] = "transferencia"

    def clean(self):
        datos = super().clean()
        if datos.get("metodo") == "tarjeta_demo":
            tarjeta = datos.get("tarjeta_demo")
            if tarjeta == "rechazada":
                raise ValidationError("La tarjeta de prueba fue rechazada. Prueba con la tarjeta aprobada.")
            if tarjeta != "aprobada":
                raise ValidationError("Completa los datos de la tarjeta de prueba.")
        return datos


def seleccionar_estancia(parametros, fechas, habitacion_id):
    consulta = Habitacion.objects.select_related("tipo")
    if habitacion_id is not None:
        habitaciones = (get_object_or_404(consulta, pk=habitacion_id),)
    else:
        seleccion = parametros.getlist("habitacion")
        if len(seleccion) < 2 or any(
            not valor.isascii() or not valor.isdecimal() or len(valor) > 19 for valor in seleccion
        ):
            raise ValidationError("Elige una combinación en la página de disponibilidad.")
        ids = {int(valor) for valor in seleccion}
        habitaciones = tuple(consulta.filter(pk__in=ids).order_by("-tipo__capacidad", "numero"))
        if len(habitaciones) != len(seleccion):
            raise ValidationError("La combinación cambió. Vuelve a consultar disponibilidad.")
    return Estancia(habitaciones, fechas["entrada"], fechas["salida"], fechas["personas"])


@transaction.atomic
def guardar_estancia(request, partes, contacto, datos_pago):
    huesped = contacto.guardar_huesped() if contacto else get_object_or_404(Huesped, usuario=request.user)
    principal = partes[0]
    principal.solicitud_web = datos_pago["solicitud"]
    if contacto:
        principal.codigo_invitado = uuid4()
    for parte in partes:
        parte.huesped = huesped
        parte.pago_completo = datos_pago["opcion"] == "total"
        if parte is not principal:
            parte.reserva_principal = principal
        parte.save(usuario=request.user)
    if datos_pago["metodo"] == "tarjeta_demo":
        if len(partes) > 1:
            registrar_pago_conjunto(
                principal, sum(parte.importe_inicial() for parte in partes),
                "tarjeta", request.user, simulado=True,
            )
        else:
            Pago(
                reserva=principal, metodo="tarjeta", monto=principal.importe_inicial(), simulado=True,
            ).save(usuario=request.user)
    return principal


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def confirmar_reserva(request, habitacion_id=None):
    if request.user.is_staff:
        return redirect("hotel:gestion")
    datos = request.POST if request.method == "POST" else None
    parametros = request.POST if datos is not None else request.GET
    contacto = None if request.user.is_authenticated else DatosHuespedForm(datos)

    with transaction.atomic():
        informacion = InformacionHotel.actual()
        fechas = DisponibilidadForm(parametros, informacion=informacion)
        estancia = pago = None
        partes = []
        consulta = ""
        disponible = False
        if fechas.is_valid():
            consulta = urlencode(fechas.cleaned_data)
            try:
                estancia = seleccionar_estancia(parametros, fechas.cleaned_data, habitacion_id)
            except ValidationError as error:
                fechas.add_error(None, error)
            else:
                pago = PagoReservaForm(datos, reserva=estancia, initial={
                    "solicitud": uuid4(), "tarifa": estancia.tarifa_noche_acordada,
                    "opcion": "abono", "metodo": "tarjeta_demo",
                })
                if datos is not None and pago.is_valid():
                    solicitud = pago.cleaned_data["solicitud"]
                    previa = reservas_del_cliente(request).filter(solicitud_web=solicitud).first()
                    if previa:
                        return redirect("hotel:detalle_reserva", previa.pk)
                    if Reserva.objects.filter(solicitud_web=solicitud).exists():
                        pago.add_error(None, "Vuelve a consultar la disponibilidad para esta reserva.")

                if not len(estancia.habitaciones) <= estancia.personas <= estancia.capacidad:
                    fechas.add_error("personas", "La selección de habitaciones no tiene capacidad adecuada para ese grupo.")
                elif any(h.tipo.capacidad < 1 for h in estancia.habitaciones):
                    fechas.add_error(None, "La selección incluye una habitación sin cupo.")
                else:
                    partes = list(estancia.componentes())
                    for parte in partes:
                        try:
                            parte.full_clean(exclude=["huesped"])
                        except ValidationError as error:
                            for mensaje in error.messages:
                                fechas.add_error(None, f"Habitación {parte.habitacion.numero}. {mensaje}")
                    disponible = not fechas.errors

                if datos is not None and disponible and pago.is_valid() and (contacto is None or contacto.is_valid()):
                    if pago.cleaned_data["tarifa"] != estancia.tarifa_noche_acordada:
                        pago.add_error(None, "La tarifa cambió. Revisa el precio y vuelve a solicitar la habitación.")
                        pago.data = pago.data.copy()
                        pago.data["tarifa"] = str(estancia.tarifa_noche_acordada)
                    else:
                        try:
                            principal = guardar_estancia(request, partes, contacto, pago.cleaned_data)
                        except ValidationError as error:
                            for mensaje in error.messages:
                                pago.add_error(None, mensaje)
                        else:
                            if contacto:
                                habilitar_reserva_invitado(request, principal.codigo_invitado)
                            return redirect("hotel:detalle_reserva", principal.pk)

    return render(request, "hotel/confirmar_reserva.html", {
        "fechas": fechas, "contacto": contacto, "pago": pago,
        "estancia": estancia, "partes": partes, "es_conjunta": habitacion_id is None,
        "disponible": disponible, "consulta": consulta,
        "informacion": informacion, "demo": settings.DEBUG,
        "anio_minimo": timezone.localdate(timezone=Reserva.ZONA).year,
    })


class BuscarReservaForm(forms.Form):
    codigo = forms.UUIDField(label="Código privado de la reserva")


@sensitive_post_parameters("codigo")
@never_cache
@require_http_methods(["GET", "POST"])
def buscar_reserva(request):
    if request.user.is_authenticated:
        return redirect("hotel:destino")
    form = BuscarReservaForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        codigo = form.cleaned_data["codigo"]
        reserva = Reserva.objects.filter(codigo_invitado=codigo).first()
        if reserva:
            habilitar_reserva_invitado(request, codigo)
            return redirect("hotel:detalle_reserva", reserva.pk)
        form.add_error("codigo", "Revisa el código privado que recibiste al reservar.")
    return render(request, "hotel/buscar_reserva.html", {"form": form})
