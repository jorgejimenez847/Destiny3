from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import time
from decimal import Decimal
from unittest.mock import patch
import uuid
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connections, close_old_connections
from django.test import TransactionTestCase
from django.utils import timezone
from usuarios.models import Usuario
from servicios.models import Servicio
from barberos.models import PerfilBarbero, Horario
from reservas.models import Cita, Pago
from reservas.servicios import crear_cita, procesar_pago, registrar_latido
from reservas.tests.base import momento
from .models import Insumo, Movimiento, Llegada, ConfiguracionComision, Comision, Cupon
from .servicios import (
    registrar_movimiento,
    validar_llegada,
    generar_comision,
    liquidar_comision,
)


class ConcurrenciaOperacionesTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.admin = Usuario.objects.create_user(username="administrador", rol="ADMIN")
        self.cliente = Usuario.objects.create_user(username="cliente", rol="CLIENTE")
        self.usuario = Usuario.objects.create_user(username="barbero", rol="BARBERO")
        self.barbero = PerfilBarbero.objects.create(
            usuario=self.usuario, especialidad="Cortes"
        )
        self.servicio = Servicio.objects.create(
            nombre="Corte", precio=8, duracion_minutos=30
        )
        self.barbero.servicios.add(self.servicio)
        Horario.objects.create(
            barbero=self.barbero, dia=0, inicio=time(9), fin=time(17)
        )
        registrar_latido()

    def paralelo(self, funciones):
        barrera = Barrier(len(funciones))

        def ejecutar(funcion):
            close_old_connections()
            try:
                barrera.wait(timeout=15)
                return funcion()
            finally:
                connections["default"].close()

        with ThreadPoolExecutor(max_workers=len(funciones)) as pool:
            return list(pool.map(ejecutar, funciones))

    def reservar(self):
        return crear_cita(
            self.cliente,
            self.barbero.pk,
            self.servicio.pk,
            momento(9),
            uuid.uuid4(),
            Decimal("8"),
        )

    def confirmada(self):
        cita = self.reservar()
        Pago.objects.filter(cita=cita).update(orden_id="ORDEN-TEST", estado="CREADO")
        orden = {
            "id": "ORDEN-TEST",
            "intent": "CAPTURE",
            "status": "COMPLETED",
            "purchase_units": [
                {
                    "reference_id": str(cita.pk),
                    "custom_id": str(cita.pk),
                    "amount": {"value": "8.00", "currency_code": "USD"},
                    "payments": {
                        "captures": [
                            {
                                "id": "CAPTURA-TEST",
                                "status": "COMPLETED",
                                "amount": {"value": "8.00", "currency_code": "USD"},
                            }
                        ]
                    },
                }
            ],
        }
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar.return_value = orden
            procesar_pago(cita.pk)
        cita.refresh_from_db()
        return cita

    def test_dos_consumos_no_dejan_stock_negativo(self):
        insumo = Insumo.objects.create(nombre="Cuchillas", unidad="unidades")
        registrar_movimiento(self.admin, insumo.pk, "ENTRADA", 1, uuid.uuid4())

        def consumir():
            try:
                registrar_movimiento(self.admin, insumo.pk, "CONSUMO", 1, uuid.uuid4())
                return "registrado"
            except ValidationError:
                return "rechazado"

        self.assertCountEqual(
            self.paralelo([consumir, consumir]), ["registrado", "rechazado"]
        )
        insumo.refresh_from_db()
        self.assertEqual(insumo.cantidad, 0)

    def test_misma_solicitud_no_duplica_movimiento(self):
        insumo = Insumo.objects.create(nombre="Gel", unidad="ml")
        solicitud = uuid.uuid4()
        self.paralelo(
            [
                lambda: registrar_movimiento(
                    self.admin, insumo.pk, "ENTRADA", 5, solicitud
                ),
                lambda: registrar_movimiento(
                    self.admin, insumo.pk, "ENTRADA", 5, solicitud
                ),
            ]
        )
        insumo.refresh_from_db()
        self.assertEqual(insumo.cantidad, 5)
        self.assertEqual(Movimiento.objects.count(), 1)

    def test_codigo_de_llegada_se_valida_una_vez_en_paralelo(self):
        cita = self.confirmada()
        codigo = cita.llegada.codigo

        def validar():
            try:
                validar_llegada(self.usuario, cita.pk, codigo)
                return "registrada"
            except ValidationError:
                return "rechazada"

        with patch("operaciones.servicios.timezone", wraps=timezone) as reloj:
            reloj.now.return_value = cita.inicio
            reloj.localdate.side_effect = lambda valor=None: timezone.localdate(
                valor or cita.inicio
            )
            self.assertCountEqual(
                self.paralelo([validar, validar]), ["registrada", "rechazada"]
            )
        self.assertEqual(
            Llegada.objects.filter(cita=cita, fecha__isnull=False).count(), 1
        )

    def test_generacion_y_liquidacion_no_duplican_comisiones(self):
        cita = self.confirmada()
        Cita.objects.filter(pk=cita.pk).update(estado="COMPLETADA")
        ConfiguracionComision.objects.create(barbero=self.barbero, porcentaje=30)

        def generar():
            return generar_comision(
                Cita.objects.select_related("pago").get(pk=cita.pk)
            ).pk

        ids = self.paralelo([generar, generar])
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(Comision.objects.count(), 1)
        self.paralelo(
            [
                lambda: liquidar_comision(self.admin, ids[0]),
                lambda: liquidar_comision(self.admin, ids[0]),
            ]
        )
        self.assertEqual(Comision.objects.filter(liquidada_en__isnull=False).count(), 1)

    def test_cupon_con_un_uso_no_se_aplica_a_dos_reservas_simultaneas(self):
        from datetime import timedelta

        ahora = timezone.now()
        Cupon.objects.create(
            codigo="UNICO",
            tipo="FIJO",
            valor=1,
            desde=ahora - timedelta(days=1),
            hasta=ahora + timedelta(days=1),
            max_usos=1,
        )
        cliente2 = Usuario.objects.create_user(username="cliente2", rol="CLIENTE")

        def reservar(cliente, hora):
            try:
                crear_cita(
                    cliente=cliente,
                    barbero_id=self.barbero.pk,
                    servicio_id=self.servicio.pk,
                    inicio=momento(hora),
                    solicitud_id=uuid.uuid4(),
                    precio_esperado=Decimal("8"),
                    cupon_codigo="UNICO",
                    descuento_esperado=Decimal("1"),
                )
                return "creada"
            except ValidationError:
                return "rechazada"

        self.assertCountEqual(
            self.paralelo(
                [lambda: reservar(self.cliente, 9), lambda: reservar(cliente2, 10)]
            ),
            ["creada", "rechazada"],
        )
        self.assertEqual(Cita.objects.count(), 1)
