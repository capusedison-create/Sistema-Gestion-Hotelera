from django.contrib.auth.views import LogoutView
from django.urls import path
from django.views.generic import TemplateView

from . import compra, gestion, operaciones, reportes, views

app_name = "hotel"

urlpatterns = [
    path("reservas/<int:pk>/operar/", operaciones.operar, name="operar"),
    path("", views.inicio, name="inicio"),
    path("disponibilidad/", views.disponibilidad, name="disponibilidad"),
    path("consultar-reserva/", compra.buscar_reserva, name="buscar_reserva"),
    path("reservar-grupo/", compra.confirmar_reserva, name="confirmar_grupo"),
    path("reservar/<int:habitacion_id>/", compra.confirmar_reserva, name="confirmar_reserva"),
    path("ingresar/", views.AccesoView.as_view(), name="ingresar"),
    path("registro/", views.registro, name="registro"),
    path(
        "registro/completo/",
        TemplateView.as_view(template_name="hotel/registro_listo.html"),
        name="registro_listo",
    ),
    path("salir/", LogoutView.as_view(), name="salir"),
    path("cuenta/", views.destino, name="destino"),
    path("mi-cuenta/", views.mi_cuenta, name="mi_cuenta"),
    path("mi-cuenta/perfil/", views.perfil, name="perfil"),
    path("mi-cuenta/contrasena/", views.ContrasenaView.as_view(), name="contrasena"),
    path("mi-cuenta/reservas/<int:reserva_id>/", views.detalle_reserva, name="detalle_reserva"),
    path("gestion/", views.gestion, name="gestion"),
    path("gestion/reportes/", reportes.reporte, name="reporte"),
    path("gestion/historial/", reportes.historial, name="historial"),
    path("gestion/reservas/<int:pk>/pago-conjunto/", gestion.pago_conjunto, name="pago_conjunto"),
    path("gestion/<slug:modulo>/", gestion.listado, name="gestion_listado"),
    path("gestion/<slug:modulo>/nuevo/", gestion.formulario, name="gestion_crear"),
    path("gestion/<slug:modulo>/<int:pk>/editar/", gestion.formulario, name="gestion_editar"),
    path("habitaciones/", views.lista_habitaciones, name="lista_habitaciones"),
    path("huespedes/", views.lista_huespedes, name="lista_huespedes"),
    path("reservas/", views.lista_reservas, name="lista_reservas"),
]
