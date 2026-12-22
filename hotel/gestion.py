from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe
from django.urls import reverse

from .auditoria import guardar_desde_gestion
from .conjuntas import componentes_con_importes, minimo_del_abono, registrar_pago_conjunto
from .models import Habitacion, Huesped, InformacionHotel, Pago, Reserva, TipoHabitacion
from .views import BANDEJAS_RECEPCION, solo_personal


Usuario = get_user_model()


class ReservaParaPago(forms.ModelChoiceField):
    def label_from_instance(self, reserva):
        pagado = reserva.importe_registrado or 0
        return f"#{reserva.pk} · {reserva.huesped} · Saldo USD {reserva.total() - pagado:.2f}"


class PagoGestionForm(forms.ModelForm):
    operacion = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput, required=False)
    class Meta:
        model = Pago
        fields = ("reserva", "monto", "metodo")
        field_classes = {"reserva": ReservaParaPago}
        help_texts = {"monto": "Introduce un monto en USD con hasta dos decimales."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields["reserva"]
        reservas = Reserva.objects.select_related("huesped").annotate(
            importe_registrado=Sum("pagos__monto"),
        ).order_by("-pk")
        if self.instance.pk:
            campo.queryset = reservas.filter(pk=self.instance.reserva_id)
            campo.disabled = True
        else:
            campo.queryset = reservas.filter(
                reserva_principal__isnull=True, habitaciones_adicionales__isnull=True,
            ).exclude(estado__in=Reserva.LIBRES)


class PagoConjuntoForm(forms.Form):
    monto = forms.DecimalField(label="Importe recibido (USD)", max_digits=16, decimal_places=2)
    metodo = forms.ChoiceField(label="Método de pago", choices=Pago.METODOS)
    operacion = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)

    def __init__(self, *args, transferencia=False, **kwargs):
        super().__init__(*args, **kwargs)
        if transferencia:
            self.fields["metodo"].choices = [("transferencia", "Transferencia")]
            self.initial["metodo"] = "transferencia"


MODULOS = {
    "habitaciones": (Habitacion, ("numero", "tipo", "condicion_operativa"), "lista_habitaciones"),
    "huespedes": (Huesped, ("documento", "nombres", "apellidos", "telefono", "correo"), "lista_huespedes"),
    "reservas": (Reserva, ("huesped", "habitacion", "fecha_entrada", "fecha_salida", "estado", "tarifa_noche_acordada"), "lista_reservas"),
    "tipos": (TipoHabitacion, ("nombre", "capacidad", "tarifa_base"), None),
    "pagos": (Pago, ("reserva", "monto", "metodo"), None),
    "informacion": (InformacionHotel, ("descripcion", "direccion", "ciudad", "correo", "entrada", "salida", "servicios", "datos_ilustrativos"), "gestion"),
    "usuarios": (Usuario, ("username", "email"), None),
}


def modulo_y_permiso(request, modulo, accion):
    try:
        modelo, campos, listado = MODULOS[modulo]
    except KeyError:
        raise Http404 from None

    opts = modelo._meta
    if not request.user.has_perm(f"{opts.app_label}.{accion}_{opts.model_name}"):
        raise PermissionDenied
    if modelo is Usuario and accion != "view" and not request.user.is_superuser:
        raise PermissionDenied
    return modelo, campos, listado


@solo_personal()
@require_safe
def listado(request, modulo):
    if modulo not in ("tipos", "pagos", "usuarios"):
        raise Http404
    modelo, _, _ = modulo_y_permiso(request, modulo, "view")
    columnas = {
        "tipos": ("Nombre", "Capacidad", "Tarifa por noche (USD)"),
        "pagos": ("Reserva", "Método", "Monto (USD)", "Fecha"),
        "usuarios": ("Usuario", "Correo"),
    }
    consultas = {
        "tipos": TipoHabitacion.objects.order_by("nombre").values_list("pk", "nombre", "capacidad", "tarifa_base"),
        "pagos": Pago.objects.order_by("-fecha", "-pk").values_list("pk", "reserva_id", "metodo", "monto", "fecha", "simulado"),
        "usuarios": Usuario.objects.order_by("username").values_list("pk", "username", "email"),
    }
    filas = []
    for pk, *valores in consultas[modulo]:
        if modulo == "pagos":
            reserva, metodo, monto, fecha, simulado = valores
            valores = (f"#{reserva}", Pago(metodo=metodo, simulado=simulado).metodo_mostrado(), monto, fecha)
        filas.append((pk, tuple(zip(columnas[modulo], valores))))
    opts = modelo._meta
    return render(request, "hotel/gestion_lista.html", {
        "modulo": modulo, "titulo": opts.verbose_name_plural.capitalize(),
        "columnas": columnas[modulo], "filas": filas,
        "puede_crear": request.user.has_perm(f"{opts.app_label}.add_{opts.model_name}") and (
            modelo is not Usuario or request.user.is_superuser
        ),
        "puede_editar": request.user.has_perm(f"{opts.app_label}.change_{opts.model_name}") and (
            modelo is not Usuario or request.user.is_superuser
        ),
    })


@solo_personal()
@require_http_methods(["GET", "POST"])
def formulario(request, modulo, pk=None):
    Reserva.caducar()
    accion = "add" if pk is None else "change"
    modelo, campos, listado = modulo_y_permiso(request, modulo, accion)
    if modelo is InformacionHotel and pk != 1:
        raise Http404

    regreso = reverse(f"hotel:{listado}") if listado else reverse("hotel:gestion_listado", args=[modulo])
    permiso_ver = f"{modelo._meta.app_label}.view_{modelo._meta.model_name}"
    if not request.user.has_perm(permiso_ver):
        regreso = reverse("hotel:gestion")
    bandeja = request.GET.get("bandeja")
    if modelo is Pago and pk is None and bandeja in BANDEJAS_RECEPCION and request.user.has_perm("hotel.view_reserva"):
        regreso = reverse("hotel:gestion", query={"bandeja": bandeja})
    widgets = {}
    if modelo is Reserva:
        campos = tuple(c for c in campos if c != "estado")
        for campo in ("fecha_entrada", "fecha_salida"):
            widgets[campo] = forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    if modelo is Reserva and pk and Reserva.objects.filter(
        pk=pk, vence__isnull=True, estado__in=("confirmada", "cancelada", "finalizada"),
    ).exists():
        campos = MODULOS["reservas"][1]
    if modelo is Pago:
        formulario_modelo = PagoGestionForm
    else:
        formulario_modelo = forms.modelform_factory(
            modelo,
            form=UserCreationForm if modelo is Usuario and pk is None else forms.ModelForm,
            fields=campos, widgets=widgets,
        )
    datos = request.POST if request.method == "POST" else None
    with transaction.atomic():
        registro = get_object_or_404(modelo, pk=pk) if pk is not None else None
        inicial = {}
        reserva_pago = None
        if modelo is Pago and pk is None:
            reserva_id = request.GET.get("reserva", "")
            if reserva_id.isascii() and reserva_id.isdecimal() and len(reserva_id) <= 18:
                inicial["reserva"] = int(reserva_id)
                reserva_pago = Reserva.objects.filter(pk=inicial["reserva"], estado="revision").first()
                if reserva_pago:
                    inicial["metodo"] = "transferencia"
        form = formulario_modelo(datos, instance=registro, initial=inicial)
        solo_lectura = modelo is Reserva and registro is not None and (
            "estado" not in form.fields or registro.entrada_real or registro.cargo_final is not None
        )
        if solo_lectura:
            for campo in form.fields.values():
                campo.disabled = True
        elif modelo is Reserva and "estado" in form.fields:
            form.fields["estado"].choices = [
                (valor, etiqueta) for valor, etiqueta in Reserva.ESTADOS
                if valor in ("confirmada", "cancelada", "finalizada")
            ]
        if modelo is Pago and registro and registro.reserva.vence:
            messages.info(request, "El pago ya está verificado. Puedes consultar el historial en Reservas.")
            return redirect(regreso)
        if modelo is Pago and pk is None and datos:
            try:
                clave = form.fields["operacion"].clean(datos.get("operacion"))
            except forms.ValidationError:
                clave = None
            if clave and Pago.objects.filter(clave_operacion=clave).exists():
                messages.info(request, "Este pago ya quedó registrado.")
                return redirect(regreso)
            form.instance.clave_operacion = clave or uuid4()
        if request.method == "POST" and solo_lectura:
            return redirect(regreso)
        if request.method == "POST" and form.is_valid():
            try:
                with transaction.atomic():
                    objeto = form.save(commit=False)
                    guardar_desde_gestion(form, objeto, request.user, creado=pk is None)
                    form.save_m2m()
            except ValidationError as error:
                for mensaje in error.messages:
                    form.add_error(None, mensaje)
            else:
                messages.success(request, "Registro guardado.")
                return redirect(regreso)
    titulo = ("Nuevo registro de " if pk is None else "Editar ") + modelo._meta.verbose_name
    if reserva_pago:
        titulo = "Verificar transferencia"
    return render(request, "hotel/gestion_form.html", {
        "form": form, "titulo": titulo, "regreso": regreso,
        "solo_lectura": solo_lectura, "reserva_pago": reserva_pago,
    })



@solo_personal("hotel.add_pago")
@require_http_methods(["GET", "POST"])
def pago_conjunto(request, pk):
    Reserva.caducar()
    principal = get_object_or_404(
        Reserva.objects.filter(reserva_principal__isnull=True, habitaciones_adicionales__isnull=False).distinct(),
        pk=pk,
    )
    partes = componentes_con_importes(principal)
    bandeja = request.GET.get("bandeja")
    if bandeja in BANDEJAS_RECEPCION and request.user.has_perm("hotel.view_reserva"):
        regreso = reverse("hotel:gestion", query={"bandeja": bandeja})
    elif request.user.has_perm("hotel.view_reserva"):
        regreso = reverse("hotel:lista_reservas") + f"#reserva-{principal.pk}"
    else:
        regreso = reverse("hotel:gestion")
    en_revision = any(parte.estado == "revision" for parte in partes)
    form = PagoConjuntoForm(
        request.POST if request.method == "POST" else None, transferencia=en_revision,
    )
    if request.method == "POST" and form.is_valid():
        datos = form.cleaned_data
        try:
            registrar_pago_conjunto(principal, datos["monto"], datos["metodo"], request.user, clave=datos["operacion"])
        except ValidationError as error:
            for mensaje in error.messages:
                form.add_error(None, mensaje)
        else:
            messages.success(request, "Pago de la reserva conjunta registrado.")
            return redirect(regreso)
    return render(request, "hotel/gestion_form.html", {
        "titulo": "Verificar transferencia conjunta" if en_revision else "Registrar pago conjunto",
        "form": form, "regreso": regreso, "reserva_pago": principal if en_revision else None,
        "abono_minimo": minimo_del_abono(partes), "reserva_conjunta": principal,
        "partes": partes, "saldo_conjunto": sum(parte.saldo() for parte in partes if parte.estado not in Reserva.LIBRES),
    })
