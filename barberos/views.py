from urllib.parse import urlencode
from django.urls import reverse
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from usuarios.models import Usuario
from usuarios.permisos import rol_requerido
from .forms import BloqueoForm, FiltroBarberosForm, HorarioForm, PerfilForm
from .models import Bloqueo, Horario, PerfilBarbero
from config.gestion import regreso, enlace_volver


def _navegacion_perfil(request, perfil=None):
    listado = regreso(request, "barberos:gestion")
    datos = request.POST if request.method == "POST" else request.GET
    query = "?" + enlace_volver(listado) if datos.get("volver") else ""
    detalle_url = reverse("barberos:detalle", args=[perfil.pk]) + query if perfil and perfil.pk else listado
    return {"listado_url": listado, "volver_parametro": enlace_volver(listado), "regreso_barberos": listado, "volver_url": detalle_url}


@rol_requerido(Usuario.Rol.ADMIN)
@require_http_methods(["GET"])
def gestion(request):
    perfiles = PerfilBarbero.objects.select_related("usuario").prefetch_related("servicios")
    form = FiltroBarberosForm(request.GET)
    if form.is_valid():
        datos = form.cleaned_data
        if datos["q"]:
            perfiles = perfiles.filter(
                Q(usuario__username__icontains=datos["q"]) | Q(usuario__first_name__icontains=datos["q"])
                | Q(usuario__last_name__icontains=datos["q"]) | Q(especialidad__icontains=datos["q"])
            )
        if datos["activo"]:
            perfiles = perfiles.filter(activo=datos["activo"] == "si")
        if datos["servicio"]:
            perfiles = perfiles.filter(servicios=datos["servicio"])
    else:
        perfiles = perfiles.none()
    return render(request, "barberos/gestion.html", {"perfiles": perfiles, "filtros": form, "volver_parametro": enlace_volver(request.get_full_path())})


@rol_requerido(Usuario.Rol.ADMIN)
@require_http_methods(["GET", "POST"])
def perfil_form(request, pk=None):
    perfil = get_object_or_404(PerfilBarbero, pk=pk) if pk else PerfilBarbero()
    form = PerfilForm(request.POST if request.method == "POST" else None, instance=perfil)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                perfil = form.save()
        except (ValidationError, IntegrityError):
            form.add_error(None, "No se pudo guardar. Verifica el usuario y vuelve a intentarlo.")
        else:
            messages.success(request, "Perfil guardado correctamente.")
            return redirect(_navegacion_perfil(request, perfil)["volver_url"])
    return render(request, "barberos/form.html", {"form": form, "titulo": "Editar perfil" if pk else "Nuevo perfil de barbero", "texto_guardar": "Guardar cambios" if pk else "Guardar", "volver": "barberos:gestion", **_navegacion_perfil(request, perfil)})


@login_required
def detalle(request, pk):
    perfil = get_object_or_404(PerfilBarbero.objects.select_related("usuario"), pk=pk)
    if request.user.rol != Usuario.Rol.ADMIN and not (
        request.user.rol == Usuario.Rol.BARBERO and perfil.usuario_id == request.user.pk):
        raise PermissionDenied
    return render(request, "barberos/detalle.html" if request.user.rol == Usuario.Rol.ADMIN else "barberos/perfil_propio.html", {"perfil": perfil,
        "horarios": perfil.horario_set.all(), "bloqueos": perfil.bloqueo_set.all(),
        "gestiona": request.user.rol == Usuario.Rol.ADMIN, **_navegacion_perfil(request, perfil)})


@rol_requerido(Usuario.Rol.BARBERO)
def mi_perfil(request):
    perfil = PerfilBarbero.objects.filter(usuario=request.user).first()
    if perfil:
        return redirect("barberos:detalle", pk=perfil.pk)
    return render(request, "barberos/sin_perfil.html")


@rol_requerido(Usuario.Rol.ADMIN)
@require_http_methods(["GET", "POST"])
def agenda_form(request, pk, tipo, item=None):
    perfil = get_object_or_404(PerfilBarbero, pk=pk)
    modelo, formulario, etiqueta = (Horario, HorarioForm, "horario") if tipo == "horario" else (Bloqueo, BloqueoForm, "bloqueo")
    instancia = get_object_or_404(modelo, pk=item, barbero=perfil) if item else modelo(barbero=perfil)
    form = formulario(request.POST if request.method == "POST" else None, instance=instancia)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        except IntegrityError:
            form.add_error(None, "La agenda cambió mientras guardabas. Revisa los datos y vuelve a intentar.")
        else:
            messages.success(request, f"{etiqueta.capitalize()} guardado correctamente.")
            return redirect(_navegacion_perfil(request, perfil)["volver_url"])
    return render(request, "barberos/form.html", {"form": form,
        "titulo": ("Editar " if item else "Añadir ") + etiqueta, "texto_guardar": "Guardar cambios" if item else "Guardar", "perfil": perfil, **_navegacion_perfil(request, perfil)})


@rol_requerido(Usuario.Rol.ADMIN)
@require_http_methods(["GET", "POST"])
def agenda_eliminar(request, pk, tipo, item):
    perfil = get_object_or_404(PerfilBarbero, pk=pk)
    modelo = Horario if tipo == "horario" else Bloqueo
    instancia = get_object_or_404(modelo, pk=item, barbero=perfil)
    if request.method == "POST":
        try:
            with transaction.atomic():
                PerfilBarbero.objects.select_for_update().get(pk=perfil.pk)
                instancia.delete()
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        else:
            messages.success(request, "Registro eliminado correctamente.")
        return redirect(_navegacion_perfil(request, perfil)["volver_url"])
    return render(request, "barberos/confirmar.html", {"objeto": instancia, "perfil": perfil, **_navegacion_perfil(request, perfil)})


@require_http_methods(["GET"])
def disponibilidad(request):
    if request.user.is_authenticated and request.user.rol == "BARBERO":
        return redirect("usuarios:panel_barbero")
    from .forms import DisponibilidadForm
    from .disponibilidad import calcular_disponibilidad
    from servicios.models import Servicio

    if request.user.is_authenticated and request.user.rol == "ADMIN":
        from .forms import DisponibilidadGestionForm
        form = DisponibilidadGestionForm(request.GET if "fecha" in request.GET else None, initial=request.GET.dict())
        franjas = None
        if form.is_bound and form.is_valid():
            try:
                franjas = calcular_disponibilidad(form.cleaned_data["barbero"],form.cleaned_data["servicio"],form.cleaned_data["fecha"])
            except ValidationError as exc:
                form.add_error(None,"; ".join(exc.messages))
        perfiles = PerfilBarbero.objects.filter(activo=True,usuario__is_active=True,usuario__rol="BARBERO").select_related("usuario").prefetch_related("servicios")
        from servicios.models import Servicio
        return render(request,"barberos/disponibilidad_gestion.html",{"form":form,"franjas":franjas,
            "opciones_servicios":list(Servicio.objects.filter(activo=True).values("id","admite_estilo")),
            "opciones_barberos":[{"id":p.pk,"nombre":str(p),"servicios":[s.pk for s in p.servicios.all() if s.activo]} for p in perfiles]})
    inicial = request.GET.dict()
    if (
        request.user.is_authenticated
        and request.user.rol == "CLIENTE"
        and not inicial
    ):
        from operaciones.models import Preferencia

        preferencia = Preferencia.objects.filter(cliente=request.user).first()
        if preferencia:
            servicio = preferencia.servicios.filter(activo=True).first()
            if servicio:
                inicial["servicio"] = servicio.pk
                favorito = preferencia.barberos.filter(
                    activo=True,
                    usuario__is_active=True,
                    usuario__rol="BARBERO",
                    servicios=servicio,
                ).first()
                if favorito:
                    inicial.setdefault("barbero", favorito.pk)
    form = DisponibilidadForm(
        request.GET if "fecha" in request.GET else None,
        initial=inicial if "fecha" not in request.GET else None,
        cliente=request.user,
    )
    franjas = None
    if form.is_bound and form.is_valid():
        try:
            franjas = calcular_disponibilidad(
                form.cleaned_data["barbero"],
                form.cleaned_data["servicio"],
                form.cleaned_data["fecha"],
            )
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
    if franjas is not None:
        datos = form.cleaned_data
        franjas = [
            {
                "inicio": f.inicio,
                "fin": f.fin,
                "url_resumen": reverse("reservas:resumen")
                + "?"
                + urlencode(
                    {
                        "servicio": datos["servicio"].pk,
                        "barbero": datos["barbero"].pk,
                        "estilo": datos["estilo"].pk if datos.get("estilo") else "",
                        "cupon": datos.get("cupon", ""),
                        "inicio": f.inicio.isoformat(),
                    }
                ),
            }
            for f in franjas
        ]
    perfiles = (
        PerfilBarbero.objects.filter(
            activo=True, usuario__is_active=True, usuario__rol="BARBERO"
        )
        .select_related("usuario")
        .prefetch_related("servicios")
    )
    favoritos = set(form.barberos_favoritos)
    perfiles = sorted(perfiles, key=lambda p: (p.pk not in favoritos, str(p).casefold()))
    opciones = [
        {
            "id": p.pk,
            "nombre": str(p) + (" (favorito)" if p.pk in favoritos else ""),
            "servicios": [s.pk for s in p.servicios.all() if s.activo],
        }
        for p in perfiles
    ]
    return render(
        request,
        "barberos/disponibilidad.html",
        {
            "form": form,
            "franjas": franjas,
            "opciones_barberos": opciones,
            "hay_barberos": PerfilBarbero.objects.filter(
                activo=True, usuario__is_active=True, usuario__rol="BARBERO"
            ).exists(),
            "opciones_servicios": list(
                Servicio.objects.filter(activo=True).values("id", "admite_estilo")
            ),
            "hay_servicios": Servicio.objects.filter(activo=True).exists(),
        },
    )
