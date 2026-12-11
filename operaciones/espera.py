from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from usuarios.models import Usuario
from barberos.models import PerfilBarbero
from barberos.disponibilidad import calcular_disponibilidad
from .models import Espera, Correo

ACTIVAS = ("PENDIENTE", "CONTACTADO")


def _propietario(actor, registro):
    if (
        not actor.is_authenticated
        or not actor.is_active
        or actor.rol != "CLIENTE"
        or registro.cliente_id != actor.pk
    ):
        raise PermissionDenied


@transaction.atomic
def registrar_espera(actor, datos):
    if not actor.is_authenticated or not actor.is_active or actor.rol != "CLIENTE":
        raise PermissionDenied
    Usuario.objects.select_for_update().get(pk=actor.pk)
    if Espera.objects.filter(
        cliente=actor,
        servicio=datos["servicio"],
        fecha=datos["fecha"],
        estado__in=ACTIVAS,
    ).exists():
        raise ValidationError(
            "Ya tienes una solicitud activa para este servicio y fecha."
        )
    registro = Espera(cliente=actor, **datos)
    if registro.estilo_id and (
        not registro.servicio.admite_estilo or not registro.estilo.activo
    ):
        raise ValidationError("El estilo no está disponible para este servicio.")
    if not registro.servicio.activo or (
        registro.barbero_id
        and (
            not registro.barbero.activo
            or not registro.barbero.usuario.is_active
            or registro.barbero.usuario.rol != "BARBERO"
            or not registro.barbero.servicios.filter(pk=registro.servicio_id).exists()
        )
    ):
        raise ValidationError(
            "Selecciona un servicio y un barbero compatibles y activos."
        )
    if registro.fecha < timezone.localdate():
        raise ValidationError("Selecciona hoy o una fecha futura.")
    if (
        registro.fecha == timezone.localdate()
        and registro.hasta_hora
        and registro.hasta_hora <= timezone.localtime().time().replace(tzinfo=None)
    ):
        raise ValidationError("Ese rango horario ya terminó. Elige otro.")
    registro.full_clean()
    registro.save()
    return registro


@transaction.atomic
def retirar_espera(actor, pk):
    registro = Espera.objects.select_for_update().get(pk=pk)
    _propietario(actor, registro)
    if registro.estado == "CANCELADA":
        return registro
    if registro.estado not in ACTIVAS:
        raise ValidationError("Esta solicitud ya está cerrada.")
    _cerrar(registro, "CANCELADA", "Solicitud retirada por el cliente.", actor)
    return registro


def _cerrar(registro, estado, motivo, actor=None):
    registro.estado = estado
    registro.cierre = motivo
    registro.finalizada_en = timezone.now()
    registro.finalizada_por = actor
    registro.oportunidad_inicio = None
    registro.oportunidad_barbero = None
    registro.save()


@transaction.atomic
def gestionar_espera(actor, pk, estado):
    if not actor.is_authenticated or not actor.is_active or actor.rol != "ADMIN":
        raise PermissionDenied
    registro = Espera.objects.select_for_update().get(pk=pk)
    if estado not in ("CONTACTADO", "CERRADO"):
        raise ValidationError("Selecciona un estado válido.")
    if registro.estado not in ACTIVAS:
        raise ValidationError("Esta solicitud ya está cerrada.")
    if estado == "CERRADO":
        _cerrar(registro, estado, "Solicitud cerrada por la barbería.", actor)
    else:
        registro.estado = estado
        registro.contactada_en = registro.contactada_en or timezone.now()
        registro.save(update_fields=["estado", "contactada_en"])
    return registro


def actualizar_oportunidades(cliente_id=None):
    ahora = timezone.now()
    solicitudes = Espera.objects.filter(estado__in=ACTIVAS)
    if cliente_id is not None:
        solicitudes = solicitudes.filter(cliente_id=cliente_id)
    cache = {}
    for pk in (
        solicitudes.order_by("creada_en")
        .values_list("pk", flat=True)
        .iterator(chunk_size=100)
    ):
        with transaction.atomic():
            e = (
                Espera.objects.select_for_update(of=("self",), skip_locked=True)
                .select_related("cliente", "servicio", "estilo", "barbero__usuario")
                .filter(pk=pk, estado__in=ACTIVAS)
                .first()
            )
            if not e:
                continue
            if e.fecha < timezone.localdate() or (
                e.fecha == timezone.localdate()
                and e.hasta_hora
                and e.hasta_hora
                <= timezone.localtime(ahora).time().replace(tzinfo=None)
            ):
                _cerrar(e, "EXPIRADA", "La fecha o el rango solicitado terminó.")
                continue
            if not e.servicio.activo or (
                e.estilo_id and (not e.estilo.activo or not e.servicio.admite_estilo)
            ):
                _cerrar(
                    e,
                    "CERRADO",
                    "El servicio o la referencia seleccionada ya no están disponibles.",
                )
                continue
            perfiles = PerfilBarbero.objects.filter(
                activo=True,
                usuario__is_active=True,
                usuario__rol="BARBERO",
                servicios=e.servicio_id,
            )
            if e.barbero_id:
                perfiles = perfiles.filter(pk=e.barbero_id)
            oportunidad = None
            for perfil in perfiles.select_related("usuario"):
                clave = (perfil.pk, e.servicio_id, e.fecha)
                if clave not in cache:
                    try:
                        cache[clave] = calcular_disponibilidad(
                            perfil, e.servicio, e.fecha, ahora=ahora
                        )
                    except ValidationError:
                        cache[clave] = []
                for franja in cache[clave]:
                    if e.desde_hora and (
                        timezone.localtime(franja.inicio).time().replace(tzinfo=None)
                        < e.desde_hora
                        or timezone.localtime(franja.fin).time().replace(tzinfo=None)
                        > e.hasta_hora
                    ):
                        continue
                    if oportunidad is None or franja.inicio < oportunidad[0]:
                        oportunidad = (franja.inicio, perfil.pk)
                    break
            inicio, barbero_id = oportunidad or (None, None)
            if (e.oportunidad_inicio, e.oportunidad_barbero_id) != (inicio, barbero_id):
                e.oportunidad_inicio = inicio
                e.oportunidad_barbero_id = barbero_id
                e.save(update_fields=["oportunidad_inicio", "oportunidad_barbero"])
            if inicio and e.cliente.email:
                Correo.objects.get_or_create(
                    clave=f"espera:{e.pk}:oportunidad",
                    defaults={
                        "espera": e,
                        "tipo": "ESPERA",
                        "destinatario": e.cliente.email,
                        "asunto": "Hay un horario disponible para tu servicio",
                        "contenido": f"Hay disponibilidad para {e.servicio.nombre} el {e.fecha:%d/%m/%Y}.\n\nAbre Third Cut y consulta tu lista de espera para elegir un horario. La oportunidad no aparta una cita: confirma tu selección y completa el pago para reservar.\n\nThird Cut",
                    },
                )


def cerrar_esperas_de_cita(cita):
    fecha = timezone.localtime(cita.inicio).date()
    for registro in Espera.objects.select_for_update().filter(
        cliente_id=cita.cliente_id,
        servicio_id=cita.servicio_id,
        fecha=fecha,
        estado__in=ACTIVAS,
    ):
        if registro.barbero_id and registro.barbero_id != cita.barbero_id:
            continue
        if registro.estilo_id and registro.estilo_id != cita.estilo_id:
            continue
        if registro.desde_hora and (
            timezone.localtime(cita.inicio).time().replace(tzinfo=None)
            < registro.desde_hora
            or timezone.localtime(cita.fin).time().replace(tzinfo=None)
            > registro.hasta_hora
        ):
            continue
        _cerrar(
            registro,
            "CERRADO",
            "El cliente confirmó una reserva compatible.",
            cita.cliente,
        )
