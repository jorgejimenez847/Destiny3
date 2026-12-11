from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
import uuid
from unittest.mock import patch
from PIL import Image
from django.core.cache import cache
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from reservas.tests.base import ReservaTestCase
from reservas.servicios import procesar_pago, cambiar_estado_operativo
from reservas.models import Cita, Pago
from .models import Insumo, Movimiento, Comision, ConfiguracionComision, Llegada, Estilo
from .forms import EstiloCorteForm
from .servicios import (
    registrar_movimiento,
    liquidar_comision,
    generar_comision,
    validar_llegada,
)


class OperacionesTests(ReservaTestCase):
    def confirmada(self):
        cita = self.con_orden()
        with patch("reservas.servicios.PayPalClient") as factory:
            factory._id.side_effect = lambda x: x
            factory.return_value.consultar.return_value = self.orden(
                cita, "COMPLETED", self.captura()
            )
            procesar_pago(cita.pk)
        cita.refresh_from_db()
        return cita

    def test_inventario_idempotente_y_sin_existencias_negativas(self):
        insumo = Insumo.objects.create(nombre="Cuchillas", unidad="unidades", minimo=2)
        solicitud = uuid.uuid4()
        for _ in range(2):
            registrar_movimiento(self.admin, insumo.pk, "ENTRADA", "5", solicitud)
        self.assertEqual(Movimiento.objects.count(), 1)
        registrar_movimiento(self.admin, insumo.pk, "CONSUMO", "3", uuid.uuid4())
        insumo.refresh_from_db()
        self.assertEqual(insumo.cantidad, 2)
        self.assertTrue(insumo.requiere_reposicion)
        with self.assertRaises(ValidationError):
            registrar_movimiento(self.admin, insumo.pk, "CONSUMO", "3", uuid.uuid4())
        insumo.refresh_from_db()
        self.assertEqual(insumo.cantidad, 2)

    def test_movimientos_no_reutilizan_solicitud_con_datos_distintos(self):
        insumo = Insumo.objects.create(nombre="Gel", unidad="ml")
        solicitud = uuid.uuid4()
        registrar_movimiento(self.admin, insumo.pk, "ENTRADA", 5, solicitud)
        with self.assertRaises(ValidationError):
            registrar_movimiento(self.admin, insumo.pk, "ENTRADA", 6, solicitud)
        with self.assertRaises(PermissionDenied):
            registrar_movimiento(self.cliente, insumo.pk, "ENTRADA", 5, uuid.uuid4())

    def test_comision_historica_y_liquidacion_idempotente(self):
        cita = self.confirmada()
        ConfiguracionComision.objects.create(barbero=self.barbero, porcentaje=25)
        with patch("reservas.servicios.timezone", wraps=timezone) as reloj:
            reloj.now.return_value = cita.fin
            cambiar_estado_operativo(cita.pk, "EN_ATENCION", self.usuario)
            cambiar_estado_operativo(cita.pk, "COMPLETADA", self.usuario)
        comision = Comision.objects.get(cita=cita)
        self.assertEqual(comision.importe, Decimal("2.00"))
        ConfiguracionComision.objects.filter(barbero=self.barbero).update(porcentaje=90)
        cita.refresh_from_db()
        generar_comision(cita)
        comision.refresh_from_db()
        self.assertEqual(comision.porcentaje, 25)
        liquidar_comision(self.admin, comision.pk)
        fecha = Comision.objects.get(pk=comision.pk).liquidada_en
        liquidar_comision(self.admin, comision.pk)
        self.assertEqual(Comision.objects.get(pk=comision.pk).liquidada_en, fecha)
        with self.assertRaises(PermissionDenied):
            liquidar_comision(self.usuario, comision.pk)

    def test_no_comision_ni_consumo_asociado_a_reserva_pendiente(self):
        cita = self.reservar()
        insumo = Insumo.objects.create(nombre="Loción", unidad="ml")
        with self.assertRaises(ValidationError):
            generar_comision(cita)
        with self.assertRaises(ValidationError):
            registrar_movimiento(
                self.admin, insumo.pk, "CONSUMO", 1, uuid.uuid4(), cita.pk
            )

    def test_codigo_llegada_una_sola_vez_y_solo_por_barbero_asignado(self):
        cache.clear()
        cita = self.confirmada()
        llegada = Llegada.objects.get(cita=cita)
        with self.assertRaises(PermissionDenied):
            validar_llegada(self.otro_usuario, cita.pk, llegada.codigo)
        with patch(
            "operaciones.servicios.timezone.localdate",
            return_value=timezone.localdate(cita.inicio),
        ):
            validar_llegada(self.usuario, cita.pk, llegada.codigo)
            with self.assertRaises(ValidationError):
                validar_llegada(self.usuario, cita.pk, llegada.codigo)
        llegada.refresh_from_db()
        self.assertEqual(llegada.validada_por, self.usuario)

    def test_codigo_no_valida_canceladas_ni_intentos_repetidos(self):
        cache.clear()
        cita = self.confirmada()
        codigo = cita.llegada.codigo
        Cita.objects.filter(pk=cita.pk).update(estado="CANCELADA")
        with self.assertRaises(ValidationError):
            validar_llegada(self.usuario, cita.pk, codigo)
        for _ in range(6):
            with self.assertRaises(ValidationError):
                validar_llegada(self.usuario, cita.pk, "incorrecto")

    def test_estilos_validan_foto_y_se_seleccionan_sin_cambiar_el_importe(self):
        with TemporaryDirectory() as carpeta, override_settings(MEDIA_ROOT=carpeta):
            imagen = BytesIO()
            Image.new("RGB", (20, 20)).save(imagen, format="PNG")
            foto = SimpleUploadedFile(
                "corte.png", imagen.getvalue(), content_type="image/png"
            )
            datos = {
                "nombre": "Degradado bajo",
                "descripcion": "Laterales cortos",
                "procedencia": "Archivo propio",
                "licencia": "Uso autorizado",
                "activo": True,
            }
            form = EstiloCorteForm(datos, {"foto": foto})
            self.assertTrue(form.is_valid(), form.errors)
            estilo = form.save()
            cita = self.reservar(estilo_id=estilo.pk)
            self.assertEqual(cita.precio, Decimal("8.00"))
            self.assertEqual(cita.duracion_minutos, 30)
            estilo.nombre = "Otro nombre"
            estilo.save()
            cita.refresh_from_db()
            self.assertEqual(cita.estilo_nombre, "Degradado bajo")
            malo = EstiloCorteForm(
                datos, {"foto": SimpleUploadedFile("corte.png", b"no es una imagen")}
            )
            self.assertFalse(malo.is_valid())

    def test_paneles_formularios_y_permisos(self):
        for actor in (self.cliente, self.usuario):
            self.client.force_login(actor)
            self.assertEqual(
                self.client.get(reverse("operaciones:panel")).status_code, 403
            )
        self.client.force_login(self.admin)
        for nombre in (
            "panel",
            "estilo_crear",
            "insumo_crear",
            "comision_crear",
            "movimiento",
        ):
            self.assertEqual(
                self.client.get(reverse("operaciones:" + nombre)).status_code, 200
            )
        self.assertEqual(
            self.client.post(reverse("operaciones:insumo_crear"), {}).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("operaciones:estilos")).status_code, 200
        )

    def test_reprogramacion_es_atomica_y_rota_codigo_sin_cambiar_pago(self):
        from .servicios import reprogramar
        from reservas.tests.base import momento

        cita = self.confirmada()
        codigo = cita.llegada.codigo
        captura = cita.pago.captura_id
        solicitud = uuid.uuid4()
        reprogramar(self.cliente, cita.pk, momento(10), "Cambio de horario", solicitud)
        reprogramar(self.cliente, cita.pk, momento(10), "Cambio de horario", solicitud)
        cita.refresh_from_db()
        self.assertEqual(cita.inicio, momento(10))
        self.assertNotEqual(cita.llegada.codigo, codigo)
        self.assertEqual(cita.pago.captura_id, captura)
        self.assertEqual(cita.precio, Decimal("8.00"))
        with self.assertRaises(ValidationError):
            reprogramar(
                self.cliente, cita.pk, momento(12), "Cruza descanso", uuid.uuid4()
            )
        cita.refresh_from_db()
        self.assertEqual(cita.inicio, momento(10))
        self.assertEqual(cita.ocupacion.inicio, momento(10))

    def test_reprogramacion_rechaza_ajenos_y_citas_sin_24_horas(self):
        from .servicios import reprogramar
        from reservas.tests.base import momento

        cita = self.confirmada()
        with self.assertRaises(PermissionDenied):
            reprogramar(self.otro_usuario, cita.pk, momento(10), "Cambio", uuid.uuid4())
        with patch(
            "operaciones.servicios.timezone.now",
            return_value=cita.inicio - timedelta(hours=23),
        ):
            with self.assertRaises(ValidationError):
                reprogramar(self.cliente, cita.pk, momento(10), "Cambio", uuid.uuid4())

    def test_resena_unica_y_solo_despues_de_completar(self):
        from .servicios import guardar_resena

        cita = self.confirmada()
        with self.assertRaises(ValidationError):
            guardar_resena(self.cliente, cita.pk, 4, "Buen corte")
        Cita.objects.filter(pk=cita.pk).update(estado="COMPLETADA")
        guardar_resena(self.cliente, cita.pk, 4, "Buen corte, atención puntual")
        with self.assertRaises(ValidationError):
            guardar_resena(self.cliente, cita.pk, 5, "Otra opinión")
        with self.assertRaises(PermissionDenied):
            guardar_resena(self.usuario, cita.pk, 5, "Opinión ajena")

    def test_correos_idempotentes_y_fallos_no_deshacen_la_reserva(self):
        from .models import Correo
        from .servicios import encolar_correo, procesar_correos

        self.cliente.email = "ana@example.com"
        self.cliente.save()
        cita = self.confirmada()
        encolar_correo(cita, "CONFIRMACION")
        self.assertEqual(
            Correo.objects.filter(cita=cita, tipo="CONFIRMACION").count(), 1
        )
        with patch(
            "django.core.mail.EmailMessage.send", side_effect=RuntimeError("SMTP")
        ):
            procesar_correos()
        cita.refresh_from_db()
        self.assertEqual(cita.estado, "CONFIRMADA")
        self.assertIsNone(Correo.objects.get(cita=cita, tipo="CONFIRMACION").enviado_en)
        Correo.objects.update(procesando_hasta=None)
        with patch("django.core.mail.EmailMessage.send", return_value=1) as enviar:
            procesar_correos()
            procesar_correos()
            enviar.assert_called_once()

    def test_cupon_importe_historico_y_limite_por_cliente(self):
        from .models import Cupon, AplicacionCupon
        from .servicios import resolver_cupon

        ahora = timezone.now()
        cupon = Cupon.objects.create(
            codigo="CORTE10",
            tipo="PORCENTAJE",
            valor=10,
            desde=ahora - timedelta(days=1),
            hasta=ahora + timedelta(days=3),
        )
        cita = self.reservar(cupon_codigo="corte10", descuento_esperado=Decimal(".80"))
        self.assertEqual(cita.precio, Decimal("7.20"))
        self.assertEqual(cita.precio_original, Decimal("8.00"))
        self.assertEqual(cita.descuento, Decimal(".80"))
        self.assertEqual(
            AplicacionCupon.objects.get(cita=cita).descuento, Decimal(".80")
        )
        with self.assertRaises(ValidationError):
            resolver_cupon("CORTE10", self.cliente, Decimal("8"))
        cupon.valor = 20
        cupon.save()
        cita.refresh_from_db()
        self.assertEqual(cita.precio, Decimal("7.20"))

    def test_cupon_cambiado_vencido_y_gratuito_no_crea_reservas(self):
        from .models import Cupon

        ahora = timezone.now()
        cupon = Cupon.objects.create(
            codigo="CAMBIO",
            tipo="FIJO",
            valor=1,
            desde=ahora - timedelta(days=1),
            hasta=ahora + timedelta(days=3),
        )
        with self.assertRaises(ValidationError):
            self.reservar(cupon_codigo="CAMBIO", descuento_esperado=Decimal("2"))
        cupon.valor = 8
        cupon.save()
        with self.assertRaises(ValidationError):
            self.reservar(cupon_codigo="CAMBIO")
        cupon.hasta = ahora - timedelta(seconds=1)
        cupon.save()
        with self.assertRaises(ValidationError):
            self.reservar(cupon_codigo="CAMBIO")
        self.assertFalse(Cita.objects.exists())

    def test_reportes_respetan_filtros_y_permisos(self):
        from pypdf import PdfReader

        cita = self.reservar()
        url = reverse("operaciones:reporte")
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        respuesta = self.client.get(url, {"estado": "CANCELADA"})
        self.assertEqual(respuesta.status_code, 200)
        texto = "".join(
            p.extract_text() for p in PdfReader(BytesIO(respuesta.content)).pages
        )
        self.assertIn("No hay reservas", texto)
        self.assertNotIn(cita.cliente_nombre, texto)
        self.assertEqual(self.client.get(url, {"desde": "incorrecto"}).status_code, 400)

    def test_preferencias_espera_resenas_y_cupones_tienen_rutas_funcionales(self):
        self.client.force_login(self.cliente)
        for nombre in ("preferencias", "espera", "barberos"):
            self.assertEqual(
                self.client.get(reverse("operaciones:" + nombre)).status_code, 200
            )
        cita = self.reservar()
        for nombre in ("reprogramar", "resena"):
            self.assertEqual(
                self.client.get(
                    reverse("operaciones:" + nombre, args=[cita.pk])
                ).status_code,
                200,
            )
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(reverse("operaciones:cupon_crear")).status_code, 200
        )

    @override_settings(DEBUG=True)
    def test_historial_local_no_verifica_paypal_ni_emite_comprobantes_externos(self):
        cita = self.confirmada()
        Cita.objects.filter(pk=cita.pk).update(es_local=True)
        Pago.objects.filter(cita=cita).update(
            orden_id="LOCAL-O" + cita.pk.hex, captura_id="LOCAL-C" + cita.pk.hex
        )
        cita.refresh_from_db()
        self.assertFalse(cita.pago.captura_verificada)
        self.assertTrue(cita.pago.captura_para_operar)
        self.assertFalse(cita.comprobante_disponible)
        from reservas.servicios import cancelar_cita

        with patch("reservas.paypal.requests.Session") as externo:
            cancelar_cita(cita.pk, self.cliente, "Cambio de planes")
            externo.assert_not_called()
        cita.refresh_from_db()
        self.assertEqual(cita.estado, "CANCELADA")
        self.assertEqual(cita.pago.estado, "REEMBOLSADO")
        self.assertTrue(cita.pago.reembolso_id.startswith("LOCAL-"))

    @override_settings(DEBUG=False)
    def test_referencias_locales_se_bloquean_fuera_de_desarrollo(self):
        from reservas.paypal import PayPalClient, PayPalError

        cita = self.confirmada()
        Cita.objects.filter(pk=cita.pk).update(es_local=True)
        Pago.objects.filter(cita=cita).update(
            orden_id="LOCAL-O" + cita.pk.hex, captura_id="LOCAL-C" + cita.pk.hex
        )
        cita.refresh_from_db()
        self.assertFalse(cita.pago.captura_para_operar)
        self.assertFalse(cita.puede_cancelarse)
        with self.assertRaises(PayPalError):
            PayPalClient._id(cita.pago.captura_id)

    @override_settings(DEBUG=True)
    def test_generador_local_es_reproducible_y_no_contacta_servicios_externos(self):
        from pathlib import Path
        from io import StringIO
        from django.core.management import call_command

        with TemporaryDirectory() as carpeta, override_settings(BASE_DIR=Path(carpeta)):
            Path(carpeta, ".gitignore").write_text("/credenciales_locales.txt\n")
            call_command("crear_poblacion_local", stdout=StringIO())
            call_command("preparar_operaciones_locales", stdout=StringIO())
            with patch("reservas.paypal.requests.Session") as paypal, patch(
                "django.core.mail.EmailMessage.send"
            ) as correo:
                call_command("crear_historial_local", cantidad=3, stdout=StringIO())
                conteos = (
                    Cita.objects.count(),
                    Comision.objects.count(),
                    Movimiento.objects.count(),
                )
                call_command("crear_historial_local", cantidad=3, stdout=StringIO())
                self.assertEqual(
                    (
                        Cita.objects.count(),
                        Comision.objects.count(),
                        Movimiento.objects.count(),
                    ),
                    conteos,
                )
                paypal.assert_not_called()
                correo.assert_not_called()
            self.assertEqual(Cita.objects.filter(es_local=True).count(), 3)
            self.assertEqual(Cita.objects.filter(es_local=False).count(), 0)

    def test_reprogramar_invalida_recordatorios_y_confirmaciones_sin_enviar(self):
        from .models import Correo
        from .servicios import reprogramar, encolar_correo, procesar_correos
        from reservas.tests.base import momento

        self.cliente.email = "cliente@example.com"
        self.cliente.save()
        cita = self.confirmada()
        encolar_correo(cita, "RECORDATORIO", extra=cita.inicio.isoformat())
        reprogramar(
            self.cliente, cita.pk, momento(10), "Cambio de horario", uuid.uuid4()
        )
        with patch("django.core.mail.EmailMessage.send", return_value=1) as enviar:
            procesar_correos()
        enviar.assert_called_once()
        self.assertEqual(
            Correo.objects.filter(
                tipo="REPROGRAMACION", enviado_en__isnull=False
            ).count(),
            1,
        )
        self.assertFalse(
            Correo.objects.filter(
                tipo="RECORDATORIO", enviado_en__isnull=False
            ).exists()
        )

    def test_envio_sin_destinatarios_aceptados_no_se_marca_completado(self):
        from .models import Correo
        from .servicios import procesar_correos

        self.cliente.email = "cliente@example.com"
        self.cliente.save()
        cita = self.confirmada()
        with patch("django.core.mail.EmailMessage.send", return_value=0):
            procesar_correos()
        self.assertIsNone(Correo.objects.get(cita=cita).enviado_en)

    def test_descuento_se_verifica_cobra_y_reembolsa_por_el_importe_final(self):
        from .models import Cupon
        from reservas.servicios import cancelar_cita

        ahora = timezone.now()
        Cupon.objects.create(
            codigo="FINAL10",
            tipo="PORCENTAJE",
            valor=10,
            desde=ahora - timedelta(days=1),
            hasta=ahora + timedelta(days=2),
        )
        cita = self.reservar(cupon_codigo="FINAL10", descuento_esperado=Decimal(".80"))
        pago = cita.pago
        pago.orden_id, pago.receptor_id, pago.estado = (
            "ORDEN-TEST",
            "RECEPTOR-TEST",
            Pago.Estado.CREADO,
        )
        pago.save()
        orden = self.orden(cita, "COMPLETED", self.captura(importe="7.20"))
        orden["purchase_units"][0]["amount"]["value"] = "7.20"
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar.return_value = orden
            procesar_pago(cita.pk)
        cita.refresh_from_db()
        self.assertTrue(cita.comprobante_disponible)
        self.assertEqual(cita.pago.importe_capturado, Decimal("7.20"))
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.reembolsar.return_value = self.reembolso(importe="7.20")
            cancelar_cita(cita.pk, self.cliente, "Cambio de planes")
            api.return_value.reembolsar.assert_called_once()
            self.assertEqual(
                api.return_value.reembolsar.call_args.args[0].cita.precio,
                Decimal("7.20"),
            )
        cita.refresh_from_db()
        self.assertEqual(cita.pago.estado, Pago.Estado.REEMBOLSADO)
        self.assertFalse(cita.comprobante_disponible)

    def test_dashboard_no_presenta_importes_locales_como_pagos_verificados(self):
        from reservas.consultas import resumen_dashboard

        cita = self.confirmada()
        self.assertEqual(resumen_dashboard()["importe_confirmado"], Decimal("8.00"))
        Cita.objects.filter(pk=cita.pk).update(es_local=True)
        self.assertEqual(resumen_dashboard()["importe_confirmado"], Decimal("0.00"))

    def test_titulos_de_paneles_no_contienen_contenido_html(self):
        import re

        for usuario, nombre, titulo in [
            (self.admin, "panel_admin", "Panel administrativo"),
            (self.usuario, "panel_barbero", "Mi agenda"),
            (self.cliente, "panel_cliente", "Panel del cliente"),
        ]:
            self.client.force_login(usuario)
            respuesta = self.client.get(reverse("usuarios:" + nombre))
            self.assertEqual(
                re.search(
                    r"<title>(.*?)</title>", respuesta.content.decode(), re.S
                ).group(1),
                titulo + " | Third Cut",
            )

    def test_codigo_llegada_con_acentos_se_rechaza_sin_error_500(self):
        cache.clear()
        cita = self.confirmada()
        self.client.force_login(self.usuario)
        respuesta = self.client.post(
            reverse("operaciones:llegada", args=[cita.pk]),
            {"codigo": "código inválido"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "El código no coincide")
        self.assertIsNone(Llegada.objects.get(cita=cita).fecha)

    def test_preferencias_facilitan_la_reserva_sin_restringir_otros_servicios(self):
        from .models import Preferencia

        preferencias = Preferencia.objects.create(cliente=self.cliente)
        preferencias.servicios.add(self.servicio)
        preferencias.barberos.add(self.barbero)
        self.client.force_login(self.cliente)
        respuesta = self.client.get(reverse("barberos:disponibilidad"))
        form = respuesta.context["form"]
        self.assertFalse(form.is_bound)
        self.assertEqual(form.initial["servicio"], self.servicio.pk)
        self.assertEqual(form.initial["barbero"], self.barbero.pk)
        self.assertTrue(
            form.fields["servicio"].queryset.filter(pk=self.servicio.pk).exists()
        )

    def test_procesador_de_correo_no_depende_del_ciclo_financiero(self):
        from django.core.management import call_command
        from io import StringIO

        with patch(
            "operaciones.management.commands.procesar_correos.procesar_correos"
        ) as correo, patch(
            "operaciones.management.commands.procesar_correos.close_old_connections"
        ), patch(
            "reservas.servicios.ejecutar_ciclo"
        ) as pagos:
            call_command("procesar_correos", una_vez=True, stdout=StringIO())
            correo.assert_called_once()
            pagos.assert_not_called()
