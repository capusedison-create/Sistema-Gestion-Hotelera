from .models import Habitacion, MovimientoHotel, Pago, Reserva


def guardar_desde_gestion(form, objeto, usuario, creado):
    if isinstance(objeto, (Pago, Reserva)):
        objeto.save(usuario=usuario)
    else:
        objeto.save()
    registrar_cambio_gestion(form, objeto, usuario, creado)


def registrar_cambio_gestion(form, objeto, usuario, creado):
    if isinstance(objeto, Pago) or (not creado and not form.changed_data):
        return
    if isinstance(objeto, Reserva):
        if not creado:
            anterior = form.initial.get("estado", "")
            if anterior == objeto.estado:
                anterior = ""
            MovimientoHotel.registrar(
                "reserva_editada", reserva=objeto, usuario=usuario, estado_anterior=anterior,
                detalle=campos_editados(form),
            )
        return

    detalle = str(objeto) if isinstance(objeto, Habitacion) else (
        f"{objeto._meta.verbose_name.capitalize()} #{objeto.pk}"
    )
    if not creado:
        detalle += f" · {campos_editados(form)}"
        if isinstance(objeto, Habitacion) and "condicion_operativa" in form.changed_data:
            anterior = dict(Habitacion.CONDICIONES).get(form.initial["condicion_operativa"], "")
            detalle += f" · {anterior} → {objeto.get_condicion_operativa_display()}"
    MovimientoHotel.registrar(
        "registro_creado" if creado else "registro_editado", usuario=usuario, detalle=detalle,
    )


def campos_editados(form):
    return "Campos: " + ", ".join(str(form[campo].label) for campo in form.changed_data)
