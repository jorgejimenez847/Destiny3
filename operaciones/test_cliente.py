from datetime import time, timedelta
from unittest.mock import patch
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TransactionTestCase
from django.db import close_old_connections, connections
from django.urls import reverse
from django.utils import timezone
from barberos.tests.base import momento
from barberos.models import Ocupacion, Bloqueo, PerfilBarbero
from reservas.tests.base import ReservaTestCase
from reservas.models import Cita, Pago
from reservas.servicios import procesar_pago
from servicios.models import Servicio
from usuarios.models import Usuario
from operaciones.models import Espera, Estilo, Correo, Preferencia
from operaciones.forms import EsperaForm, PreferenciaForm
from operaciones.espera import (
    registrar_espera,
    actualizar_oportunidades,
    retirar_espera,
    gestionar_espera,
)


class ExperienciaClienteTests(ReservaTestCase):
    def datos(self, **kwargs):
        datos = {
            "servicio": self.servicio,
            "barbero": self.barbero,
            "fecha": momento(9).date(),
            "estilo": None,
            "desde_hora": None,
            "hasta_hora": None,
        }
        datos.update(kwargs)
        return datos

    def interes(self, **kwargs):
        return registrar_espera(self.cliente, self.datos(**kwargs))

    def test_oportunidad_real_no_crea_reserva_ni_ocupacion(self):
        e = self.interes()
        actualizar_oportunidades(self.cliente.pk)
        e.refresh_from_db()
        self.assertEqual(e.oportunidad_inicio, momento(9))
        self.assertEqual(e.oportunidad_barbero_id, self.barbero.pk)
        self.assertFalse(Cita.objects.exists())
        self.assertFalse(Ocupacion.objects.exists())

    def test_sin_disponibilidad_no_inventa_horario(self):
        Bloqueo.objects.create(
            barbero=self.barbero,
            inicio=momento(0),
            fin=momento(0, dia=8),
            motivo="AUSENCIA",
        )
        e = self.interes()
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertIsNone(e.oportunidad_inicio)

    def test_rango_respeta_duracion_real_y_no_solo_inicio(self):
        e = self.interes(desde_hora=time(9), hasta_hora=time(9, 20))
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertIsNone(e.oportunidad_inicio)
        e.hasta_hora = time(9, 30)
        e.save()
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertEqual(e.oportunidad_inicio, momento(9))

    def test_espera_detecta_horario_liberado_y_retirado_de_nuevo(self):
        e = self.interes(desde_hora=time(9), hasta_hora=time(9, 30))
        ocupacion = Ocupacion.objects.create(
            barbero=self.barbero,
            servicio=self.servicio,
            inicio=momento(9),
            fin=momento(9, 30),
        )
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertIsNone(e.oportunidad_inicio)
        ocupacion.activa = False
        ocupacion.save()
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertEqual(e.oportunidad_inicio, momento(9))
        Ocupacion.objects.create(
            barbero=self.barbero,
            servicio=self.servicio,
            inicio=momento(9),
            fin=momento(9, 30),
        )
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertIsNone(e.oportunidad_inicio)

    def test_cualquier_barbero_solo_ofrece_compatibles(self):
        self.barbero.servicios.clear()
        self.turno(barbero=self.otro)
        e = self.interes(barbero=None)
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertEqual(e.oportunidad_barbero_id, self.otro.pk)

    def test_estilo_y_barbero_incompatibles_son_rechazados(self):
        cejas = Servicio.objects.create(
            nombre="Cejas", precio=3, duracion_minutos=10, admite_estilo=False
        )
        estilo = Estilo.objects.create(
            nombre="Fade",
            descripcion="Referencia",
            foto="estilos/foto.jpg",
            procedencia="Autor",
            licencia="CC0",
        )
        form = EsperaForm(
            {
                "servicio": cejas.pk,
                "barbero": self.barbero.pk,
                "fecha": "2030-01-07",
                "estilo": estilo.pk,
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("barbero", form.errors)
        self.assertIn("estilo", form.errors)
        with self.assertRaises(ValidationError):
            registrar_espera(self.cliente, self.datos(servicio=cejas, estilo=estilo))

    def test_fecha_y_rango_invalidos_se_rechazan(self):
        for cambio in (
            {"desde_hora": "14:00", "hasta_hora": "13:00"},
            {"desde_hora": "09:00"},
            {"fecha": "2000-01-01"},
        ):
            form = EsperaForm(
                {
                    "servicio": self.servicio.pk,
                    "barbero": self.barbero.pk,
                    "fecha": "2030-01-07",
                    **cambio,
                }
            )
            self.assertFalse(form.is_valid())

    def test_solicitud_duplicada_y_contactada_no_admite_otra_activa(self):
        e = self.interes()
        for estado in ("PENDIENTE", "CONTACTADO"):
            Espera.objects.filter(pk=e.pk).update(estado=estado)
            with self.assertRaises(ValidationError):
                self.interes()
        self.assertEqual(Espera.objects.count(), 1)

    def test_cliente_retira_solicitud_y_conserva_historial(self):
        e = self.interes()
        retirar_espera(self.cliente, e.pk)
        retirar_espera(self.cliente, e.pk)
        e.refresh_from_db()
        self.assertEqual(e.estado, "CANCELADA")
        self.assertEqual(e.finalizada_por, self.cliente)
        self.assertIsNotNone(e.finalizada_en)
        self.assertEqual(Espera.objects.count(), 1)
        self.interes()
        self.assertEqual(Espera.objects.count(), 2)

    def test_cliente_no_retira_ni_ve_solicitudes_ajenas(self):
        e = self.interes()
        otro = Usuario.objects.create_user("ajeno-espera", rol="CLIENTE")
        with self.assertRaises(PermissionDenied):
            retirar_espera(otro, e.pk)
        self.client.force_login(otro)
        self.assertEqual(
            self.client.post(
                reverse("operaciones:cancelar_espera", args=[e.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("operaciones:espera"))
            .context["solicitudes"]
            .paginator.count,
            0,
        )

    def test_vencimiento_conserva_datos_y_fecha_de_finalizacion(self):
        e = Espera.objects.create(
            cliente=self.cliente,
            servicio=self.servicio,
            fecha=timezone.localdate() - timedelta(days=1),
        )
        actualizar_oportunidades()
        e.refresh_from_db()
        self.assertEqual(e.estado, "EXPIRADA")
        self.assertIsNotNone(e.finalizada_en)
        self.assertEqual(e.servicio, self.servicio)

    def test_notificacion_de_oportunidad_no_se_duplica(self):
        self.cliente.email = "cliente@example.test"
        self.cliente.save()
        e = self.interes()
        for _ in range(3):
            actualizar_oportunidades()
        self.assertEqual(Correo.objects.filter(espera=e).count(), 1)
        from operaciones.servicios import procesar_correos

        with patch("django.core.mail.EmailMessage.send", return_value=1) as enviar:
            procesar_correos()
            procesar_correos()
            self.assertEqual(enviar.call_count, 1)
        self.assertFalse(Cita.objects.exists())

    def test_correo_de_solicitud_retirada_no_se_envia(self):
        self.cliente.email = "cliente@example.test"
        self.cliente.save()
        e = self.interes()
        actualizar_oportunidades()
        retirar_espera(self.cliente, e.pk)
        from operaciones.servicios import procesar_correos

        with patch("django.core.mail.EmailMessage.send", return_value=1) as enviar:
            procesar_correos()
            enviar.assert_not_called()

    def test_confirmar_reserva_compatible_cierra_espera_sin_borrar(self):
        e = self.interes()
        cita = self.con_orden()
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar.return_value = self.orden(
                cita, "COMPLETED", self.captura()
            )
            procesar_pago(cita.pk)
        e.refresh_from_db()
        self.assertEqual(e.estado, "CERRADO")
        self.assertEqual(e.finalizada_por, self.cliente)
        self.assertEqual(Espera.objects.count(), 1)

    def test_oportunidad_aparece_en_panel_sin_smtp(self):
        self.interes()
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("usuarios:panel_cliente"))
        self.assertContains(r, "Hay horarios para tus solicitudes")
        self.assertFalse(Cita.objects.exists())

    def test_administrador_no_reabre_solicitud_finalizada(self):
        e = self.interes()
        gestionar_espera(self.admin, e.pk, "CONTACTADO")
        e.refresh_from_db()
        self.assertIsNotNone(e.contactada_en)
        gestionar_espera(self.admin, e.pk, "CERRADO")
        with self.assertRaises(ValidationError):
            gestionar_espera(self.admin, e.pk, "CONTACTADO")

    def test_favoritos_compatibles_aparecen_primero_y_no_imponen_seleccion(self):
        otro = Servicio.objects.create(
            nombre="A servicio", precio=9, duracion_minutos=30
        )
        preferencia = Preferencia.objects.create(cliente=self.cliente)
        preferencia.servicios.add(self.servicio)
        preferencia.barberos.add(self.otro)
        from barberos.forms import DisponibilidadForm

        form = DisponibilidadForm(cliente=self.cliente)
        self.assertEqual(list(form.fields["servicio"].queryset)[0], self.servicio)
        self.assertEqual(list(form.fields["barbero"].queryset)[0], self.otro)
        self.assertIn(otro, form.fields["servicio"].queryset)
        self.otro.servicios.remove(self.servicio)
        form = DisponibilidadForm({"servicio": self.servicio.pk}, cliente=self.cliente)
        self.assertNotIn(self.otro, form.fields["barbero"].queryset)

    def test_limpiar_preferencias_solo_afecta_al_cliente(self):
        p = Preferencia.objects.create(cliente=self.cliente)
        p.servicios.add(self.servicio)
        p.barberos.add(self.barbero)
        self.client.force_login(self.cliente)
        self.client.post(reverse("operaciones:preferencias"), {"accion": "limpiar"})
        self.assertFalse(p.servicios.exists())
        self.assertFalse(p.barberos.exists())
        self.assertFalse(Cita.objects.exists())

    def test_preferencias_excluyen_perfiles_y_servicios_inactivos(self):
        self.servicio.activo = False
        self.servicio.save()
        self.barbero.activo = False
        self.barbero.save()
        form = PreferenciaForm()
        self.assertNotIn(self.servicio, form.fields["servicios"].queryset)
        self.assertNotIn(self.barbero, form.fields["barberos"].queryset)

    def test_historial_y_proximas_respetan_propietario(self):
        cita = self.reservar()
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("reservas:lista"), {"vista": "proximas"})
        self.assertIn(cita, list(r.context["citas"]))
        self.assertNotIn(
            cita,
            list(
                self.client.get(
                    reverse("reservas:lista"), {"vista": "historial"}
                ).context["citas"]
            ),
        )
        Cita.objects.filter(pk=cita.pk).update(estado="CANCELADA")
        self.assertIn(
            cita,
            list(
                self.client.get(
                    reverse("reservas:lista"), {"vista": "historial"}
                ).context["citas"]
            ),
        )

    def test_rango_de_hoy_ya_transcurrido_no_se_registra(self):
        with patch("django.utils.timezone.now", return_value=momento(14)):
            form = EsperaForm(
                {
                    "servicio": self.servicio.pk,
                    "barbero": self.barbero.pk,
                    "fecha": "2030-01-07",
                    "desde_hora": "09:00",
                    "hasta_hora": "10:00",
                }
            )
            self.assertFalse(form.is_valid())
            with self.assertRaises(ValidationError):
                self.interes(desde_hora=time(9), hasta_hora=time(10))


class EsperaConcurrenteTests(TransactionTestCase):
    def test_dos_solicitudes_simultaneas_solo_registran_una(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        cliente = Usuario.objects.create_user("cliente-concurrente", rol="CLIENTE")
        servicio = Servicio.objects.create(
            nombre="Corte", precio=8, duracion_minutos=30
        )
        barrera = Barrier(2)

        def intentar(_):
            close_old_connections()
            try:
                barrera.wait(timeout=10)
                try:
                    registrar_espera(
                        cliente,
                        {
                            "servicio": servicio,
                            "barbero": None,
                            "fecha": momento(9).date(),
                        },
                    )
                    return "creada"
                except ValidationError:
                    return "rechazada"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(
                list(pool.map(intentar, range(2))), ["creada", "rechazada"]
            )
        self.assertEqual(Espera.objects.count(), 1)
