from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.db.models import Q, Sum
from django.db.models.functions import Lower
from django.utils import timezone

from .validadores import validar_documento, validar_nombre, validar_telefono


class TipoHabitacion(models.Model):
    nombre = models.CharField(max_length=50, unique=True)
    capacidad = models.PositiveSmallIntegerField()
    tarifa_base = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    class Meta:
        verbose_name = "tipo de habitación"
        verbose_name_plural = "tipos de habitación"

    def __str__(self):
        return self.nombre


class Habitacion(models.Model):
    CONDICIONES = [
        ("habilitada", "Habilitada"),
        ("mantenimiento", "En mantenimiento"),
        ("retirada", "Retirada"),
    ]

    numero = models.CharField(
        max_length=10, unique=True,
        validators=[RegexValidator(r"\A[0-9]+\Z", "Usa solo dígitos para el número de habitación.")],
    )
    tipo = models.ForeignKey(
        TipoHabitacion,
        on_delete=models.PROTECT,
        related_name="habitaciones",
    )
    condicion_operativa = models.CharField(
        max_length=20,
        choices=CONDICIONES,
        default="habilitada",
    )

    class Meta:
        verbose_name = "habitación"
        verbose_name_plural = "habitaciones"

    def __str__(self):
        return f"Habitación {self.numero}"


class Huesped(models.Model):
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="huesped",
    )
    documento = models.CharField(
        max_length=30, unique=True, validators=[validar_documento],
    )
    nombres = models.CharField(max_length=100, validators=[validar_nombre])
    apellidos = models.CharField(max_length=100, validators=[validar_nombre])
    telefono = models.CharField(max_length=25, validators=[validar_telefono])
    correo = models.EmailField(max_length=254, blank=True)

    class Meta:
        verbose_name = "huésped"
        verbose_name_plural = "huéspedes"
        constraints = [
            # Reglas básicas de SQLite para las escrituras directas.
            *[
                models.CheckConstraint(
                    name=f"hotel_{campo}_formato_basico",
                    condition=(
                        models.lookups.GreaterThan(
                            models.functions.Length(models.functions.Trim(campo)),
                            models.Value(0),
                        )
                        & ~models.Func(
                            models.Value("*[^ A-Za-z'\u0080-\U0010ffff-]*"),
                            models.F(campo),
                            function="GLOB",
                            output_field=models.BooleanField(),
                        )
                    ),
                )
                for campo in ("nombres", "apellidos")
            ],
            models.UniqueConstraint(
                Lower("documento"), name="hotel_documento_unico_sin_mayusculas",
            ),
        ]

    def __str__(self):
        return f"{self.nombres} {self.apellidos}"


class Reserva(models.Model):
    LIBRES = ("cancelada", "vencida", "ausente", "finalizada")
    ESTADOS_OCUPACION = ("confirmada", "alojada", "finalizada")
    PLAZO_PAGO = timedelta(hours=24)
    PLAZO_REVISION = timedelta(hours=24)
    ZONA = ZoneInfo("America/Guayaquil")
    ESTADOS = [
        ("pendiente", "Pendiente de pago"),
        ("revision", "Pago en revisión"),
        ("vencida", "Vencida"),
        ("ausente", "No se presentó"),
        ("alojada", "En estancia"),
        ("confirmada", "Confirmada"),
        ("cancelada", "Cancelada"),
        ("finalizada", "Finalizada"),
    ]

    huesped = models.ForeignKey(
        Huesped,
        on_delete=models.PROTECT,
        related_name="reservas",
    )
    habitacion = models.ForeignKey(
        Habitacion,
        on_delete=models.PROTECT,
        related_name="reservas",
    )
    fecha_entrada = models.DateField()
    fecha_salida = models.DateField()
    estado = models.CharField(
        max_length=20,
        choices=ESTADOS,
        default="pendiente",
    )
    tarifa_noche_acordada = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    reserva_principal = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True,
        related_name="habitaciones_adicionales", editable=False,
    )
    personas = models.PositiveSmallIntegerField(null=True, editable=False)
    solicitud_web = models.UUIDField(null=True, unique=True, editable=False)
    codigo_invitado = models.UUIDField(null=True, unique=True, editable=False)
    vence = models.DateTimeField(null=True, editable=False)
    llegada_prevista = models.DateTimeField(null=True, editable=False)
    pago_completo = models.BooleanField(default=False, editable=False)
    revision_hasta = models.DateTimeField(null=True, editable=False)
    referencia = models.CharField(max_length=90, blank=True, editable=False)
    cargo_final = models.DecimalField(max_digits=12, decimal_places=2, null=True, editable=False)
    devuelto_el = models.DateTimeField(null=True, editable=False)

    entrada_real = models.DateTimeField(null=True, editable=False)
    salida_real = models.DateTimeField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["habitacion"],
                condition=Q(estado="alojada"),
                name="hotel_una_estancia_por_habitacion",
            ),
            models.CheckConstraint(
                condition=~Q(estado="revision") | Q(revision_hasta__isnull=False),
                name="hotel_revision_tiene_plazo",
            ),
            models.UniqueConstraint(
                fields=["reserva_principal", "habitacion"], name="hotel_habitacion_unica_en_conjunta",
            ),
        ]

    @staticmethod
    def plazos_vencidos(ahora):
        return (
            Q(estado="pendiente", vence__lte=ahora)
            | Q(estado="revision", revision_hasta__lte=ahora)
        )

    @classmethod
    @transaction.atomic
    def caducar(cls, ahora=None):
        ahora = ahora or timezone.now()
        vencidas = cls.objects.select_for_update().filter(cls.plazos_vencidos(ahora))
        for reserva in vencidas:
            anterior = reserva.estado
            reserva.estado = "vencida"
            reserva.cargo_final = Decimal("0.00")
            reserva.save(update_fields=["estado", "cargo_final"])
            MovimientoHotel.registrar(
                "transferencia_vencida" if anterior == "revision" else "reserva_vencida",
                reserva=reserva, estado_anterior=anterior,
                detalle="La habitación se liberó al vencer el plazo.",
            )

    @classmethod
    def que_bloquean_habitaciones(cls, entrada, salida, ahora=None, informacion=None):
        ahora = ahora or timezone.now()
        cruces = Q(fecha_entrada__lt=salida, fecha_salida__gt=entrada)
        hora_local = ahora.astimezone(cls.ZONA)
        if entrada == hora_local.date():
            informacion = informacion or InformacionHotel.actual()
            salidas_vencidas = Q(fecha_salida__lt=entrada)
            if hora_local.time() >= informacion.salida:
                salidas_vencidas |= Q(fecha_salida=entrada)
            cruces |= Q(estado="alojada") & salidas_vencidas
        return cls.objects.filter(cruces).exclude(
            estado__in=cls.LIBRES,
        ).exclude(cls.plazos_vencidos(ahora))

    @property
    def orden_id(self):
        return self.reserva_principal_id or self.pk

    @property
    def es_conjunta(self):
        if self.reserva_principal_id:
            return True
        if hasattr(self, "tiene_adicionales"):
            return self.tiene_adicionales
        return bool(self.pk and self.habitaciones_adicionales.exists())

    def componentes(self):
        return Reserva.objects.filter(
            Q(pk=self.orden_id) | Q(reserva_principal_id=self.orden_id),
        ).order_by("pk")

    def llegaba_desde(self):
        if self.llegada_prevista:
            return self.llegada_prevista
        return InformacionHotel.actual().llegada_en(self.fecha_entrada)

    def preparar_plazo(self, ahora):
        if self.reserva_principal_id:
            self.llegada_prevista = self.reserva_principal.llegada_prevista
            self.vence = self.reserva_principal.vence
            return
        self.llegada_prevista = InformacionHotel.actual().llegada_en(self.fecha_entrada)
        self.vence = min(self.llegada_prevista, ahora + self.PLAZO_PAGO)

    @transaction.atomic
    def save(self, *args, usuario=None, **kwargs):
        nueva = self._state.adding
        if nueva and self.estado == "pendiente":
            ahora = timezone.now()
            self.preparar_plazo(ahora)
            if self.vence <= ahora:
                raise ValidationError({"fecha_entrada": "Ya pasó la hora límite para reservar en esa fecha."})
        super().save(*args, **kwargs)
        if nueva:
            MovimientoHotel.registrar(
                "reserva_creada", usuario=usuario, reserva=self,
                detalle=f"{self.habitacion} · {self.fecha_entrada:%d/%m/%Y} al {self.fecha_salida:%d/%m/%Y}",
            )

    def importe_inicial(self):
        return self.total() if self.pago_completo else self.tarifa_noche_acordada

    def devolucion(self):
        if self.cargo_final is None:
            return Decimal("0")
        return max(Decimal("0"), self.pagado() - self.cargo_final)

    def total(self):
        noches = (self.fecha_salida - self.fecha_entrada).days
        return noches * self.tarifa_noche_acordada

    def pagado(self):
        if hasattr(self, "importe_pagado"):
            return self.importe_pagado or Decimal("0.00")
        return self.pagos.aggregate(
            suma=Sum("monto")
        )["suma"] or Decimal("0.00")

    def saldo(self):
        cargo = self.total() if self.cargo_final is None else self.cargo_final
        return max(Decimal("0"), cargo - self.pagado())

    def __str__(self):
        return f"Reserva {self.pk} - {self.huesped}"

    def clean(self):
        super().clean()
        errores = {}

        if self._state.adding and self.estado != "pendiente":
            errores["estado"] = "Primero registra la solicitud pendiente de pago."
        ahora = timezone.now()
        if self._state.adding and self.fecha_entrada:
            self.preparar_plazo(ahora)
            if self.vence <= ahora:
                errores["fecha_entrada"] = "Ya pasó la hora límite para reservar en esa fecha."

        # La salida debe ser posterior a la entrada.
        if self.fecha_entrada and self.fecha_salida:
            if self.fecha_salida <= self.fecha_entrada:
                errores["fecha_salida"] = (
                    "La salida debe ser posterior a la entrada."
                )

        # La tarifa debe ser positiva.
        if self.tarifa_noche_acordada is not None:
            if self.tarifa_noche_acordada <= 0:
                errores["tarifa_noche_acordada"] = (
                    "La tarifa debe ser mayor que cero."
                )

        # No confirmar reservas en habitaciones en mantenimiento.
        if (
            self.estado in ("pendiente", "revision", "confirmada", "alojada")
            and self.habitacion_id
            and self.habitacion.condicion_operativa != "habilitada"
        ):
            errores["habitacion"] = (
                "La habitación no está habilitada para reservas."
            )

        # Evitar reservas cruzadas para una misma habitación.
        if (
            self.habitacion_id
            and self.fecha_entrada
            and self.fecha_salida
            and self.fecha_salida > self.fecha_entrada
            and self.estado not in self.LIBRES
        ):
            reservas_cruzadas = Reserva.que_bloquean_habitaciones(
                self.fecha_entrada, self.fecha_salida, ahora,
            ).filter(habitacion_id=self.habitacion_id)

            # Al editar, no comparar la reserva consigo misma.
            if self.pk:
                reservas_cruzadas = reservas_cruzadas.exclude(
                    pk=self.pk
                )

            if reservas_cruzadas.exists():
                errores["habitacion"] = (
                    "La habitación ya tiene una reserva "
                    "en esas fechas."
                )

        # No reducir el total por debajo de lo ya pagado.
        if (
            self.pk
            and self.fecha_entrada
            and self.fecha_salida
            and self.fecha_salida > self.fecha_entrada
            and self.tarifa_noche_acordada is not None
            and self.tarifa_noche_acordada > 0
        ):
            if self.total() < self.pagado():
                errores["tarifa_noche_acordada"] = (
                    "El total de la reserva no puede ser menor "
                    "que el importe ya pagado."
                )

        if self.pk and self.estado == "cancelada":
            estaba_cancelada = Reserva.objects.filter(pk=self.pk, estado="cancelada").exists()
            if not estaba_cancelada and self.pagos.exists():
                errores["estado"] = "Esta reserva tiene pagos registrados. Resuelve los pagos antes de cancelarla."

        if errores:
            raise ValidationError(errores)


class Pago(models.Model):
    simulado = models.BooleanField(default=False, editable=False)
    clave_operacion = models.UUIDField(null=True, unique=True, editable=False)
    METODOS = [
        ("efectivo", "Efectivo"),
        ("transferencia", "Transferencia"),
        ("tarjeta", "Tarjeta"),
    ]

    reserva = models.ForeignKey(
        Reserva,
        on_delete=models.PROTECT,
        related_name="pagos",
    )
    fecha = models.DateTimeField(auto_now_add=True)
    monto = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )
    metodo = models.CharField(
        max_length=20,
        choices=METODOS,
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(monto__gt=0), name="hotel_pago_monto_positivo"),
            models.CheckConstraint(
                condition=models.Q(metodo__in=("efectivo", "transferencia", "tarjeta")),
                name="hotel_pago_metodo_valido",
            ),
        ]

    def __str__(self):
        return f"Pago {self.pk} - Reserva {self.reserva_id}"

    def metodo_mostrado(self):
        metodo = self.get_metodo_display()
        return f"{metodo} de prueba" if self.simulado else metodo

    def clean(self):
        super().clean()

        if self.monto is None:
            return
        if not isinstance(self.monto, Decimal) or not self.monto.is_finite():
            raise ValidationError({"monto": "Introduce un importe válido."})

        # El pago debe ser positivo.
        if self.monto <= 0:
            raise ValidationError({
                "monto": "El pago debe ser mayor que cero."
            })

        if not self.reserva_id:
            return

        if self.pk and Pago.objects.filter(pk=self.pk).exclude(reserva_id=self.reserva_id).exists():
            raise ValidationError({"reserva": "Un pago registrado no puede cambiar de reserva."})

        reserva = self.reserva

        # No registrar pagos para reservas canceladas.
        if reserva.estado == "cancelada":
            raise ValidationError({
                "reserva": (
                    "No se pueden registrar pagos "
                    "para una reserva cancelada."
                )
            })

        limite = reserva.revision_hasta if reserva.estado == "revision" else reserva.vence
        if reserva.estado in Reserva.LIBRES or (
            reserva.estado in ("pendiente", "revision") and limite and limite <= timezone.now()
        ):
            raise ValidationError({"reserva": "La reserva ya está cerrada o vencida."})
        if reserva.estado == "revision" and self.metodo != "transferencia":
            raise ValidationError({"metodo": "Para verificar esa referencia, registra un pago por transferencia."})
        if self.pk and reserva.vence:
            raise ValidationError("Los pagos verificados se conservan en el historial.")
        if reserva.estado in ("pendiente", "revision"):
            if reserva.habitacion.condicion_operativa != "habilitada":
                raise ValidationError({"reserva": "La habitación está fuera de servicio. Revisa la reserva antes de cobrar."})
            if self.monto < reserva.tarifa_noche_acordada:
                raise ValidationError({"monto": "El primer abono debe cubrir al menos una noche."})

        total = reserva.total()
        otros_pagos = reserva.pagos.all()

        # Al editar, excluir este pago para no contarlo dos veces.
        if self.pk:
            otros_pagos = otros_pagos.exclude(pk=self.pk)

        pagado = otros_pagos.aggregate(
            suma=Sum("monto")
        )["suma"] or Decimal("0.00")

        saldo = total - pagado

        if self.monto > saldo:
            raise ValidationError({
                "monto": (
                    "El pago supera el saldo pendiente: "
                    f"{saldo:.2f}."
                )
            })


    @transaction.atomic
    def save(self, *args, usuario=None, reparto_conjunto=False, **kwargs):
        if self.reserva_id:
            self.reserva = Reserva.objects.select_for_update().get(pk=self.reserva_id)
            if not reparto_conjunto and self.reserva.es_conjunta:
                raise ValidationError("Registra el pago desde la reserva conjunta para aplicarlo a sus habitaciones.")
        anterior = self.reserva.estado if self.reserva_id else ""
        previo = None if self._state.adding else Pago.objects.get(pk=self.pk)
        self.full_clean()
        super().save(*args, **kwargs)
        if anterior in ("pendiente", "revision"):
            self.reserva.estado = "confirmada"
            self.reserva.save(update_fields=["estado"])
        if previo is None or (previo.monto, previo.metodo) != (self.monto, self.metodo):
            detalle = f"Pago #{self.pk} · {self.metodo_mostrado()} · USD {self.monto:.2f}"
            if previo:
                detalle += f" (antes: {previo.metodo_mostrado()}, USD {previo.monto:.2f})"
            MovimientoHotel.registrar(
                "pago_editado" if previo else "pago_registrado", usuario=usuario,
                reserva=self.reserva, estado_anterior=anterior if anterior != self.reserva.estado else "",
                detalle=detalle,
            )


class InformacionHotel(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    descripcion = models.TextField(default=(
        "Hotel Oliva es un hotel boutique en el centro histórico de Cuenca. "
        "Descansa después de recorrer sus plazas, cafés y calles patrimoniales."
    ))
    direccion = models.CharField(max_length=180, default="Pasaje del Olivo 120, Centro Histórico")
    ciudad = models.CharField(max_length=100, default="Cuenca, Ecuador")
    correo = models.EmailField(default="reservas@hoteloliva.example")
    entrada = models.TimeField(default="15:00")
    salida = models.TimeField(default="12:00")
    servicios = models.TextField(
        default="Wi-Fi en habitaciones\nDesayuno continental\nGuardaequipaje",
        help_text="Escribe un servicio por línea.",
    )
    datos_ilustrativos = models.BooleanField(default=True, verbose_name="datos ilustrativos")

    class Meta:
        verbose_name = "información del hotel"
        verbose_name_plural = "información del hotel"
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="hotel_una_ficha_publica"),
        ]

    def __str__(self):
        return "Información de Hotel Oliva"

    @classmethod
    def actual(cls):
        return cls.objects.first() or cls(entrada=time(15), salida=time(12))

    def llegada_en(self, fecha):
        return datetime.combine(fecha, self.entrada, Reserva.ZONA)

    @property
    def lista_servicios(self):
        return [linea.strip() for linea in self.servicios.splitlines() if linea.strip()]



class MovimientoHotel(models.Model):
    ACCIONES = [
        ("reserva_creada", "Reserva creada"),
        ("reserva_editada", "Reserva editada"),
        ("pago_registrado", "Pago registrado"),
        ("pago_editado", "Pago editado"),
        ("transferencia_informada", "Transferencia informada"),
        ("transferencia_rechazada", "Transferencia rechazada"),
        ("transferencia_vencida", "Transferencia vencida"),
        ("reserva_vencida", "Apartado vencido"),
        ("reserva_cancelada", "Reserva cancelada"),
        ("entrada", "Entrada registrada"),
        ("salida", "Salida registrada"),
        ("ausencia", "Huésped no se presentó"),
        ("devolucion", "Devolución registrada"),
        ("registro_creado", "Registro de gestión creado"),
        ("registro_editado", "Registro de gestión editado"),
    ]
    ORIGENES = [
        ("personal", "Personal"),
        ("cliente", "Cliente"),
        ("invitado", "Invitado"),
        ("sistema", "Sistema"),
    ]

    fecha = models.DateTimeField(auto_now_add=True, db_index=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, editable=False, on_delete=models.SET_NULL,
    )
    reserva = models.ForeignKey(
        Reserva, null=True, editable=False, on_delete=models.PROTECT, related_name="historial",
    )
    origen = models.CharField(max_length=10, choices=ORIGENES)
    accion = models.CharField(max_length=25, choices=ACCIONES)
    estado_anterior = models.CharField(max_length=20, blank=True, choices=Reserva.ESTADOS)
    estado_nuevo = models.CharField(max_length=20, blank=True, choices=Reserva.ESTADOS)
    detalle = models.TextField(blank=True)

    class Meta:
        ordering = ("-fecha", "-pk")
        default_permissions = ("view",)
        verbose_name_plural = "movimientos del hotel"

    @classmethod
    def registrar(cls, accion, *, usuario=None, reserva=None, estado_anterior="", detalle=""):
        if usuario is None:
            origen = "sistema"
        elif not usuario.is_authenticated:
            origen = "invitado"
            usuario = None
        else:
            origen = "personal" if usuario.is_staff else "cliente"
        return cls.objects.create(
            usuario=usuario, reserva=reserva, origen=origen, accion=accion,
            estado_anterior=estado_anterior, estado_nuevo=reserva.estado if reserva else "",
            detalle=detalle,
        )
