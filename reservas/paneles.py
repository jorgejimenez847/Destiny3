from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from usuarios.permisos import rol_requerido
from .consultas import citas_autorizadas, contexto_agenda, regreso_agenda, motivo_bloqueo_atencion
from django.urls import reverse
from urllib.parse import urlencode
from .forms import EstadoCitaForm
from .servicios import cambiar_estado_operativo, estados_operativos_permitidos


@rol_requerido("ADMIN")
@require_GET
def gestion(request):
    return render(
        request, "reservas/gestion.html", contexto_agenda(request.user, request.GET)
    )


def _contexto(cita, actor, form=None, parametros=None):
    opciones = estados_operativos_permitidos(cita, actor)
    if form is not None:
        form.fields["estado"].choices = opciones
    from operaciones.servicios import puede_registrar_llegada

    regreso = regreso_agenda(actor, parametros)
    query = (
        urlencode({"volver": regreso})
        if parametros and parametros.get("volver")
        else ""
    )
    return {
        "volver_url": regreso,
        "volver_query": query,
        "regreso_agenda": regreso if query else "",
        "puede_llegada": puede_registrar_llegada(cita, actor),
        "motivo_bloqueo": motivo_bloqueo_atencion(cita, actor) if not opciones else "",
        "cita": cita,
        "pago": cita.pago,
        "opciones": opciones,
        "form": form if form is not None else EstadoCitaForm(opciones=opciones),
    }


@rol_requerido("ADMIN", "BARBERO")
@require_GET
def detalle(request, pk):
    cita = get_object_or_404(
        citas_autorizadas(request.user).prefetch_related("eventos__actor"), pk=pk
    )
    return render(
        request,
        (
            "reservas/detalle_barbero.html"
            if request.user.rol == "BARBERO"
            else "reservas/gestion_detalle.html"
        ),
        _contexto(cita, request.user, parametros=request.GET),
    )


@rol_requerido("ADMIN", "BARBERO")
@require_POST
def estado(request, pk):
    cita = get_object_or_404(
        citas_autorizadas(request.user).prefetch_related("eventos__actor"), pk=pk
    )
    form = EstadoCitaForm(
        request.POST, opciones=estados_operativos_permitidos(cita, request.user)
    )
    if form.is_valid():
        try:
            cambiar_estado_operativo(cita.pk, form.cleaned_data["estado"], request.user)
        except ValidationError as exc:
            cita.refresh_from_db()
            form.add_error(None, "; ".join(exc.messages))
        else:
            messages.success(request, "Estado de la cita actualizado.")
            regreso = regreso_agenda(request.user, request.POST)
            query = (
                "?" + urlencode({"volver": regreso})
                if request.POST.get("volver")
                else ""
            )
            return redirect(reverse("reservas:gestion_detalle", args=[cita.pk]) + query)
    return render(
        request,
        (
            "reservas/detalle_barbero.html"
            if request.user.rol == "BARBERO"
            else "reservas/gestion_detalle.html"
        ),
        _contexto(cita, request.user, form, parametros=request.POST),
        status=400,
    )


@rol_requerido("ADMIN")
@require_POST
def revisar_reembolso(request, pk):
    from .servicios import reconciliar_reembolso

    get_object_or_404(citas_autorizadas(request.user), pk=pk)
    try:
        reconciliar_reembolso(pk, request.user)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.info(request, "Consulta realizada. Revisa el estado de la devolución.")
    regreso = regreso_agenda(request.user, request.POST)
    query = "?" + urlencode({"volver":regreso}) if request.POST.get("volver") else ""
    return redirect(reverse("reservas:gestion_detalle",args=[pk])+query)
