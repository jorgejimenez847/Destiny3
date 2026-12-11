from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import secrets
import logging
import uuid
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction, IntegrityError
from django.utils import timezone
from reservas.models import Cita, Pago
from .models import Comision, ConfiguracionComision, Insumo, Llegada, Movimiento

logger = logging.getLogger(__name__)


def administrador(actor):
    if not actor.is_authenticated or not actor.is_active or actor.rol != "ADMIN":
        raise PermissionDenied


def asignado(cita, actor):
    if (
        not actor.is_authenticated
        or not actor.is_active
        or not (
            actor.rol == "ADMIN"
            or actor.rol == "BARBERO"
            and cita.barbero.usuario_id == actor.pk
        )
    ):
        raise PermissionDenied


@transaction.atomic
def _registrar_movimiento(actor, insumo_id, tipo, cantidad, solicitud, cita_id=None):
    administrador(actor)
    try:
        cantidad = Decimal(str(cantidad))
        solicitud = uuid.UUID(str(solicitud))
        if (
            not cantidad.is_finite()
            or cantidad <= 0
            or cantidad != cantidad.quantize(Decimal(".001"))
        ):
            raise ValueError()
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(
            "Indica una cantidad positiva de hasta tres decimales."
        ) from None
    insumo = Insumo.objects.select_for_update().get(pk=insumo_id)
    anterior = Movimiento.objects.filter(solicitud=solicitud).first()
    if anterior:
        if (
            anterior.insumo_id,
            anterior.tipo,
            anterior.cantidad,
            anterior.cita_id,
            anterior.responsable_id,
        ) != (insumo.pk, tipo, cantidad, cita_id, actor.pk):
            raise ValidationError(
                "Esta solicitud ya fue utilizada para otro movimiento."
            )
        return anterior
    if not insumo.activo or tipo not in ("ENTRADA", "CONSUMO"):
        raise ValidationError("Selecciona un insumo activo y un movimiento válido.")
    if cita_id:
        cita = Cita.objects.select_related("pago").get(pk=cita_id)
        if (
            tipo != "CONSUMO"
            or cita.estado != Cita.Estado.COMPLETADA
            or cita.pago.estado != Pago.Estado.COMPLETADO
            or not cita.pago.captura_para_operar
        ):
            raise ValidationError(
                "Solo puedes asociar consumos a citas completadas y pagadas."
            )
    nueva = (
        insumo.cantidad + cantidad if tipo == "ENTRADA" else insumo.cantidad - cantidad
    )
    if nueva < 0 or nueva > Decimal("999999999.999"):
        raise ValidationError(
            "La cantidad supera las existencias disponibles o el límite permitido."
        )
    insumo.cantidad = nueva
    insumo.save(update_fields=["cantidad"])
    return Movimiento.objects.create(
        insumo=insumo,
        tipo=tipo,
        cantidad=cantidad,
        solicitud=solicitud,
        cita_id=cita_id,
        responsable=actor,
    )


@transaction.atomic
def generar_comision(cita):
    # El cierre de atención ya mantiene el bloqueo de la cita y su barbero.
    if (
        cita.estado != Cita.Estado.COMPLETADA
        or cita.pago.estado != Pago.Estado.COMPLETADO
        or not cita.pago.captura_para_operar
    ):
        raise ValidationError(
            "La comisión requiere una cita completada con pago verificado."
        )
    configuracion = ConfiguracionComision.objects.filter(barbero=cita.barbero).first()
    porcentaje = configuracion.porcentaje if configuracion else Decimal("0")
    return Comision.objects.get_or_create(
        cita=cita,
        defaults={
            "barbero": cita.barbero,
            "base": cita.precio,
            "porcentaje": porcentaje,
            "importe": (cita.precio * porcentaje / 100).quantize(
                Decimal(".01"), rounding=ROUND_HALF_UP
            ),
        },
    )[0]


@transaction.atomic
def liquidar_comision(actor, pk):
    administrador(actor)
    comision = (
        Comision.objects.select_for_update(of=("self",))
        .select_related("cita__pago")
        .get(pk=pk)
    )
    if (
        comision.cita.estado != Cita.Estado.COMPLETADA
        or comision.cita.pago.estado != Pago.Estado.COMPLETADO
        or not comision.cita.pago.captura_para_operar
    ):
        raise ValidationError("La cita ya no cumple las condiciones para liquidar.")
    if comision.liquidada_en is None:
        comision.liquidada_en = timezone.now()
        comision.liquidada_por = actor
        comision.save(update_fields=["liquidada_en", "liquidada_por"])
    return comision


def puede_registrar_llegada(cita, actor):
    try:
        asignado(cita, actor)
    except PermissionDenied:
        return False
    llegada = getattr(cita, "llegada", None)
    return bool(llegada and not llegada.fecha and cita.estado == Cita.Estado.CONFIRMADA
        and not cita.cancelacion_pendiente and cita.pago.estado == Pago.Estado.COMPLETADO
        and cita.pago.captura_para_operar and timezone.localdate() == timezone.localdate(cita.inicio))


def validar_llegada(actor, cita_id, codigo):
    if (
        not actor.is_authenticated
        or not actor.is_active
        or actor.rol not in ("ADMIN", "BARBERO")
    ):
        raise PermissionDenied
    clave = f"llegadas:{actor.pk}"
    cache.add(clave, 0, timeout=60)
    try:
        intentos = cache.incr(clave)
    except ValueError:
        cache.add(clave, 1, timeout=60)
        intentos = 1
    if intentos > 5:
        raise ValidationError(
            "Demasiados intentos. Espera un minuto antes de continuar."
        )
    with transaction.atomic():
        cita = (
            Cita.objects.select_for_update(of=("self",))
            .select_related("barbero__usuario", "pago")
            .get(pk=cita_id)
        )
        asignado(cita, actor)
        llegada = Llegada.objects.select_for_update().filter(cita=cita).first()
        if (
            not llegada
            or not isinstance(codigo, str)
            or not secrets.compare_digest(
                llegada.codigo.encode(), codigo.strip().encode()
            )
        ):
            raise ValidationError("El código no coincide con esta reserva.")
        if (
            llegada.fecha
            or cita.estado != Cita.Estado.CONFIRMADA
            or cita.cancelacion_pendiente
            or cita.pago.estado != Pago.Estado.COMPLETADO
            or not cita.pago.captura_para_operar
        ):
            raise ValidationError(
                "Esta reserva no permite registrar una llegada o el código ya fue utilizado."
            )
        if timezone.localdate() != timezone.localdate(cita.inicio):
            raise ValidationError("La llegada solo se registra el día de la cita.")
        llegada.fecha = timezone.now()
        llegada.validada_por = actor
        llegada.save(update_fields=["fecha", "validada_por"])
        return llegada


@transaction.atomic
def reprogramar(actor, cita_id, inicio, motivo, solicitud):
    from datetime import timedelta
    from reservas.servicios import _bloquear
    from reservas.models import EventoCita
    from barberos.disponibilidad import validar_intervalo
    from .models import Reprogramacion, codigo_nuevo, Correo

    cita, pago = _bloquear(cita_id)
    if (
        not actor.is_authenticated
        or not actor.is_active
        or actor.rol != "CLIENTE"
        or cita.cliente_id != actor.pk
    ):
        raise PermissionDenied
    anterior = Reprogramacion.objects.filter(solicitud=solicitud).first()
    if anterior:
        if (
            anterior.cita_id != cita.pk
            or anterior.actor_id != actor.pk
            or anterior.nuevo != inicio
        ):
            raise ValidationError("La solicitud ya fue utilizada para otro cambio.")
        return cita
    ahora = timezone.now()
    if (
        cita.estado != Cita.Estado.CONFIRMADA
        or pago.estado != Pago.Estado.COMPLETADO
        or not pago.captura_para_operar
        or cita.cancelacion_pendiente
    ):
        raise ValidationError(
            "Solo puedes reprogramar una reserva confirmada y pagada, sin cancelaciones pendientes."
        )
    if timezone.is_naive(inicio) or min(cita.inicio, inicio) - ahora < timedelta(
        hours=24
    ):
        raise ValidationError(
            "La cita original y el nuevo horario requieren al menos 24 horas de anticipación."
        )
    if not motivo.strip() or len(motivo.strip()) > 120:
        raise ValidationError("Indica un motivo de hasta 120 caracteres.")
    if cita.servicio.duracion_minutos != cita.duracion_minutos:
        raise ValidationError(
            "La duración del servicio cambió. Contacta con la barbería para revisar tu reserva."
        )
    llegada = Llegada.objects.select_for_update().filter(cita=cita).first()
    if llegada and llegada.fecha:
        raise ValidationError(
            "No se puede reprogramar una cita con llegada registrada."
        )
    fin = inicio + timedelta(minutes=cita.duracion_minutos)
    validar_intervalo(
        cita.barbero, cita.servicio, inicio, fin, excluir=cita.ocupacion_id
    )
    previo = cita.inicio
    cita.ocupacion.inicio, cita.ocupacion.fin = inicio, fin
    cita.ocupacion.save()
    cita.inicio, cita.fin = inicio, fin
    cita.save(update_fields=["inicio", "fin", "actualizada_en"])
    if llegada:
        llegada.codigo = codigo_nuevo()
        llegada.save(update_fields=["codigo"])
    Reprogramacion.objects.create(
        solicitud=solicitud,
        cita=cita,
        anterior=previo,
        nuevo=inicio,
        motivo=motivo.strip(),
        actor=actor,
    )
    EventoCita.objects.create(
        cita=cita,
        anterior=cita.estado,
        nuevo=cita.estado,
        actor=actor,
        motivo=f"Reprogramación de {timezone.localtime(previo):%d/%m/%Y %H:%M} a {timezone.localtime(inicio):%d/%m/%Y %H:%M}. {motivo.strip()}",
    )
    Correo.objects.filter(
        cita=cita,
        enviado_en__isnull=True,
        tipo__in=["CONFIRMACION", "RECORDATORIO", "REPROGRAMACION"],
    ).update(intentos=5)
    encolar_correo(cita, "REPROGRAMACION", extra=str(solicitud))
    return cita


@transaction.atomic
def guardar_resena(actor, cita_id, calificacion, comentario):
    from .models import Resena

    cita = (
        Cita.objects.select_for_update(of=("self",))
        .select_related("pago")
        .get(pk=cita_id)
    )
    if (
        not actor.is_authenticated
        or not actor.is_active
        or actor.rol != "CLIENTE"
        or cita.cliente_id != actor.pk
    ):
        raise PermissionDenied
    if (
        cita.estado != Cita.Estado.COMPLETADA
        or cita.pago.estado != Pago.Estado.COMPLETADO
        or not cita.pago.captura_para_operar
    ):
        raise ValidationError("Solo puedes reseñar una cita completada y pagada.")
    if Resena.objects.filter(cita=cita).exists():
        raise ValidationError("Esta reserva ya tiene una reseña.")
    resena = Resena(
        cita=cita,
        cliente=actor,
        barbero=cita.barbero,
        calificacion=calificacion,
        comentario=comentario,
    )
    resena.full_clean()
    resena.save()
    return resena


def encolar_correo(cita, tipo, extra=""):
    from .models import Correo

    if getattr(cita, "es_local", False) or not cita.cliente.email:
        return
    asunto = {
        "CONFIRMACION": "Reserva y pago confirmados",
        "CANCELACION": "Reserva cancelada",
        "RECORDATORIO": "Recordatorio de tu cita",
        "REPROGRAMACION": "Tu reserva fue reprogramada",
    }[tipo]
    fecha = timezone.localtime(cita.inicio).strftime("%d/%m/%Y a las %H:%M")
    texto = f"Hola, {cita.cliente_nombre}.\n\n{asunto}.\nServicio: {cita.servicio_nombre}\nBarbero: {cita.barbero_nombre}\nFecha: {fecha} (hora de Panamá)\n\nConsulta el detalle de tu reserva para ver el estado del pago y las opciones disponibles.\n\nThird Cut\nBarbería"
    Correo.objects.get_or_create(
        clave=f"{cita.pk}:{tipo}:{extra}",
        defaults={
            "cita": cita,
            "tipo": tipo,
            "destinatario": cita.cliente.email,
            "asunto": asunto,
            "contenido": texto,
        },
    )


def procesar_correos():
    from datetime import timedelta
    from django.core.mail import EmailMessage
    from django.conf import settings
    from django.db.models import Q
    from .models import Correo

    from .espera import actualizar_oportunidades
    actualizar_oportunidades()
    ahora = timezone.now()
    for cita in Cita.objects.filter(
        estado="CONFIRMADA",
        es_local=False,
        inicio__gt=ahora,
        inicio__lte=ahora + timedelta(hours=24),
        pago__estado="COMPLETADO",
        cancelacion__isnull=True,
    ).select_related("cliente"):
        encolar_correo(cita, "RECORDATORIO", extra=cita.inicio.isoformat())
    ids = list(
        Correo.objects.filter(enviado_en__isnull=True, intentos__lt=5)
        .filter(Q(procesando_hasta__isnull=True) | Q(procesando_hasta__lte=ahora))
        .values_list("pk", flat=True)[:20]
    )
    for pk in ids:
        with transaction.atomic():
            correo = Correo.objects.select_for_update().get(pk=pk)
            if (
                correo.enviado_en
                or correo.intentos >= 5
                or correo.procesando_hasta
                and correo.procesando_hasta > ahora
            ):
                continue
            cita = correo.cita
            if correo.espera_id:
                espera = correo.espera
                if not espera.puede_retirarse or not espera.oportunidad_inicio or espera.oportunidad_inicio <= ahora:
                    correo.intentos = 5
                    correo.save(update_fields=["intentos"])
                    continue
            if correo.tipo in ("CONFIRMACION", "RECORDATORIO", "REPROGRAMACION") and (
                cita.estado != "CONFIRMADA" or cita.cancelacion_pendiente
            ):
                correo.intentos = 5
                correo.save(update_fields=["intentos"])
                continue
            if correo.tipo == "RECORDATORIO" and (
                cita.inicio <= ahora
                or correo.clave != f"{cita.pk}:RECORDATORIO:{cita.inicio.isoformat()}"
            ):
                correo.intentos = 5
                correo.save(update_fields=["intentos"])
                continue
            correo.procesando_hasta = ahora + timedelta(minutes=5)
            correo.intentos += 1
            correo.save(update_fields=["procesando_hasta", "intentos"])
        try:
            enviados = EmailMessage(
                correo.asunto,
                correo.contenido,
                settings.DEFAULT_FROM_EMAIL,
                [correo.destinatario],
                headers={"Message-ID": f"<thirdcut-{correo.pk}@thirdcut.local>"},
            ).send(fail_silently=False)
        except Exception as error:
            logger.warning(
                "No se pudo enviar el correo %s (%s).", correo.pk, type(error).__name__
            )
            continue
        if enviados == 1:
            Correo.objects.filter(pk=pk, enviado_en__isnull=True).update(
                enviado_en=timezone.now(), procesando_hasta=None
            )


def resolver_cupon(codigo, cliente, precio, *, bloquear=False):
    from decimal import ROUND_HALF_UP
    from django.db.models import Q
    from .models import Cupon, AplicacionCupon

    if not codigo:
        return None, Decimal("0.00")
    consulta = Cupon.objects.select_for_update() if bloquear else Cupon.objects.all()
    cupon = consulta.filter(codigo=codigo.strip().upper()).first()
    ahora = timezone.now()
    if cupon is None or not cupon.activo or not cupon.desde <= ahora <= cupon.hasta:
        raise ValidationError(
            "El cupón no existe, está inactivo o está fuera de vigencia."
        )
    usos = AplicacionCupon.objects.filter(cupon=cupon).filter(
        Q(cita__estado__in=["CONFIRMADA", "EN_ATENCION", "COMPLETADA", "NO_ASISTIO"])
        | Q(cita__estado="PENDIENTE", cita__expira_en__gt=ahora)
        | Q(cita__estado="PENDIENTE", cita__pago__captura_solicitada_en__isnull=False)
    )
    if (
        usos.count() >= cupon.max_usos
        or usos.filter(cliente=cliente).count() >= cupon.limite_cliente
    ):
        raise ValidationError("El cupón alcanzó su límite de uso.")
    descuento = (
        precio * cupon.valor / 100 if cupon.tipo == "PORCENTAJE" else cupon.valor
    ).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    if descuento <= 0 or descuento >= precio:
        raise ValidationError(
            "Este descuento no permite completar el pago del servicio seleccionado."
        )
    return cupon, descuento


def registrar_movimiento(*args, **kwargs):
    try:
        return _registrar_movimiento(*args, **kwargs)
    except IntegrityError:
        raise ValidationError(
            "La solicitud ya fue procesada o el inventario cambió. Consulta los movimientos."
        ) from None
