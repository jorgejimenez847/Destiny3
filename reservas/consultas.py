from decimal import Decimal
from datetime import timedelta
from urllib.parse import urlencode
from django.urls import reverse

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.utils import timezone

from barberos.models import PerfilBarbero
from .forms import FiltroCitasForm
from .models import Cita, Pago

ESTADOS_CONFIRMADOS = (
    Cita.Estado.CONFIRMADA,
    Cita.Estado.EN_ATENCION,
    Cita.Estado.COMPLETADA,
    Cita.Estado.NO_ASISTIO,
)


def citas_autorizadas(actor):
    if not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied
    consulta = Cita.objects.select_related(
        "cliente", "barbero__usuario", "pago", "ocupacion", "cancelacion", "llegada"
    )
    if actor.rol == "ADMIN":
        return consulta
    if actor.rol == "BARBERO":
        return consulta.filter(barbero__usuario=actor)
    raise PermissionDenied


def contexto_agenda(actor, parametros):
    if actor.rol == "BARBERO":
        from .agenda_barbero import contexto_barbero
        return contexto_barbero(actor, parametros, hoy=timezone.localdate())
    return _contexto_agenda_admin(actor, parametros)


def _contexto_agenda_admin(actor, parametros):
    administrador = actor.rol == "ADMIN"
    datos = parametros.copy()
    if not parametros and not administrador:
        hoy = timezone.localdate().isoformat()
        datos.update({"desde": hoy, "hasta": hoy})
    form = FiltroCitasForm(datos, administrador=administrador)
    consulta = citas_autorizadas(actor)
    if form.is_valid():
        valores = form.cleaned_data
        if valores["q"]:
            q = valores["q"]
            consulta = consulta.filter(
                Q(cliente_nombre__icontains=q)
                | Q(cliente__username__icontains=q)
                | Q(cliente__first_name__icontains=q)
                | Q(cliente__last_name__icontains=q)
            )
        if valores["desde"]:
            consulta = consulta.filter(inicio__date__gte=valores["desde"])
        if valores["hasta"]:
            consulta = consulta.filter(inicio__date__lte=valores["hasta"])
        for campo in ("estado", "servicio", "barbero", "cliente"):
            if valores.get(campo):
                consulta = consulta.filter(**{campo: valores[campo]})
        consulta = filtrar_pago(consulta, valores.get("finanzas"))
    else:
        consulta = consulta.none()
    pagina = Paginator(consulta.order_by("inicio", "pk"), 20).get_page(
        parametros.get("pagina")
    )
    enlaces = datos.copy()
    enlaces.pop("pagina", None)
    hoy = timezone.localdate()
    lunes = hoy - timedelta(days=hoy.weekday())
    def rango(desde, hasta):
        enlaces = datos.copy()
        enlaces.pop("pagina", None)
        enlaces.update({"desde": desde.isoformat(), "hasta": hasta.isoformat()})
        return enlaces.urlencode()
    return {
        "filtro_hoy": rango(hoy, hoy),
        "filtro_semana": rango(lunes, lunes + timedelta(days=6)),
        "consulta": consulta.order_by("inicio", "pk"),
        "filtros": form,
        "citas": pagina,
        "pagina": pagina,
        "parametros": enlaces.urlencode(),
        "administrador": administrador,
        "volver_parametro": urlencode({"volver": reverse("reservas:gestion") + ("?" + datos.urlencode() if datos else "")}),
    }


def resumen_dashboard():
    estados = dict(Cita.objects.values_list("estado").annotate(total=Count("pk")))
    confirmadas = Cita.objects.filter(estado__in=ESTADOS_CONFIRMADOS)
    pagos = Pago.objects.filter(
        cita__es_local=False,
        estado=Pago.Estado.COMPLETADO,
        moneda_capturada="USD",
        cita__estado__in=ESTADOS_CONFIRMADOS,
        importe_capturado=F("cita__precio"),
        captura_id__isnull=False,
        reembolso_id__isnull=True,
    ).exclude(captura_id="")
    return {
        "reservas_por_estado": [
            (etiqueta, estados.get(estado, 0))
            for estado, etiqueta in Cita.Estado.choices
        ],
        "total_reservas": sum(estados.values()),
        "importe_confirmado": pagos.aggregate(total=Sum("importe_capturado"))["total"]
        or Decimal("0.00"),
        "pagos_confirmados": pagos.count(),
        "servicios_populares": confirmadas.values("servicio_id", "servicio__nombre")
        .annotate(total=Count("pk"))
        .order_by("-total", "servicio_id")[:5],
        "citas_por_barbero": PerfilBarbero.objects.select_related("usuario")
        .annotate(total=Count("cita", filter=Q(cita__estado__in=ESTADOS_CONFIRMADOS)))
        .filter(total__gt=0)
        .order_by("-total", "pk"),
    }


def regreso_agenda(actor, parametros):
    from urllib.parse import urlsplit
    from django.http import QueryDict
    from django.urls import reverse
    base = reverse("reservas:gestion" if actor.rol == "ADMIN" else "usuarios:panel_barbero")
    valor = parametros.get("volver", "") if parametros else ""
    try:
        url = urlsplit(valor)
    except ValueError:
        return base
    if url.scheme or url.netloc or url.path != base or url.fragment:
        return base
    datos = QueryDict(url.query)
    permitidos = ("seccion","periodo","desde","hasta","q","servicio","estado","liquidacion","pagina","barbero","cliente","finanzas")
    limpios = QueryDict(mutable=True)
    for clave in permitidos:
        valor = datos.get(clave)
        if valor is not None and len(valor) <= 100:
            limpios[clave] = valor
    return base + ("?" + limpios.urlencode() if limpios else "")


def filtrar_pago(consulta, valor):
    if valor == "pendiente":return consulta.filter(estado="PENDIENTE")
    if valor == "verificacion":return consulta.filter(es_local=False,pago__estado__in=("CREANDO","VERIFICANDO"))
    if valor == "reembolso":return consulta.filter(pago__estado=Pago.Estado.REEMBOLSO_PENDIENTE)
    if valor == "revision":return consulta.filter(pago__estado=Pago.Estado.REEMBOLSO_REVISION)
    if valor == "local":return consulta.filter(es_local=True)
    if valor == "verificado":return consulta.filter(es_local=False,pago__estado=Pago.Estado.COMPLETADO,pago__captura_id__isnull=False,pago__orden_id__isnull=False,pago__importe_capturado=F("precio"),pago__moneda_capturada="USD",moneda="USD",pago__reembolso_id__isnull=True).exclude(pago__captura_id="").exclude(pago__orden_id="")
    return consulta


def atencion_dashboard():
    from operaciones.models import Insumo, Comision, Espera
    comisiones=Comision.objects.aggregate(pendiente=Sum("importe",filter=Q(liquidada_en__isnull=True)),liquidada=Sum("importe",filter=Q(liquidada_en__isnull=False)))
    return {
        "reposiciones":Insumo.objects.filter(activo=True,cantidad__lte=F("minimo")).count(),
        "comisiones_pendientes":comisiones["pendiente"] or 0,
        "comisiones_liquidadas":comisiones["liquidada"] or 0,
        "esperas_activas":Espera.objects.filter(estado__in=("PENDIENTE","CONTACTADO")).count(),
        "reembolsos_pendientes":Pago.objects.filter(estado=Pago.Estado.REEMBOLSO_PENDIENTE).count(),
        "reembolsos_revision":Pago.objects.filter(estado=Pago.Estado.REEMBOLSO_REVISION).count(),
        "pagos_en_proceso":Pago.objects.filter(estado__in=("CREANDO","VERIFICANDO"),cita__es_local=False).count(),
        "proximas_citas":Cita.objects.filter(estado__in=("CONFIRMADA","EN_ATENCION"),fin__gt=timezone.now()).select_related("barbero__usuario","cliente","pago","cancelacion").order_by("inicio","pk")[:6],
        "importe_local":Cita.objects.filter(es_local=True,estado__in=ESTADOS_CONFIRMADOS).aggregate(total=Sum("precio"))["total"] or 0,
    }


def motivo_bloqueo_atencion(cita, actor, ahora=None):
    ahora = ahora or timezone.now()
    terminales = {
        Cita.Estado.CANCELADA: "Esta reserva está cancelada y no admite cambios de atención.",
        Cita.Estado.EXPIRADA: "La retención de esta reserva venció y no admite atención.",
        Cita.Estado.PAGO_FALLIDO: "El pago fue rechazado. Esta reserva no admite atención.",
        Cita.Estado.COMPLETADA: "La atención de esta cita ya finalizó.",
        Cita.Estado.NO_ASISTIO: "Esta cita está marcada como no asistida y no admite más cambios.",
    }
    if cita.estado in terminales:
        return terminales[cita.estado]
    pago = cita.pago
    if pago.estado == Pago.Estado.REEMBOLSO_REVISION:
        accion = (
            "Consulta el reembolso en PayPal desde esta página."
            if actor.rol == "ADMIN"
            else "Contacta con la administración para revisar el reembolso."
        )
        return (
            "El reembolso requiere revisión. La atención permanece bloqueada hasta resolver la operación. "
            + accion
        )
    if pago.estado == Pago.Estado.REEMBOLSO_PENDIENTE:
        return "El reembolso está en proceso. La atención permanece bloqueada mientras se confirma el resultado."
    if cita.cancelacion_pendiente:
        return "La cancelación está pendiente de resolución. La cita conserva su horario y no admite atención."
    if pago.estado == Pago.Estado.REEMBOLSADO:
        return "El pago fue reembolsado. Esta cita no admite atención."
    if pago.estado in (Pago.Estado.CREANDO, Pago.Estado.VERIFICANDO):
        return "El pago está pendiente de verificación. Espera su confirmación antes de gestionar la atención."
    if cita.estado == Cita.Estado.PENDIENTE:
        return "El pago todavía no está confirmado. No se puede iniciar la atención."
    if pago.estado != Pago.Estado.COMPLETADO or not pago.captura_para_operar:
        return "El pago requiere revisión antes de gestionar la atención. Comprueba sus datos; no se puede confirmar desde este formulario."
    if ahora < cita.inicio:
        inicio = timezone.localtime(cita.inicio).strftime("%d/%m/%Y a las %H:%M")
        return f"La cita todavía no comienza. Podrás gestionar la atención a partir del {inicio}."
    return "Esta cita no admite cambios de atención en su estado actual."
