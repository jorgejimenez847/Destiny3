from urllib.parse import urlsplit, urlencode
from django.http import QueryDict
from django.urls import reverse

CLAVES = (
    "seccion",
    "q",
    "activo",
    "reposicion",
    "desde",
    "hasta",
    "barbero",
    "cliente",
    "servicio",
    "estado",
    "finanzas",
    "liquidacion",
    "insumo",
    "tipo",
    "pagina",
    "mov_pagina",
    "com_pagina",
)


def regreso(request, nombre):
    base = reverse(nombre)
    datos = request.POST if request.method == "POST" else request.GET
    try:
        url = urlsplit(datos.get("volver", ""))
    except ValueError:
        return base
    if url.scheme or url.netloc or url.path != base or url.fragment:
        return base
    originales = QueryDict(url.query)
    limpios = QueryDict(mutable=True)
    for clave in CLAVES:
        valor = originales.get(clave)
        if valor is not None and len(valor) <= 100:
            limpios[clave] = valor
    return base + ("?" + limpios.urlencode() if limpios else "")


def enlace_volver(url):
    return urlencode({"volver": url})
