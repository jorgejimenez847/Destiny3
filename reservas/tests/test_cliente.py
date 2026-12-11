from unittest.mock import patch
from reservas.tests.base import ReservaTestCase
from reservas.models import Cita
from reservas.servicios import procesar_pago, cancelar_cita


class ReembolsoDefinitivoTests(ReservaTestCase):
    def confirmada(self):
        cita = self.con_orden()
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar.return_value = self.orden(
                cita, "COMPLETED", self.captura()
            )
            procesar_pago(cita.pk)
        return Cita.objects.select_related("pago", "ocupacion").get(pk=cita.pk)

    def test_fallido_definitivo_no_se_programa_indefinidamente(self):
        cita = self.confirmada()
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.reembolsar.return_value = self.reembolso("FAILED")
            cancelar_cita(cita.pk, self.cliente, "Cambio de planes")
        cita.refresh_from_db()
        self.assertIsNone(cita.pago.proxima_revision)
        self.assertEqual(cita.pago.estado, "REEMBOLSO_REVISION")
        self.assertTrue(cita.ocupacion.activa)
        with patch("reservas.servicios.PayPalClient") as api:
            procesar_pago(cita.pk)
            api.assert_not_called()

    def fallida(self, estado="FAILED"):
        cita = self.confirmada()
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.reembolsar.return_value = self.reembolso(estado)
            cancelar_cita(cita.pk, self.cliente, "Cambio de planes")
        return Cita.objects.select_related("pago", "ocupacion").get(pk=cita.pk)

    def test_cancelled_conserva_estado_externo_y_proteccion(self):
        cita = self.fallida("CANCELLED")
        self.assertEqual(cita.pago.reembolso_estado, "CANCELLED")
        self.assertEqual(cita.pago.estado, "REEMBOLSO_REVISION")
        self.assertTrue(cita.cancelacion_pendiente)
        self.assertTrue(cita.ocupacion.activa)
        self.assertFalse(cita.comprobante_disponible)

    def test_administrador_concilia_sin_generar_otro_reembolso(self):
        from reservas.servicios import reconciliar_reembolso

        cita = self.fallida()
        referencia = cita.pago.solicitud_reembolsar
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar_reembolso.return_value = self.reembolso()
            reconciliar_reembolso(cita.pk, self.admin)
            api.return_value.reembolsar.assert_not_called()
            api.return_value.capturar.assert_not_called()
        cita.refresh_from_db()
        self.assertEqual(cita.estado, "CANCELADA")
        self.assertFalse(cita.ocupacion.activa)
        self.assertEqual(cita.pago.solicitud_reembolsar, referencia)
        self.assertTrue(cita.eventos.filter(actor=self.admin).exists())

    def test_conciliacion_incierta_no_reactiva_consultas_automaticas(self):
        from reservas.servicios import reconciliar_reembolso
        from reservas.paypal import PayPalError

        cita = self.fallida()
        with patch("reservas.servicios.PayPalClient") as api:
            api.return_value.consultar_reembolso.side_effect = PayPalError()
            reconciliar_reembolso(cita.pk, self.admin)
            api.return_value.reembolsar.assert_not_called()
        cita.refresh_from_db()
        self.assertEqual(cita.pago.estado, "REEMBOLSO_REVISION")
        self.assertIsNone(cita.pago.proxima_revision)
        self.assertTrue(cita.ocupacion.activa)

    def test_cliente_no_puede_conciliar(self):
        from django.core.exceptions import PermissionDenied
        from reservas.servicios import reconciliar_reembolso

        cita = self.fallida()
        with self.assertRaises(PermissionDenied), patch(
            "reservas.servicios.PayPalClient"
        ) as api:
            reconciliar_reembolso(cita.pk, self.cliente)
        api.assert_not_called()

    def test_retorno_valido_muestra_verificacion_automatica_y_token_ajeno_se_rechaza(
        self,
    ):
        from django.urls import reverse

        cita = self.con_orden()
        self.client.force_login(self.cliente)
        url = reverse("reservas:retorno", args=[cita.pk])
        with patch("reservas.views.procesar_pago") as pago:
            self.assertEqual(self.client.get(url, {"token": "AJENO"}).status_code, 400)
            r = self.client.get(url, {"token": cita.pago.orden_id})
            self.assertContains(r, "data-payment-check")
            pago.assert_not_called()
        cita.refresh_from_db()
        self.assertEqual(cita.estado, "PENDIENTE")

    def test_verificacion_automatica_valida_e_idempotente(self):
        from django.urls import reverse

        cita = self.con_orden()
        self.client.force_login(self.cliente)
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar.return_value = self.orden(
                cita, "COMPLETED", self.captura()
            )
            url = reverse("reservas:verificar", args=[cita.pk])
            r = self.client.post(url, HTTP_ACCEPT="application/json")
            self.assertFalse(r.json()["pendiente"])
            self.assertEqual(r.json()["estado"], "Confirmada")
            api.reset_mock()
            self.client.post(url, HTTP_ACCEPT="application/json")
            api.assert_not_called()

    def test_verificacion_automatica_no_confirma_importe_incorrecto(self):
        from django.urls import reverse

        cita = self.con_orden()
        self.client.force_login(self.cliente)
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar.return_value = self.orden(
                cita, "COMPLETED", self.captura(importe="0.01")
            )
            api.return_value.reembolsar.return_value = self.reembolso(importe="0.01")
            self.client.post(
                reverse("reservas:verificar", args=[cita.pk]),
                HTTP_ACCEPT="application/json",
            )
        cita.refresh_from_db()
        self.assertNotEqual(cita.estado, "CONFIRMADA")

    def test_verificar_y_cancelar_reserva_ajena_no_se_permite(self):
        from django.urls import reverse

        cita = self.con_orden()
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.post(reverse("reservas:verificar", args=[cita.pk])).status_code,
            403,
        )
        self.client.force_login(self.cliente)
        from usuarios.models import Usuario

        otro = Usuario.objects.create_user("otro-cliente", rol="CLIENTE")
        self.client.force_login(otro)
        self.assertEqual(
            self.client.post(reverse("reservas:verificar", args=[cita.pk])).status_code,
            404,
        )

    def test_acciones_de_cancelar_aparecen_en_panel_historial_y_detalle(self):
        from django.urls import reverse

        cita = self.confirmada()
        self.client.force_login(self.cliente)
        url = reverse("reservas:cancelar_pago", args=[cita.pk])
        for pagina in (
            reverse("usuarios:panel_cliente"),
            reverse("reservas:lista"),
            reverse("reservas:detalle", args=[cita.pk]),
        ):
            self.assertContains(self.client.get(pagina), url)

    def test_verificacion_automatica_exige_csrf(self):
        from django.test import Client
        from django.urls import reverse

        cita = self.con_orden()
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.cliente)
        with patch("reservas.views.procesar_pago") as pago:
            r = cliente.post(
                reverse("reservas:verificar", args=[cita.pk]),
                HTTP_ACCEPT="application/json",
            )
            self.assertEqual(r.status_code, 403)
            pago.assert_not_called()
