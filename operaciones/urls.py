from django.urls import path
from . import views, clientes

app_name = "operaciones"
urlpatterns = [
    path("", views.panel, name="panel"),
    path("estilos/", views.catalogo, name="estilos"),
    path("movimiento/", views.movimiento, name="movimiento"),
    path("comision/<int:pk>/liquidar/", views.liquidar, name="liquidar"),
    path("llegada/<uuid:pk>/", views.llegada, name="llegada"),
]
for tipo in ("estilo", "insumo", "comision", "cupon"):
    urlpatterns += [
        path(f"{tipo}/nuevo/", views.editar, {"tipo": tipo}, name=f"{tipo}_crear"),
        path(f"{tipo}/<int:pk>/", views.editar, {"tipo": tipo}, name=f"{tipo}_editar"),
    ]

urlpatterns += [
    path("preferencias/", clientes.preferencias, name="preferencias"),
    path("espera/", clientes.espera, name="espera"),
    path("espera/<int:pk>/", clientes.actualizar_espera, name="actualizar_espera"),
    path("espera/<int:pk>/retirar/", clientes.cancelar_espera, name="cancelar_espera"),
    path("reprogramar/<uuid:pk>/", clientes.cambiar_horario, name="reprogramar"),
    path("resena/<uuid:pk>/", clientes.resena, name="resena"),
    path("barberos/", clientes.barberos, name="barberos"),
]

from .reportes import reservas_pdf

urlpatterns += [path("reporte/", reservas_pdf, name="reporte")]
