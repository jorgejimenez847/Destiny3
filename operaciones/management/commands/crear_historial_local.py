import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify
from usuarios.models import Usuario
from usuarios.management.commands.crear_poblacion_local import CLIENTES, BARBEROS
from barberos.models import PerfilBarbero, Ocupacion
from reservas.models import Cita, Pago, EventoCita, SolicitudCancelacion
from operaciones.models import Llegada, Comision, Resena, Insumo, Movimiento
from operaciones.servicios import (
    generar_comision,
    liquidar_comision,
    guardar_resena,
    registrar_movimiento,
)


def usuarios_locales(nombres, rol):
    claves = [
        slugify(nombre).replace("-", ".") + str(27 + i)
        for i, nombre in enumerate(nombres)
    ]
    return list(Usuario.objects.filter(username__in=claves, rol=rol).order_by("pk"))


class Command(BaseCommand):
    help = (
        "Genera actividad local identificable sin contactar PayPal ni enviar correos."
    )

    def add_arguments(self, parser):
        parser.add_argument("--cantidad", type=int, default=180)

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("El historial local solo puede generarse en desarrollo.")
        cantidad = options["cantidad"]
        if not 1 <= cantidad <= 200:
            raise CommandError("La cantidad debe estar entre 1 y 200.")
        clientes = usuarios_locales(CLIENTES, "CLIENTE")
        usuarios_barberos = usuarios_locales(BARBEROS, "BARBERO")
        perfiles = list(
            PerfilBarbero.objects.filter(
                usuario__in=usuarios_barberos, activo=True
            ).order_by("pk")
        )
        actor = Usuario.objects.filter(rol="ADMIN", is_active=True).first()
        if not clientes or not perfiles or not actor:
            raise CommandError(
                "Ejecuta primero crear_poblacion_local y preparar_operaciones_locales."
            )
        nuevas = 0
        hoy = timezone.localdate()
        ahora = timezone.now()
        for i in range(cantidad):
            identificador = uuid.uuid5(
                uuid.NAMESPACE_URL, f"thirdcut:historial-local:{i}"
            )
            if Cita.objects.filter(pk=identificador).exists():
                continue
            perfil = perfiles[i % len(perfiles)]
            servicios = list(perfil.servicios.filter(activo=True).order_by("pk"))
            if not servicios:
                continue
            servicio = servicios[(i // len(perfiles)) % len(servicios)]
            cliente = clientes[i % len(clientes)]
            futura = i >= 160
            fecha = (
                hoy + timedelta(days=(i - 159) * 2)
                if futura
                else hoy - timedelta(days=i + 1)
            )
            if fecha.weekday() == 6:
                fecha += timedelta(days=1 if futura else -1)
            inicio = timezone.make_aware(
                datetime.combine(fecha, time(11)), timezone.get_default_timezone()
            )
            fin = inicio + timedelta(minutes=servicio.duracion_minutos)
            creada = (
                ahora - timedelta(minutes=2) if futura else inicio - timedelta(days=3)
            )
            estado = (
                ("PENDIENTE" if i < 162 else "CONFIRMADA")
                if futura
                else (
                    ["COMPLETADA"] * 6
                    + [
                        "NO_ASISTIO",
                        "CANCELADA",
                        "CANCELADA",
                        "EXPIRADA" if i % 2 else "PAGO_FALLIDO",
                    ]
                )[i % 10]
            )
            pagada = (
                estado in ("COMPLETADA", "NO_ASISTIO", "CONFIRMADA")
                or not futura
                and i % 10 == 7
            )
            activa = estado in ("COMPLETADA", "NO_ASISTIO", "CONFIRMADA", "PENDIENTE")
            try:
                with transaction.atomic():
                    PerfilBarbero.objects.select_for_update().get(pk=perfil.pk)
                    if Cita.objects.filter(pk=identificador).exists():
                        continue
                    if (
                        activa
                        and Ocupacion.objects.filter(
                            barbero=perfil, activa=True, inicio__lt=fin, fin__gt=inicio
                        ).exists()
                    ):
                        continue
                    ocupacion = Ocupacion(
                        barbero=perfil,
                        servicio=servicio,
                        inicio=inicio,
                        fin=fin,
                        activa=activa,
                        referencia="Historial local",
                    )
                    Ocupacion.objects.bulk_create([ocupacion])
                    cita = Cita(
                        pk=identificador,
                        solicitud_id=identificador,
                        es_local=True,
                        cliente=cliente,
                        barbero=perfil,
                        servicio=servicio,
                        ocupacion=ocupacion,
                        cliente_nombre=cliente.get_full_name(),
                        servicio_nombre=servicio.nombre,
                        barbero_nombre=str(perfil),
                        inicio=inicio,
                        fin=fin,
                        duracion_minutos=servicio.duracion_minutos,
                        precio=servicio.precio,
                        precio_original=servicio.precio,
                        estado=estado,
                        expira_en=min(creada + timedelta(minutes=10), inicio),
                    )
                    Cita.objects.bulk_create([cita])
                    Cita.objects.filter(pk=cita.pk).update(
                        creada_en=creada, actualizada_en=fin if not futura else creada
                    )
                    pago = Pago.objects.create(
                        cita=cita,
                        estado=(
                            "COMPLETADO"
                            if pagada
                            else (
                                "NUEVO"
                                if estado == "PENDIENTE"
                                else (
                                    "FALLIDO" if estado == "PAGO_FALLIDO" else "CERRADO"
                                )
                            )
                        ),
                        orden_id="LOCAL-O" + identificador.hex if pagada else None,
                        captura_id="LOCAL-C" + identificador.hex if pagada else None,
                        importe_capturado=servicio.precio if pagada else None,
                        moneda_capturada="USD" if pagada else "",
                        captura_solicitada_en=(
                            creada + timedelta(minutes=1) if pagada else None
                        ),
                        detalle="Pago registrado." if pagada else "",
                    )

                    def evento(anterior, nuevo, motivo, responsable, fecha_evento):
                        registro = EventoCita.objects.create(
                            cita=cita,
                            anterior=anterior,
                            nuevo=nuevo,
                            motivo=motivo,
                            actor=responsable,
                        )
                        EventoCita.objects.filter(pk=registro.pk).update(
                            fecha=fecha_evento
                        )

                    evento(
                        "",
                        "PENDIENTE",
                        "Selección del servicio y horario.",
                        cliente,
                        creada,
                    )
                    if pagada:
                        evento(
                            "PENDIENTE",
                            "CONFIRMADA",
                            "Pago registrado.",
                            None,
                            creada + timedelta(minutes=2),
                        )
                    if estado == "COMPLETADA":
                        Llegada.objects.create(
                            cita=cita, fecha=inicio, validada_por=perfil.usuario
                        )
                        evento(
                            "CONFIRMADA",
                            "EN_ATENCION",
                            "Inicio de la atención.",
                            perfil.usuario,
                            inicio,
                        )
                        evento(
                            "EN_ATENCION",
                            "COMPLETADA",
                            "Atención completada.",
                            perfil.usuario,
                            fin,
                        )
                        comision = generar_comision(cita)
                        Comision.objects.filter(pk=comision.pk).update(creada_en=fin)
                        if i % 3:
                            liquidar_comision(actor, comision.pk)
                            Comision.objects.filter(pk=comision.pk).update(
                                liquidada_en=fin + timedelta(days=1)
                            )
                    elif estado == "CONFIRMADA":
                        Llegada.objects.create(cita=cita)
                    elif estado == "NO_ASISTIO":
                        evento(
                            "CONFIRMADA",
                            estado,
                            "El cliente no asistió.",
                            perfil.usuario,
                            inicio + timedelta(minutes=20),
                        )
                    elif estado == "CANCELADA":
                        if pagada:
                            solicitud = SolicitudCancelacion.objects.create(
                                cita=cita,
                                solicitante=cliente,
                                motivo="Cambio de planes",
                                solicitada_en=creada + timedelta(hours=1),
                                finalizada_en=creada + timedelta(hours=2),
                            )
                            pago.estado = "REEMBOLSADO"
                            pago.reembolso_id = (
                                "LOCAL-R" + pago.solicitud_reembolsar.hex
                            )
                            pago.reembolso_estado = "COMPLETED"
                            pago.reembolso_iniciado_en = solicitud.solicitada_en
                            pago.reembolso_finalizado_en = solicitud.finalizada_en
                            pago.detalle = "Reembolso registrado. Reserva cancelada."
                            pago.save()
                        evento(
                            "CONFIRMADA" if pagada else "PENDIENTE",
                            estado,
                            "Cancelación por cambio de planes.",
                            cliente,
                            (
                                creada + timedelta(hours=2)
                                if pagada
                                else creada + timedelta(minutes=4)
                            ),
                        )
                    elif estado in ("EXPIRADA", "PAGO_FALLIDO"):
                        evento(
                            "PENDIENTE",
                            estado,
                            "Finalizó el proceso de pago sin confirmar la reserva.",
                            None,
                            creada + timedelta(minutes=10),
                        )
                    nuevas += 1
            except IntegrityError:
                continue
        existentes = Resena.objects.filter(cita__es_local=True).count()
        comentarios = [
            "Me atendieron a la hora acordada y el corte quedó bien.",
            "Buen trato y un acabado cuidado.",
            "Me gustó cómo quedó la barba.",
            "La atención estuvo bien, aunque esperé un poco.",
            "Escucharon lo que pedí y trabajaron con cuidado.",
            "El corte estuvo correcto; la próxima vez pediré un poco menos de largo.",
        ]
        for i, cita in enumerate(
            Cita.objects.filter(es_local=True, estado="COMPLETADA", resena__isnull=True)
            .select_related("cliente", "barbero", "pago")
            .order_by("inicio")[: max(0, 70 - existentes)]
        ):
            resena = guardar_resena(
                cita.cliente, cita.pk, [5, 4, 4, 3, 5, 3][i % 6], comentarios[i % 6]
            )
            Resena.objects.filter(pk=resena.pk).update(
                fecha=cita.fin + timedelta(hours=4)
            )
        for cita in Cita.objects.filter(
            es_local=True, estado="COMPLETADA", servicio_nombre__icontains="barba"
        ):
            for nombre in ("Cuchillas", "Guantes"):
                insumo = Insumo.objects.filter(nombre=nombre, activo=True).first()
                solicitud = uuid.uuid5(
                    uuid.NAMESPACE_URL, f"thirdcut:consumo:{cita.pk}:{nombre}"
                )
                if (
                    insumo
                    and not Movimiento.objects.filter(solicitud=solicitud).exists()
                ):
                    try:
                        registrar_movimiento(
                            actor, insumo.pk, "CONSUMO", 1, solicitud, cita.pk
                        )
                    except ValidationError:
                        pass
        self.stdout.write(
            f"Reservas locales nuevas: {nuevas}. Total local: {Cita.objects.filter(es_local=True).count()}. Reseñas locales: {Resena.objects.filter(cita__es_local=True).count()}. Sin llamadas a PayPal ni correos externos."
        )
