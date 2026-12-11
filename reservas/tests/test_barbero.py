from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlencode, parse_qs, urlsplit
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone
from barberos.tests.base import momento
from reservas.tests.base import ReservaTestCase
from reservas.models import Cita, Pago
from reservas.servicios import procesar_pago, cambiar_estado_operativo
from operaciones.models import Comision, ConfiguracionComision, Resena
from operaciones.servicios import (
    validar_llegada,
    liquidar_comision,
    puede_registrar_llegada,
)
from servicios.models import Servicio
from usuarios.models import Usuario
from reservas.consultas import regreso_agenda


@contextmanager
def reloj(fecha):
    with patch("reservas.servicios.timezone", wraps=timezone) as reservas, patch(
        "operaciones.servicios.timezone", wraps=timezone
    ) as operaciones:
        reservas.now.return_value = fecha
        operaciones.now.return_value = fecha
        operaciones.localdate.side_effect = lambda valor=None: timezone.localdate(
            valor or fecha
        )
        yield


class HerramientasBarberoTests(ReservaTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.client.force_login(self.usuario)

    def panel(self, **datos):
        return self.client.get(reverse("usuarios:panel_barbero"), datos)

    def confirmar(self, cita):
        pago = cita.pago
        pago.orden_id = "O" + cita.pk.hex
        pago.receptor_id = "RECEPTOR-TEST"
        pago.save()
        captura = self.captura()
        captura["id"] = "C" + cita.pk.hex
        orden = self.orden(cita, "COMPLETED", captura)
        orden["id"] = pago.orden_id
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda x: x
            api.return_value.consultar.return_value = orden
            procesar_pago(cita.pk)
        return Cita.objects.select_related("pago", "ocupacion", "barbero").get(
            pk=cita.pk
        )

    def completada(self, actor=None, **kwargs):
        cita = self.confirmar(self.reservar(**kwargs))
        with patch("django.utils.timezone.now", return_value=cita.fin):
            cambiar_estado_operativo(cita.pk, "EN_ATENCION", actor or self.usuario)
            cambiar_estado_operativo(cita.pk, "COMPLETADA", actor or self.usuario)
        return Cita.objects.get(pk=cita.pk)

    def test_menu_del_empleado_no_muestra_asistente_ni_catalogos(self):
        html = (
            self.panel()
            .content.decode()
            .split("<header", 1)[1]
            .split("</header>", 1)[0]
        )
        for nombre in (
            "Mi agenda",
            "Mis comisiones",
            "Mis reseñas",
            "Mi perfil y horario",
        ):
            self.assertIn(nombre, html)
        for ruta in (
            "barberos:disponibilidad",
            "servicios:lista",
            "operaciones:estilos",
            "operaciones:barberos",
        ):
            self.assertNotIn('href="' + reverse(ruta) + '"', html)
        self.assertNotIn("Mi panel</a>", html)

    def test_disponibilidad_redirige_al_barbero_sin_dar_permiso_para_reservar(self):
        self.assertRedirects(
            self.client.get(reverse("barberos:disponibilidad")),
            reverse("usuarios:panel_barbero"),
            fetch_redirect_response=False,
        )
        self.assertEqual(
            self.client.post(reverse("reservas:confirmar"), {}).status_code, 403
        )
        self.assertEqual(self.client.get(reverse("servicios:lista")).status_code, 200)

    def test_servicios_propios_e_historicos_inactivos_se_conservan(self):
        cita = self.reservar()
        self.barbero.servicios.remove(self.servicio)
        self.servicio.activo = False
        self.servicio.save()
        ajeno = Servicio.objects.create(
            nombre="Solo otro barbero", precio=5, duracion_minutos=20
        )
        self.otro.servicios.add(ajeno)
        r = self.panel(periodo="todas")
        opciones = r.context["filtros"].fields["servicio"].queryset
        self.assertIn(self.servicio, opciones)
        self.assertNotIn(ajeno, opciones)
        self.assertIn(
            cita,
            list(
                self.panel(periodo="todas", servicio=self.servicio.pk).context["citas"]
            ),
        )
        r = self.panel(periodo="todas", servicio=ajeno.pk)
        self.assertTrue(r.context["filtros"].errors)
        self.assertEqual(r.context["citas"].paginator.count, 0)

    def test_busqueda_solo_de_clientes_y_sugerencias_relacionadas(self):
        self.cliente.first_name = "Ana"
        self.cliente.last_name = "Ríos"
        self.cliente.save()
        propia = self.reservar()
        otro = Usuario.objects.create_user(
            "privado-otro", first_name="Cliente Ajeno", rol="CLIENTE"
        )
        self.turno(barbero=self.otro)
        self.reservar(cliente=otro, barbero_id=self.otro.pk)
        r = self.panel(periodo="todas")
        self.assertIn("Ana Ríos", r.context["clientes_sugeridos"])
        self.assertNotIn("Cliente Ajeno", r.context["clientes_sugeridos"])
        self.assertIn(
            propia, list(self.panel(periodo="todas", q="Ana").context["citas"])
        )
        self.assertEqual(
            self.panel(periodo="todas", q=self.servicio.nombre)
            .context["citas"]
            .paginator.count,
            0,
        )
        self.assertEqual(
            self.panel(periodo="todas", q="privado-otro")
            .context["citas"]
            .paginator.count,
            0,
        )

    def test_busqueda_conserva_nombres_historicos_y_actuales(self):
        self.cliente.first_name = "Nombre anterior"
        self.cliente.save()
        cita = self.reservar()
        self.cliente.first_name = "Nombre"
        self.cliente.last_name = "Nuevo"
        self.cliente.save()
        for q in ("Nombre anterior", "Nombre Nuevo"):
            self.assertIn(cita, list(self.panel(periodo="todas", q=q).context["citas"]))

    def test_periodos_no_mezclan_fechas_incompatibles(self):
        cita = self.reservar()
        self.turno(dia=1)
        otra = self.reservar(inicio=momento(9, dia=8))
        with patch(
            "reservas.consultas.timezone.localdate", return_value=momento(9).date()
        ):
            r = self.panel(periodo="hoy", desde="2020-01-01", hasta="2020-01-02")
            self.assertEqual(list(r.context["citas"]), [cita])
            self.assertEqual(
                self.panel(periodo="semana").context["citas"].paginator.count, 2
            )
            self.assertEqual(
                self.panel(periodo="todas", desde="no-fecha")
                .context["citas"]
                .paginator.count,
                2,
            )
            self.assertEqual(
                list(
                    self.panel(
                        periodo="personalizado", desde="2030-01-08", hasta="2030-01-08"
                    ).context["citas"]
                ),
                [otra],
            )

    def test_rangos_invertidos_y_periodos_invalidos_no_producen_errores_500(self):
        for datos in (
            {"periodo": "personalizado"},
            {"periodo": "personalizado", "desde": "2030-02-01", "hasta": "2030-01-01"},
            {"periodo": "desconocido"},
        ):
            r = self.panel(**datos)
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.context["filtros"].errors)
            self.assertEqual(r.context["citas"].paginator.count, 0)

    def test_cliente_y_barbero_no_pueden_ver_paneles_ajenos(self):
        self.client.force_login(self.cliente)
        self.assertEqual(self.panel().status_code, 403)
        self.client.force_login(self.otro_usuario)
        self.assertEqual(
            self.panel(seccion="comisiones", barbero=self.barbero.pk)
            .context["mis_comisiones"]
            .paginator.count,
            0,
        )

    def test_detalle_y_formulario_de_llegada_conservan_regreso(self):
        cita = self.confirmar(self.reservar())
        regreso = (
            reverse("usuarios:panel_barbero")
            + "?"
            + urlencode({"periodo": "todas", "q": self.cliente.username, "pagina": 2})
        )
        r = self.client.get(
            reverse("reservas:gestion_detalle", args=[cita.pk]), {"volver": regreso}
        )
        self.assertEqual(r.context["volver_url"], regreso)
        r = self.client.get(
            reverse("operaciones:llegada", args=[cita.pk]), {"volver": regreso}
        )
        self.assertEqual(
            parse_qs(urlsplit(r.context["volver_url"]).query)["volver"], [regreso]
        )

    def test_regreso_rechaza_dominios_y_rutas_ajenas(self):
        base = reverse("usuarios:panel_barbero")
        for valor in (
            "https://ajeno.test/",
            "//ajeno.test/",
            reverse("usuarios:panel_admin"),
            base + "#otro",
        ):
            self.assertEqual(regreso_agenda(self.usuario, {"volver": valor}), base)
        self.assertEqual(
            regreso_agenda(self.usuario, {"volver": base + "?periodo=todas&intruso=1"}),
            base + "?periodo=todas",
        )

    def test_llegada_aparece_solo_cuando_corresponde_y_no_se_reutiliza(self):
        cita = self.confirmar(self.reservar())
        url = reverse("reservas:gestion_detalle", args=[cita.pk])
        llegada_url = reverse("operaciones:llegada", args=[cita.pk])
        self.assertNotContains(self.client.get(url), 'href="' + llegada_url + '"')
        with reloj(cita.inicio):
            self.assertTrue(puede_registrar_llegada(cita, self.usuario))
            self.assertContains(self.client.get(url), 'href="' + llegada_url + '"')
            validar_llegada(self.usuario, cita.pk, cita.llegada.codigo)
            r = self.client.get(url)
            self.assertContains(r, "Llegada registrada")
            self.assertNotContains(r, 'href="' + llegada_url + '"')
            self.assertNotContains(
                self.client.get(llegada_url),
                '<button class="primary-action">Registrar llegada</button>',
            )

    def test_acciones_de_atencion_y_regreso_se_conservan_al_actualizar(self):
        cita = self.confirmar(self.reservar())
        regreso = (
            reverse("usuarios:panel_barbero")
            + "?periodo=todas&servicio="
            + str(self.servicio.pk)
        )
        with reloj(cita.inicio):
            r = self.client.post(
                reverse("reservas:estado", args=[cita.pk]),
                {"estado": "EN_ATENCION", "confirmar": "on", "volver": regreso},
            )
            self.assertEqual(parse_qs(urlsplit(r.url).query)["volver"], [regreso])
            r = self.client.get(r.url)
            self.assertEqual(r.context["volver_url"], regreso)
            self.assertEqual(
                list(r.context["form"].fields["estado"].choices),
                [("COMPLETADA", "Completada")],
            )

    def test_cancelacion_financiera_pendiente_no_muestra_acciones(self):
        from reservas.models import SolicitudCancelacion

        cita = self.confirmar(self.reservar())
        SolicitudCancelacion.objects.create(
            cita=cita, solicitante=self.cliente, motivo="Cambio"
        )
        Pago.objects.filter(cita=cita).update(estado="REEMBOLSO_PENDIENTE")
        with reloj(cita.inicio):
            r = self.client.get(reverse("reservas:gestion_detalle", args=[cita.pk]))
            self.assertFalse(r.context["opciones"])
            self.assertFalse(r.context["puede_llegada"])

    def test_comisiones_con_totales_liquidacion_y_enlace_a_cita(self):
        ConfiguracionComision.objects.create(barbero=self.barbero, porcentaje=25)
        a = self.completada()
        b = self.completada(inicio=momento(10))
        comision = Comision.objects.get(cita=a)
        with patch(
            "django.utils.timezone.now", return_value=a.fin + timedelta(hours=1)
        ):
            liquidar_comision(self.admin, comision.pk)
        r = self.panel(seccion="comisiones")
        self.assertEqual(
            r.context["totales_comision"],
            {
                "pendiente": Decimal("2"),
                "liquidada": Decimal("2"),
                "total": Decimal("4"),
            },
        )
        self.assertEqual(
            self.panel(seccion="comisiones", liquidacion="pendiente")
            .context["mis_comisiones"]
            .paginator.count,
            1,
        )
        self.assertContains(r, reverse("reservas:gestion_detalle", args=[b.pk]))
        self.assertNotContains(r, "Liquidar comisión")

    def test_comisiones_antiguas_tienen_paginacion_sin_limite_de_20(self):
        self.servicio.duracion_minutos = 10
        self.servicio.save()
        for i in range(21):
            minutos = i * 10 + (60 if i >= 18 else 0)
            self.completada(inicio=momento(9) + timedelta(minutes=minutos))
        r = self.panel(seccion="comisiones", pagina=2)
        self.assertEqual(r.context["mis_comisiones"].paginator.count, 21)
        self.assertEqual(len(r.context["mis_comisiones"]), 1)

    def test_resenas_propias_y_filtro_por_cita(self):
        from operaciones.servicios import guardar_resena

        cita = self.completada()
        with patch(
            "django.utils.timezone.now", return_value=cita.fin + timedelta(hours=1)
        ):
            guardar_resena(self.cliente, cita.pk, 5, "Buen corte")
        r = self.panel(seccion="resenas")
        self.assertEqual(r.context["resumen_resenas"]["total"], 1)
        self.assertContains(r, "Buen corte")
        self.client.force_login(self.otro_usuario)
        self.assertEqual(
            self.panel(seccion="resenas").context["mis_resenas"].paginator.count, 0
        )

    def test_perfil_propio_es_consulta_y_no_otorga_edicion(self):
        url = reverse("barberos:detalle", args=[self.barbero.pk])
        r = self.client.get(url)
        self.assertContains(r, "Mi perfil y horario")
        self.assertNotContains(r, "Mi perfil, Consulta")
        self.assertNotContains(r, "Hora de Panamá")
        self.assertNotContains(r, reverse("barberos:editar", args=[self.barbero.pk]))
        self.assertEqual(
            self.client.post(
                reverse("barberos:editar", args=[self.barbero.pk]), {}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("barberos:detalle", args=[self.otro.pk])
            ).status_code,
            403,
        )

    def test_sin_perfil_o_citas_no_da_errores(self):
        otro = Usuario.objects.create_user("barbero-sin-perfil", rol="BARBERO")
        self.client.force_login(otro)
        for datos in ({}, {"seccion": "comisiones"}, {"seccion": "resenas"}):
            self.assertEqual(self.panel(**datos).status_code, 200)
        self.assertContains(
            self.client.get(reverse("barberos:mi_perfil")),
            "Tu perfil todavía no está configurado",
        )

    def test_comisiones_de_otro_barbero_no_se_incluyen_ni_manipulando_la_url(self):
        ConfiguracionComision.objects.create(barbero=self.barbero, porcentaje=25)
        ConfiguracionComision.objects.create(barbero=self.otro, porcentaje=50)
        propia = self.completada()
        self.turno(barbero=self.otro)
        ajena = self.completada(actor=self.otro_usuario, barbero_id=self.otro.pk)
        r = self.panel(seccion="comisiones", barbero=self.otro.pk)
        self.assertEqual(r.context["mis_comisiones"].paginator.count, 1)
        self.assertEqual(r.context["totales_comision"]["total"], Decimal("2"))
        self.assertNotContains(r, reverse("reservas:gestion_detalle", args=[ajena.pk]))
        self.assertEqual(
            self.client.post(
                reverse(
                    "operaciones:liquidar", args=[Comision.objects.get(cita=propia).pk]
                )
            ).status_code,
            403,
        )
