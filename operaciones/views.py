from django.contrib import messages
from django.urls import reverse
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from usuarios.permisos import rol_requerido
from reservas.consultas import citas_autorizadas
from .models import Estilo, Insumo, Movimiento, ConfiguracionComision, Comision, Cupon
from .forms import (
    EstiloCorteForm,
    InsumoForm,
    ComisionForm,
    MovimientoForm,
    LlegadaForm,
    CuponForm,
)
from .servicios import registrar_movimiento, liquidar_comision, validar_llegada


@rol_requerido("ADMIN")
@require_GET
def panel(request):
    from .gestion import contexto_operaciones
    return render(request, "operaciones/panel.html", contexto_operaciones(request))


@rol_requerido("ADMIN")
@require_http_methods(["GET", "POST"])
def editar(request, tipo, pk=None):
    from config.gestion import regreso
    volver_url = regreso(request, "operaciones:panel")
    modelo, clase, titulo = {
        "estilo": (Estilo, EstiloCorteForm, "Estilo de corte"),
        "insumo": (Insumo, InsumoForm, "Insumo"),
        "comision": (ConfiguracionComision, ComisionForm, "Porcentaje de comisión"),
        "cupon": (Cupon, CuponForm, "Cupón"),
    }[tipo]
    titulos = {"insumo": ("Registrar insumo", "Editar insumo"), "estilo": ("Registrar estilo", "Editar estilo"), "comision": ("Configurar comisión", "Editar porcentaje de comisión"), "cupon": ("Registrar cupón", "Editar cupón")}
    titulo = titulos[tipo][bool(pk)]
    instancia = get_object_or_404(modelo, pk=pk) if pk else modelo()
    form = clase(
        request.POST if request.method == "POST" else None,
        request.FILES or None,
        instance=instancia,
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        except IntegrityError:
            form.add_error(
                None,
                "Los datos cambiaron mientras guardabas. Revisa los valores e intenta de nuevo.",
            )
        else:
            messages.success(request, "Cambios guardados.")
            return redirect(volver_url)
    return render(request, "operaciones/form.html", {"form": form, "titulo": titulo, "volver_url": volver_url, "texto_guardar": "Guardar cambios" if pk else "Guardar"})


@rol_requerido("ADMIN")
@require_http_methods(["GET", "POST"])
def movimiento(request):
    from config.gestion import regreso
    volver_url = regreso(request, "operaciones:panel")
    form = MovimientoForm(request.POST if request.method == "POST" else None, initial={"insumo": request.GET.get("insumo"), "tipo": request.GET.get("tipo", "ENTRADA")})
    if request.method == "POST" and form.is_valid():
        v = form.cleaned_data
        try:
            registrar_movimiento(
                request.user,
                v["insumo"].pk,
                v["tipo"],
                v["cantidad"],
                v["solicitud"],
                v["cita"].pk if v["cita"] else None,
            )
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        else:
            messages.success(request, "Movimiento registrado.")
            return redirect(volver_url)
    return render(
        request,
        "operaciones/form.html",
        {"form": form, "titulo": "Registrar movimiento", "volver_url": volver_url, "texto_guardar": "Registrar movimiento"},
    )


@rol_requerido("ADMIN")
@require_POST
def liquidar(request, pk):
    from config.gestion import regreso
    volver_url = regreso(request, "operaciones:panel")
    get_object_or_404(Comision, pk=pk)
    try:
        liquidar_comision(request.user, pk)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, "Liquidación registrada.")
    return redirect(volver_url)


@rol_requerido("ADMIN", "BARBERO")
@require_http_methods(["GET", "POST"])
def llegada(request, pk):
    from reservas.consultas import regreso_agenda
    from urllib.parse import urlencode
    from .servicios import puede_registrar_llegada
    datos = request.POST if request.method == "POST" else request.GET
    regreso = regreso_agenda(request.user, datos)
    query = "?" + urlencode({"volver":regreso}) if datos.get("volver") else ""
    cita = get_object_or_404(citas_autorizadas(request.user), pk=pk)
    form = LlegadaForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            validar_llegada(request.user, cita.pk, form.cleaned_data["codigo"])
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        else:
            messages.success(request, "Llegada registrada.")
            return redirect(reverse("reservas:gestion_detalle", args=[cita.pk]) + query)
    return render(
        request,
        "operaciones/llegada.html",
        {
            "form": form,
            "titulo": "Registrar llegada",
            "volver_url": reverse("reservas:gestion_detalle", args=[cita.pk]) + query,
            "regreso_agenda": regreso if query else "",
            "cita":cita, "puede_llegada":puede_registrar_llegada(cita, request.user),
        },
    )


@require_GET
def catalogo(request):
    return render(
        request,
        "operaciones/estilos.html",
        {"estilos": Estilo.objects.filter(activo=True)},
    )
