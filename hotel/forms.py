from datetime import timedelta

from django import forms
from django.utils import timezone
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import (
    AdminUserCreationForm,
    AuthenticationForm,
    UserChangeForm,
)
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q

from .models import Huesped, InformacionHotel, Reserva
from .validadores import validar_nombre

Usuario = get_user_model()


class AccesoForm(AuthenticationForm):
    username = forms.CharField(
        label="Correo o nombre de usuario",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}),
    )
    password = forms.CharField(
        label="Contraseña",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    error_messages = {
        "invalid_login": "El usuario o la contraseña no son correctos.",
        "inactive": "El usuario o la contraseña no son correctos.",
    }

    def clean_username(self):
        identificador = self.cleaned_data["username"]
        if "@" in identificador:
            return Usuario.normalize_username(identificador).lower()
        return identificador


class RegistroClienteForm(forms.ModelForm):
    correo = forms.EmailField(
        label="Correo electrónico",
        max_length=150,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    codigo_reserva = forms.UUIDField(
        label="Código privado de una reserva como invitado",
        required=False,
        help_text="Si ya reservaste como invitado, usa tu código para vincular tu ficha.",
    )
    password1 = forms.CharField(
        label="Contraseña",
        max_length=128,
        strip=False,
        help_text="Usa al menos 8 caracteres y evita contraseñas comunes.",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirma tu contraseña",
        max_length=128,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = Huesped
        fields = ("nombres", "apellidos", "documento", "telefono", "correo")
        labels = {"telefono": "Teléfono"}
        widgets = {
            "nombres": forms.TextInput(attrs={"autocomplete": "given-name"}),
            "apellidos": forms.TextInput(attrs={"autocomplete": "family-name"}),
            "telefono": forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}),
        }

    def clean_correo(self):
        correo = Usuario.normalize_username(self.cleaned_data["correo"]).lower()
        Usuario._meta.get_field("username").run_validators(correo)
        if Usuario.objects.filter(username__iexact=correo).exists():
            raise ValidationError("Ya existe una cuenta con ese correo.")
        return correo

    def clean_documento(self):
        return self.cleaned_data["documento"].upper()

    def clean(self):
        datos = super().clean()
        ficha = Huesped.objects.filter(documento__iexact=datos.get("documento")).first()
        if ficha:
            codigo = datos.get("codigo_reserva")
            correo = datos.get("correo")
            if (codigo and correo and not ficha.usuario_id and ficha.correo.casefold() == correo.casefold()
                and ficha.reservas.filter(codigo_invitado=codigo).exists()):
                self.instance = ficha
            else:
                self.add_error("documento", "Ese documento ya está registrado. Usa tu código de reserva o comunícate con recepción.")
        clave = datos.get("password1")
        confirmacion = datos.get("password2")
        if clave and confirmacion and clave != confirmacion:
            self.add_error("password2", "Las contraseñas no coinciden.")

        if clave:
            datos_usuario = Usuario(
                username=datos.get("correo", ""),
                email=datos.get("correo", ""),
                first_name=datos.get("nombres", ""),
                last_name=datos.get("apellidos", ""),
            )
            try:
                password_validation.validate_password(clave, datos_usuario)
            except ValidationError as error:
                self.add_error("password1", error)
        return datos

    def crear_cliente(self):
        huesped = self.save(commit=False)
        try:
            with transaction.atomic():
                if huesped.pk and Huesped.objects.filter(pk=huesped.pk, usuario__isnull=False).exists():
                    self.add_error("documento", "Este documento ya tiene una cuenta asociada.")
                    return False
                huesped.usuario = Usuario.objects.create_user(
                    username=huesped.correo,
                    email=huesped.correo,
                    password=self.cleaned_data["password1"],
                )
                huesped.save()
                if self.cleaned_data.get("codigo_reserva"):
                    huesped.reservas.update(codigo_invitado=None)
        except IntegrityError:
            if Usuario.objects.filter(username__iexact=huesped.correo).exists():
                self.add_error("correo", "Ya existe una cuenta con ese correo.")
            elif Huesped.objects.filter(documento__iexact=huesped.documento).exists():
                self.add_error(
                    "documento",
                    "Ese documento ya está registrado. Comunícate con recepción.",
                )
            else:
                raise
            return False
        return True


class NombresUsuarioMixin:
    def clean_first_name(self):
        nombre = self.cleaned_data["first_name"]
        if nombre:
            validar_nombre(nombre)
        return nombre

    def clean_last_name(self):
        apellido = self.cleaned_data["last_name"]
        if apellido:
            validar_nombre(apellido)
        return apellido


class UsuarioEdicionForm(NombresUsuarioMixin, UserChangeForm):
    pass


class UsuarioAltaForm(NombresUsuarioMixin, AdminUserCreationForm):
    pass



class DisponibilidadForm(forms.Form):
    entrada = forms.DateField(label="Entrada", widget=forms.DateInput(
        format="%Y-%m-%d", attrs={"type": "date"},
    ))
    salida = forms.DateField(label="Salida", widget=forms.DateInput(
        format="%Y-%m-%d", attrs={"type": "date"},
    ))
    personas = forms.IntegerField(label="Huéspedes", min_value=1, max_value=32767, initial=1)

    def __init__(self, *args, informacion=None, capacidad_maxima=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.informacion = informacion
        if capacidad_maxima:
            unidad = "huésped" if capacidad_maxima == 1 else "huéspedes"
            self.fields["personas"].help_text = (
                f"Hasta {capacidad_maxima} {unidad} por habitación. "
                "Para grupos más grandes verás combinaciones cuando haya cupo."
            )
        if informacion is not None:
            ahora = timezone.now()
            hoy = timezone.localdate(ahora, Reserva.ZONA)
            primera_fecha = hoy + timedelta(days=int(ahora >= informacion.llegada_en(hoy)))
            self.fields["entrada"].widget.attrs["min"] = primera_fecha.isoformat()
            self.fields["salida"].widget.attrs["min"] = (primera_fecha + timedelta(days=1)).isoformat()

    def clean(self):
        datos = super().clean()
        entrada, salida = datos.get("entrada"), datos.get("salida")
        ahora = timezone.now()
        hoy = timezone.localdate(ahora, Reserva.ZONA)
        if entrada and entrada < hoy:
            self.add_error("entrada", "Elige hoy o una fecha posterior.")
        elif entrada == hoy:
            informacion = self.informacion or InformacionHotel.actual()
            if ahora >= informacion.llegada_en(hoy):
                self.add_error("entrada", (
                    f"Las reservas para hoy cerraron a las {informacion.entrada:%H:%M} "
                    "en Cuenca. Elige otra fecha."
                ))
        if entrada and salida and salida <= entrada:
            self.add_error("salida", "La salida debe ser posterior a la entrada.")
        return datos



class FiltroReservasForm(forms.Form):
    buscar = forms.CharField(label="Reserva, huésped o habitación", required=False, max_length=100)
    estado = forms.ChoiceField(label="Estado", required=False, choices=[("", "Todos"), *Reserva.ESTADOS])
    llegada = forms.DateField(label="Fecha de entrada", required=False, widget=forms.DateInput(
        format="%Y-%m-%d", attrs={"type": "date"},
    ))

    def aplicar(self, reservas):
        buscar = self.cleaned_data["buscar"]
        if buscar:
            criterios = (
                Q(habitacion__numero__iexact=buscar)
                | Q(huesped__nombres__icontains=buscar)
                | Q(huesped__apellidos__icontains=buscar)
            )
            numero = buscar.lstrip("#")
            if numero.isascii() and numero.isdecimal() and len(numero) <= 18:
                criterios |= Q(pk=int(numero))
            reservas = reservas.filter(criterios)
        if self.cleaned_data["estado"]:
            reservas = reservas.filter(estado=self.cleaned_data["estado"])
        if self.cleaned_data["llegada"]:
            reservas = reservas.filter(fecha_entrada=self.cleaned_data["llegada"])
        return reservas


class PerfilForm(forms.ModelForm):
    class Meta:
        model = Huesped
        fields = ("nombres", "apellidos", "telefono")
        labels = {"telefono": "Teléfono"}
