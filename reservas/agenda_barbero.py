from datetime import timedelta
from urllib.parse import urlencode
from django.core.paginator import Paginator
from django.db.models import Q, Sum, Count, Avg, Value
from django.db.models.functions import Concat
from django.urls import reverse
from django.utils import timezone
from usuarios.models import Usuario
from operaciones.models import Comision, Resena
from .forms import FiltroCitasForm
from .models import Cita
from .consultas import citas_autorizadas


def contexto_barbero(actor, parametros, *, hoy=None):
    seccion = parametros.get("seccion", "agenda")
    if seccion not in ("agenda", "comisiones", "resenas"):
        seccion = "agenda"
    datos = parametros.copy()
    hoy = hoy or timezone.localdate()
    lunes = hoy - timedelta(days=hoy.weekday())
    periodo = datos.get("periodo")
    if not periodo:
        periodo = (
            "personalizado"
            if datos.get("desde") or datos.get("hasta")
            else ("hoy" if not parametros and seccion == "agenda" else "todas")
        )
    datos["periodo"] = periodo
    datos["seccion"] = seccion
    if periodo in ("hoy", "semana"):
        datos["desde"] = (hoy if periodo == "hoy" else lunes).isoformat()
        datos["hasta"] = (
            hoy if periodo == "hoy" else lunes + timedelta(days=6)
        ).isoformat()
    elif periodo == "todas":
        datos.pop("desde", None)
        datos.pop("hasta", None)
    form = FiltroCitasForm(datos, actor=actor, seccion=seccion)
    propias = citas_autorizadas(actor)
    consulta = propias
    if form.is_valid():
        v = form.cleaned_data
        if v.get("q"):
            consulta = consulta.annotate(
                nombre_actual=Concat(
                    "cliente__first_name", Value(" "), "cliente__last_name"
                )
            ).filter(
                Q(cliente_nombre__icontains=v["q"])
                | Q(cliente__username__icontains=v["q"])
                | Q(nombre_actual__icontains=v["q"])
            )
        if v.get("desde"):
            consulta = consulta.filter(inicio__date__gte=v["desde"])
        if v.get("hasta"):
            consulta = consulta.filter(inicio__date__lte=v["hasta"])
        for campo in ("estado", "servicio"):
            if v.get(campo):
                consulta = consulta.filter(**{campo: v[campo]})
    else:
        consulta = consulta.none()
    enlaces = datos.copy()
    enlaces.pop("pagina", None)
    regreso = reverse("usuarios:panel_barbero") + "?" + datos.urlencode()
    nombres = set(
        propias.exclude(cliente_nombre="").values_list("cliente_nombre", flat=True)
    )
    for u in Usuario.objects.filter(pk__in=propias.values("cliente_id")):
        nombres.add(u.get_full_name().strip() or u.username)
        nombres.add(u.username)
    contexto = {
        "administrador": False,
        "seccion": seccion,
        "periodo": periodo,
        "filtros": form,
        "parametros": enlaces.urlencode(),
        "volver_parametro": urlencode({"volver": regreso}),
        "consulta": consulta.order_by("inicio", "pk"),
        "clientes_sugeridos": sorted(nombres, key=str.casefold),
        "filtro_hoy": "periodo=hoy",
        "filtro_semana": "periodo=semana",
    }
    if seccion == "comisiones":
        comisiones = (
            Comision.objects.filter(
                barbero__usuario=actor, cita_id__in=consulta.values("pk")
            )
            .select_related("cita")
            .order_by("-cita__inicio", "-pk")
        )
        contexto["totales_comision"] = comisiones.aggregate(
            pendiente=Sum("importe", filter=Q(liquidada_en__isnull=True)),
            liquidada=Sum("importe", filter=Q(liquidada_en__isnull=False)),
            total=Sum("importe"),
        )
        if form.is_valid() and form.cleaned_data.get("liquidacion"):
            comisiones = comisiones.filter(
                liquidada_en__isnull=form.cleaned_data["liquidacion"] == "pendiente"
            )
        pagina = Paginator(comisiones, 20).get_page(parametros.get("pagina"))
        contexto["mis_comisiones"] = pagina
    elif seccion == "resenas":
        resenas = (
            Resena.objects.filter(
                barbero__usuario=actor, cita_id__in=consulta.values("pk")
            )
            .select_related("cita")
            .order_by("-fecha", "-pk")
        )
        contexto["resumen_resenas"] = resenas.aggregate(
            promedio=Avg("calificacion"), total=Count("pk")
        )
        pagina = Paginator(resenas, 20).get_page(parametros.get("pagina"))
        contexto["mis_resenas"] = pagina
    else:
        pagina = Paginator(consulta.order_by("inicio", "pk"), 20).get_page(
            parametros.get("pagina")
        )
        contexto["citas"] = pagina
    contexto["pagina"] = pagina
    return contexto
