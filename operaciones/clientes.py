from django.contrib import messages
from django.urls import reverse
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from usuarios.permisos import rol_requerido
from reservas.models import Cita
from barberos.models import PerfilBarbero
from .models import Preferencia, Espera, Resena
from .forms import PreferenciaForm, EsperaForm, ReprogramacionForm, ResenaForm
from .servicios import reprogramar, guardar_resena


@rol_requerido("CLIENTE")
@require_http_methods(["GET", "POST"])
def preferencias(request):
    registro, _ = Preferencia.objects.get_or_create(cliente=request.user)
    form = PreferenciaForm(
        request.POST if request.method == "POST" else None, instance=registro
    )
    if request.method == "POST" and request.POST.get("accion") == "limpiar":
        registro.barberos.clear()
        registro.servicios.clear()
        messages.success(request, "Preferencias eliminadas.")
        return redirect("operaciones:preferencias")
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Preferencias guardadas.")
        return redirect("usuarios:panel_cliente")
    return render(
        request,
        "operaciones/preferencias.html",
        {
            "form": form,
            "titulo": "Mis preferencias",
            "volver": "usuarios:panel_cliente",
        },
    )


@rol_requerido("CLIENTE", "ADMIN")
@require_http_methods(["GET", "POST"])
def espera(request):
    from .espera import registrar_espera, actualizar_oportunidades
    from servicios.models import Servicio

    cliente = request.user.rol == "CLIENTE"
    if not cliente:
        from .gestion import contexto_espera
        return render(request, "operaciones/espera_admin.html", contexto_espera(request))
    form = EsperaForm(
        request.POST if request.method == "POST" else None, initial=request.GET.dict()
    )
    if request.method == "POST" and cliente and form.is_valid():
        try:
            registrar_espera(request.user, form.cleaned_data)
        except (ValidationError, IntegrityError) as exc:
            form.add_error(
                None,
                (
                    "; ".join(exc.messages)
                    if isinstance(exc, ValidationError)
                    else "Ya tienes una solicitud activa para ese servicio y fecha."
                ),
            )
        else:
            messages.success(
                request,
                "Solicitud registrada. Consulta aquí o en tu panel las oportunidades disponibles.",
            )
            return redirect("operaciones:espera")
    if cliente:
        actualizar_oportunidades(request.user.pk)
    solicitudes = Espera.objects.select_related(
        "cliente",
        "servicio",
        "estilo",
        "barbero__usuario",
        "oportunidad_barbero__usuario",
    )
    if cliente:
        solicitudes = solicitudes.filter(cliente=request.user)
    perfiles = (
        PerfilBarbero.objects.filter(
            activo=True, usuario__is_active=True, usuario__rol="BARBERO"
        )
        .select_related("usuario")
        .prefetch_related("servicios")
    )
    return render(
        request,
        "operaciones/espera.html",
        {
            "form": form,
            "solicitudes": Paginator(solicitudes, 25).get_page(
                request.GET.get("pagina")
            ),
            "opciones_servicios": list(
                Servicio.objects.filter(activo=True).values("id", "admite_estilo")
            ),
            "opciones_barberos": [
                {
                    "id": p.pk,
                    "nombre": str(p),
                    "servicios": [s.pk for s in p.servicios.all() if s.activo],
                }
                for p in perfiles
            ],
        },
    )


@rol_requerido("ADMIN")
@require_POST
def actualizar_espera(request, pk):
    from .espera import gestionar_espera
    from config.gestion import regreso
    volver_url = regreso(request, "operaciones:espera")
    get_object_or_404(Espera, pk=pk)
    try:
        gestionar_espera(request.user, pk, request.POST.get("estado"))
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, "Solicitud actualizada.")
    return redirect(volver_url)


@rol_requerido("CLIENTE")
@require_POST
def cancelar_espera(request, pk):
    from .espera import retirar_espera

    get_object_or_404(Espera, pk=pk, cliente=request.user)
    try:
        retirar_espera(request.user, pk)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, "Solicitud retirada.")
    return redirect("operaciones:espera")


@rol_requerido("CLIENTE")
@require_http_methods(["GET", "POST"])
def cambiar_horario(request, pk):
    cita = get_object_or_404(Cita, pk=pk, cliente=request.user)
    form = ReprogramacionForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            reprogramar(request.user, cita.pk, **form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        except IntegrityError:
            form.add_error(
                None,
                "Ese horario acaba de ocuparse. Selecciona otro horario disponible.",
            )
        else:
            messages.success(
                request, "Horario actualizado. Conservamos el pago de tu reserva."
            )
            return redirect("reservas:detalle", pk=cita.pk)
    return render(
        request,
        "operaciones/form.html",
        {"form": form, "titulo": "Reprogramar reserva", "volver_url": reverse("reservas:detalle", args=[cita.pk]), "texto_volver": "Volver a mi reserva", "texto_guardar": "Guardar horario"},
    )


@rol_requerido("CLIENTE")
@require_http_methods(["GET", "POST"])
def resena(request, pk):
    cita = get_object_or_404(Cita, pk=pk, cliente=request.user)
    form = ResenaForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            guardar_resena(request.user, cita.pk, **form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        else:
            messages.success(request, "Gracias por compartir tu opinión.")
            return redirect("reservas:detalle", pk=cita.pk)
    return render(
        request,
        "operaciones/form.html",
        {"form": form, "titulo": "Reseñar mi cita", "volver_url": reverse("reservas:detalle", args=[cita.pk]), "texto_volver": "Volver a mi reserva", "texto_guardar": "Enviar reseña"},
    )


@require_GET
def barberos(request):
    perfiles = (
        PerfilBarbero.objects.filter(
            activo=True, usuario__is_active=True, usuario__rol="BARBERO"
        )
        .prefetch_related("servicios")
        .select_related("usuario")
        .annotate(
            promedio=Avg("valoraciones__calificacion"), total=Count("valoraciones")
        )
    )
    return render(request, "operaciones/barberos.html", {"perfiles": perfiles})
