from django import forms
from django.core.paginator import Paginator
from django.db.models import Q, F, Sum, Count
from django.urls import reverse
from django.utils import timezone
from barberos.forms import EstiloForm
from barberos.models import PerfilBarbero
from config.gestion import enlace_volver
from .models import (
    Insumo,
    Movimiento,
    Comision,
    ConfiguracionComision,
    Estilo,
    Cupon,
    Espera,
)

SECCIONES = (
    ("inventario", "Inventario"),
    ("movimientos", "Movimientos"),
    ("comisiones", "Comisiones"),
    ("porcentajes", "Porcentajes"),
    ("estilos", "Estilos"),
    ("cupones", "Cupones"),
)


class FiltrosGestion(EstiloForm, forms.Form):
    q = forms.CharField(label="Buscar nombre", max_length=100, required=False)
    activo = forms.ChoiceField(
        label="Estado",
        required=False,
        choices=[("", "Todos"), ("si", "Activos"), ("no", "Inactivos")],
    )
    reposicion = forms.ChoiceField(
        label="Existencias",
        required=False,
        choices=[("", "Todas"), ("si", "Requieren reposición")],
    )
    barbero = forms.ModelChoiceField(
        queryset=PerfilBarbero.objects.select_related("usuario"),
        required=False,
        empty_label="Todos los barberos",
    )
    liquidacion = forms.ChoiceField(
        label="Liquidación",
        required=False,
        choices=[
            ("", "Todas"),
            ("pendiente", "Pendientes"),
            ("liquidada", "Liquidadas"),
        ],
    )
    insumo = forms.ModelChoiceField(
        queryset=Insumo.objects.order_by("nombre"),
        required=False,
        empty_label="Todos los insumos",
    )
    tipo = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Todos los movimientos"),
            ("ENTRADA", "Entrada"),
            ("CONSUMO", "Consumo"),
        ],
    )
    desde = forms.DateField(
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    hasta = forms.DateField(
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )

    def __init__(self, *args, seccion, **kwargs):
        super().__init__(*args, **kwargs)
        campos = {
            "inventario": ("q", "activo", "reposicion"),
            "movimientos": ("insumo", "tipo", "desde", "hasta"),
            "comisiones": ("barbero", "liquidacion", "desde", "hasta"),
            "porcentajes": ("barbero",),
            "estilos": ("q", "activo"),
            "cupones": ("q", "activo"),
        }[seccion]
        for nombre in list(self.fields):
            if nombre not in campos:
                self.fields.pop(nombre)
        if seccion == "cupones":
            self.fields["q"].label = "Código del cupón"

    def clean(self):
        v = super().clean()
        if v.get("desde") and v.get("hasta") and v["desde"] > v["hasta"]:
            raise forms.ValidationError(
                "La fecha final debe ser igual o posterior a la inicial."
            )
        return v


def contexto_operaciones(request):
    seccion = request.GET.get("seccion") or (
        "comisiones"
        if "com_pagina" in request.GET
        else "movimientos" if "mov_pagina" in request.GET else "inventario"
    )
    if seccion not in dict(SECCIONES):
        seccion = "inventario"
    form = FiltrosGestion(request.GET, seccion=seccion)
    consultas = {
        "inventario": Insumo.objects.order_by("nombre", "pk"),
        "movimientos": Movimiento.objects.select_related(
            "insumo", "responsable", "cita"
        ),
        "comisiones": Comision.objects.select_related(
            "cita", "barbero__usuario", "liquidada_por"
        ),
        "porcentajes": ConfiguracionComision.objects.select_related(
            "barbero__usuario"
        ).order_by("barbero__usuario__username"),
        "estilos": Estilo.objects.order_by("nombre", "pk"),
        "cupones": Cupon.objects.annotate(usos=Count("aplicacioncupon")).order_by(
            "codigo", "pk"
        ),
    }
    consulta = consultas[seccion]
    if form.is_valid():
        v = form.cleaned_data
        if v.get("q"):
            consulta = consulta.filter(
                **{
                    ("codigo" if seccion == "cupones" else "nombre")
                    + "__icontains": v["q"]
                }
            )
        if v.get("activo"):
            consulta = consulta.filter(activo=v["activo"] == "si")
        if v.get("reposicion"):
            consulta = consulta.filter(activo=True, cantidad__lte=F("minimo"))
        for campo in ("barbero", "insumo", "tipo"):
            if v.get(campo):
                consulta = consulta.filter(**{campo: v[campo]})
        fecha = "cita__inicio" if seccion == "comisiones" else "fecha"
        if v.get("desde"):
            consulta = consulta.filter(**{fecha + "__date__gte": v["desde"]})
        if v.get("hasta"):
            consulta = consulta.filter(**{fecha + "__date__lte": v["hasta"]})
    else:
        consulta = consulta.none()
    titulos = {"inventario":"Inventario", "movimientos":"Movimientos de inventario", "comisiones":"Gestión de comisiones", "porcentajes":"Porcentajes de comisión", "estilos":"Gestión de estilos", "cupones":"Gestión de cupones"}
    contexto = {
        "seccion": seccion,
        "titulo_pagina": titulos[seccion],
        "secciones": SECCIONES,
        "filtros": form,
        "ahora": timezone.now(),
        "regreso_operaciones": request.get_full_path(),
    }
    if seccion == "comisiones":
        contexto["totales"] = consulta.aggregate(
            pendiente=Sum("importe", filter=Q(liquidada_en__isnull=True)),
            liquidada=Sum("importe", filter=Q(liquidada_en__isnull=False)),
            total=Sum("importe"),
        )
        contexto["por_barbero"] = list(
            consulta.values(
                "barbero_id",
                "barbero__usuario__username",
                "barbero__usuario__first_name",
                "barbero__usuario__last_name",
            )
            .annotate(
                pendiente=Sum("importe", filter=Q(liquidada_en__isnull=True)),
                liquidada=Sum("importe", filter=Q(liquidada_en__isnull=False)),
            )
            .order_by("barbero__usuario__username")
        )
        if form.is_valid() and form.cleaned_data.get("liquidacion"):
            consulta = consulta.filter(
                liquidada_en__isnull=form.cleaned_data["liquidacion"] == "pendiente"
            )
    campo = (
        "com_pagina"
        if seccion == "comisiones"
        else "mov_pagina" if seccion == "movimientos" else "pagina"
    )
    pagina = Paginator(consulta, 25).get_page(request.GET.get(campo))
    parametros = request.GET.copy()
    parametros["seccion"] = seccion
    parametros.pop(campo, None)
    contexto.update(
        {
            "registros": pagina,
            "pagina": pagina,
            "campo_pagina": campo,
            "parametros": parametros.urlencode(),
            "volver_parametro": enlace_volver(request.get_full_path()),
        }
    )
    contexto[
        {
            "inventario": "insumos",
            "movimientos": "movimientos",
            "comisiones": "comisiones",
            "porcentajes": "configuraciones",
            "estilos": "estilos",
            "cupones": "cupones",
        }[seccion]
    ] = pagina
    return contexto


class FiltroEspera(EstiloForm, forms.Form):
    q = forms.CharField(label="Cliente", max_length=100, required=False)
    estado = forms.ChoiceField(
        required=False,
        choices=[("", "Todos los estados"), *Espera._meta.get_field("estado").choices],
    )
    servicio = forms.ModelChoiceField(
        queryset=None, required=False, empty_label="Todos los servicios"
    )
    barbero = forms.ModelChoiceField(
        queryset=PerfilBarbero.objects.select_related("usuario"),
        required=False,
        empty_label="Todos los barberos",
    )
    desde = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    hasta = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )

    def __init__(self, *args, **kwargs):
        from servicios.models import Servicio

        super().__init__(*args, **kwargs)
        self.fields["servicio"].queryset = Servicio.objects.all()

    def clean(self):
        v = super().clean()
        if v.get("desde") and v.get("hasta") and v["desde"] > v["hasta"]:
            raise forms.ValidationError(
                "La fecha final debe ser igual o posterior a la inicial."
            )
        return v


def contexto_espera(request):
    from .espera import actualizar_oportunidades

    actualizar_oportunidades()
    form = FiltroEspera(request.GET)
    consulta = Espera.objects.select_related(
        "cliente",
        "servicio",
        "estilo",
        "barbero__usuario",
        "oportunidad_barbero__usuario",
        "finalizada_por",
    ).order_by("-creada_en", "-pk")
    if form.is_valid():
        v = form.cleaned_data
        if v.get("q"):
            consulta = consulta.filter(
                Q(cliente__username__icontains=v["q"])
                | Q(cliente__first_name__icontains=v["q"])
                | Q(cliente__last_name__icontains=v["q"])
            )
        for c in ("estado", "servicio", "barbero"):
            if v.get(c):
                consulta = consulta.filter(**{c: v[c]})
        if v.get("desde"):
            consulta = consulta.filter(fecha__gte=v["desde"])
        if v.get("hasta"):
            consulta = consulta.filter(fecha__lte=v["hasta"])
    else:
        consulta = consulta.none()
    datos = request.GET.copy()
    datos.pop("pagina", None)
    pagina = Paginator(consulta, 25).get_page(request.GET.get("pagina"))
    return {
        "solicitudes": pagina,
        "pagina": pagina,
        "filtros": form,
        "parametros": datos.urlencode(),
        "volver_parametro": enlace_volver(request.get_full_path()),
        "regreso_espera": request.get_full_path(),
    }
