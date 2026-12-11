from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from urllib.parse import urlencode
from unittest.mock import patch
import uuid

from django.contrib import admin
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader
from reservas.tests.base import ReservaTestCase, momento
from reservas.tests import test_gestion
from reservas.tests.test_gestion import hora_operativa
from reservas.models import Cita, Pago
from reservas.servicios import cambiar_estado_operativo
from reservas.consultas import atencion_dashboard
from usuarios.models import Usuario
from barberos.models import PerfilBarbero
from .models import Insumo, Movimiento, Comision, ConfiguracionComision, Espera, Cupon
from .servicios import registrar_movimiento, liquidar_comision
from .forms import InsumoForm


class AdministradorTests(ReservaTestCase):
    confirmar_pago = test_gestion.GestionReservaTests.confirmar_pago

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def panel(self, **datos):
        return self.client.get(reverse("operaciones:panel"), datos)

    def completada(self):
        cita = self.confirmar_pago(self.reservar())
        ConfiguracionComision.objects.create(barbero=self.barbero, porcentaje=25)
        with hora_operativa(cita.fin):
            cambiar_estado_operativo(cita.pk, "EN_ATENCION", self.admin)
            cambiar_estado_operativo(cita.pk, "COMPLETADA", self.admin)
        cita.refresh_from_db()
        return cita

    def test_menu_administrativo_sin_asistente_publico(self):
        r = self.client.get(reverse("usuarios:panel_admin"))
        for texto in (
            "Clientes y usuarios",
            "Gestión",
            "Inventario",
            "Comisiones y liquidaciones",
            "Reportes",
        ):
            self.assertContains(r, texto)
        self.assertNotContains(r, ">Gestionar barberos<")
        self.assertNotContains(r, ">Mi panel<")
        self.assertNotContains(r, ">Disponibilidad<")

    def test_secciones_gestion_y_filtros_sin_errores(self):
        for seccion in (
            "inventario",
            "movimientos",
            "comisiones",
            "porcentajes",
            "estilos",
            "cupones",
        ):
            with self.subTest(seccion=seccion):
                r = self.panel(seccion=seccion)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.context["seccion"], seccion)
                self.assertEqual(r.context["pagina"].paginator.count, 0)

    def test_personas_enlazan_citas_con_identificadores_exactos(self):
        self.reservar()
        r = self.client.get(reverse("usuarios:gestion"))
        self.assertContains(r, f"?cliente={self.cliente.pk}")
        self.assertContains(r, f"?barbero={self.barbero.pk}")
        self.assertNotContains(r, "?q=" + self.cliente.username)

    def test_cliente_exacto_no_mezcla_nombres_parecidos(self):
        primera = self.reservar()
        otro = Usuario.objects.create_user(
            self.cliente.username + "-otro", rol="CLIENTE"
        )
        self.reservar(cliente=otro, inicio=momento(10))
        r = self.client.get(reverse("reservas:gestion"), {"cliente": self.cliente.pk})
        self.assertEqual(list(r.context["citas"]), [primera])

    def test_busqueda_cliente_no_duplica_filtros_de_servicio(self):
        cita = self.reservar()
        r = self.client.get(reverse("reservas:gestion"), {"q": cita.servicio_nombre})
        self.assertEqual(r.context["pagina"].paginator.count, 0)
        r = self.client.get(reverse("reservas:gestion"), {"servicio": self.servicio.pk})
        self.assertEqual(r.context["pagina"].paginator.count, 1)

    def test_finanzas_filtra_revision_y_local_sin_falsos_verificados(self):
        cita = self.confirmar_pago(self.reservar())
        Pago.objects.filter(cita=cita).update(
            estado="REEMBOLSO_REVISION", reembolso_id="DEV-PRUEBA"
        )
        local = self.confirmar_pago(self.reservar(inicio=momento(10)))
        Cita.objects.filter(pk=local.pk).update(es_local=True)
        for filtro, esperadas in [
            ("revision", [cita]),
            ("local", [local]),
            ("verificado", []),
        ]:
            r = self.client.get(reverse("reservas:gestion"), {"finanzas": filtro})
            self.assertEqual(list(r.context["citas"]), esperadas)

    def test_reporte_pdf_respeta_cliente_y_pago_aplicados(self):
        cita = self.confirmar_pago(self.reservar())
        otro = Usuario.objects.create_user(
            "otroreporte", rol="CLIENTE", first_name="Persona ajena"
        )
        self.reservar(cliente=otro, inicio=momento(10))
        r = self.client.get(
            reverse("operaciones:reporte"),
            {"cliente": self.cliente.pk, "finanzas": "verificado"},
        )
        self.assertEqual(r.status_code, 200)
        texto = "".join(p.extract_text() for p in PdfReader(BytesIO(r.content)).pages)
        self.assertIn(cita.cliente_nombre, texto)
        self.assertNotIn("Persona ajena", texto)
        self.assertIn("Reservas incluidas: 1", texto)

    def test_exportacion_esta_junto_a_resultados_no_encima_del_regreso(self):
        r = self.client.get(reverse("reservas:gestion"))
        s = r.content.decode()
        self.assertEqual(s.count(">Descargar reporte PDF<"), 1)
        self.assertLess(s.index("Volver al panel"), s.index("Descargar reporte PDF"))
        self.assertLess(s.index("</table>"), s.index("Descargar reporte PDF"))

    def test_detalle_y_estado_conservan_filtros_del_admin(self):
        c = self.confirmar_pago(self.reservar())
        volver = (
            reverse("reservas:gestion")
            + "?cliente="
            + str(self.cliente.pk)
            + "&pagina=2&finanzas=verificado"
        )
        r = self.client.get(
            reverse("reservas:gestion_detalle", args=[c.pk]), {"volver": volver}
        )
        self.assertURLEqual(r.context["volver_url"], volver)
        with hora_operativa(c.inicio):
            r = self.client.post(
                reverse("reservas:estado", args=[c.pk]),
                {"estado": "EN_ATENCION", "confirmar": "on", "volver": volver},
            )
        self.assertEqual(r.status_code, 302)
        self.assertIn("volver=", r["Location"])

    def test_consulta_disponibilidad_administrativa_no_crea_retenciones(self):
        n = Cita.objects.count()
        r = self.client.get(
            reverse("barberos:disponibilidad"),
            {
                "servicio": self.servicio.pk,
                "barbero": self.barbero.pk,
                "fecha": "2030-01-07",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context["franjas"])
        self.assertNotContains(r, "data-booking-wizard")
        self.assertNotContains(r, 'name="cupon"')
        self.assertNotContains(r, 'name="estilo"')
        self.assertEqual(Cita.objects.count(), n)

    def test_disponibilidad_rechaza_barbero_incompatible(self):
        self.otro.servicios.clear()
        r = self.client.get(
            reverse("barberos:disponibilidad"),
            {
                "servicio": self.servicio.pk,
                "barbero": self.otro.pk,
                "fecha": "2030-01-07",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context["form"].errors)

    def test_alertas_dashboard_coinciden_y_separan_registros_locales(self):
        verificada = self.confirmar_pago(self.reservar())
        local = self.confirmar_pago(self.reservar(inicio=momento(10)))
        Cita.objects.filter(pk=local.pk).update(es_local=True)
        Insumo.objects.create(nombre="Poco", unidad="ml", minimo=2)
        Espera.objects.create(
            cliente=self.cliente,
            servicio=self.servicio,
            fecha=timezone.localdate() + timedelta(days=2),
        )
        r = self.client.get(reverse("usuarios:panel_admin"))
        self.assertEqual(r.context["importe_confirmado"], Decimal("8"))
        self.assertEqual(r.context["importe_local"], Decimal("8"))
        self.assertEqual(r.context["reposiciones"], 1)
        self.assertEqual(r.context["esperas_activas"], 1)
        self.assertEqual(list(r.context["proximas_citas"]), [verificada, local])
        self.assertContains(r, "reposicion=si")

    def test_inventario_filtra_reposicion_y_conserva_unidad(self):
        i = Insumo.objects.create(nombre="Gel", unidad="ml", minimo=2)
        registrar_movimiento(self.admin, i.pk, "ENTRADA", 3, uuid.uuid4())
        self.assertEqual(
            self.panel(reposicion="si").context["pagina"].paginator.count, 0
        )
        registrar_movimiento(self.admin, i.pk, "CONSUMO", 2, uuid.uuid4())
        r = self.panel(reposicion="si")
        self.assertEqual(list(r.context["insumos"]), [i])
        form = InsumoForm(
            {
                "nombre": "Gel",
                "unidad": "litros",
                "minimo": 2,
                "activo": "on",
                "cantidad": 100,
            },
            instance=Insumo.objects.get(pk=i.pk),
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        i.refresh_from_db()
        self.assertEqual(i.unidad, "ml")
        self.assertEqual(i.cantidad, 1)

    def test_movimiento_formulario_preselecciona_y_retorna_al_inventario_filtrado(self):
        i = Insumo.objects.create(nombre="Cuchillas", unidad="unidades")
        volver = reverse("operaciones:panel") + "?seccion=inventario&reposicion=si"
        url = reverse("operaciones:movimiento")
        r = self.client.get(url, {"insumo": i.pk, "tipo": "ENTRADA", "volver": volver})
        self.assertEqual(str(r.context["form"]["insumo"].value()), str(i.pk))
        r = self.client.post(
            url,
            {
                "insumo": i.pk,
                "tipo": "ENTRADA",
                "cantidad": 5,
                "solicitud": uuid.uuid4(),
                "volver": volver,
            },
        )
        self.assertRedirects(r, volver)
        self.assertEqual(Movimiento.objects.count(), 1)

    def test_movimientos_filtran_y_consumo_enlaza_cita_completada(self):
        c = self.completada()
        i = Insumo.objects.create(nombre="Loción", unidad="ml")
        registrar_movimiento(self.admin, i.pk, "ENTRADA", 5, uuid.uuid4())
        registrar_movimiento(self.admin, i.pk, "CONSUMO", 1, uuid.uuid4(), c.pk)
        r = self.panel(seccion="movimientos", insumo=i.pk, tipo="CONSUMO")
        self.assertEqual(r.context["pagina"].paginator.count, 1)
        self.assertContains(r, reverse("reservas:gestion_detalle", args=[c.pk]))

    def test_comisiones_totales_filtro_liquidacion_y_reflejo_barbero(self):
        c = self.completada()
        comision = Comision.objects.get(cita=c)
        volver = (
            reverse("operaciones:panel") + "?seccion=comisiones&liquidacion=pendiente"
        )
        r = self.panel(
            seccion="comisiones", barbero=self.barbero.pk, liquidacion="pendiente"
        )
        self.assertEqual(r.context["totales"]["pendiente"], 2)
        self.assertEqual(len(r.context["por_barbero"]), 1)
        for _ in range(2):
            r = self.client.post(
                reverse("operaciones:liquidar", args=[comision.pk]),
                {"volver": volver, "confirmar": "on"},
            )
            self.assertRedirects(r, volver)
        comision.refresh_from_db()
        self.assertEqual(comision.liquidada_por, self.admin)
        self.assertEqual(Comision.objects.count(), 1)
        self.client.force_login(self.usuario)
        r = self.client.get(
            reverse("usuarios:panel_barbero"),
            {"seccion": "comisiones", "periodo": "todas"},
        )
        self.assertEqual(r.context["totales_comision"]["liquidada"], 2)

    def test_porcentajes_cambian_solo_nuevas_comisiones(self):
        c = self.completada()
        comision = Comision.objects.get(cita=c)
        config = ConfiguracionComision.objects.get(barbero=self.barbero)
        r = self.client.post(
            reverse("operaciones:comision_editar", args=[config.pk]),
            {"barbero": self.barbero.pk, "porcentaje": 60},
        )
        self.assertEqual(r.status_code, 302)
        comision.refresh_from_db()
        self.assertEqual(comision.porcentaje, 25)

    def test_filtros_invalidos_no_generan_500_ni_listan_datos(self):
        for seccion, datos in [
            ("movimientos", {"desde": "mala"}),
            ("comisiones", {"barbero": 99999}),
            ("inventario", {"activo": "inventado"}),
            ("movimientos", {"desde": "2030-02-01", "hasta": "2030-01-01"}),
        ]:
            r = self.panel(seccion=seccion, **datos)
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.context["filtros"].errors)
            self.assertEqual(r.context["pagina"].paginator.count, 0)

    def test_listados_y_formularios_rechazan_regresos_a_sitios_ajenos(self):
        i = Insumo.objects.create(nombre="Insumo", unidad="ml")
        r = self.client.post(
            reverse("operaciones:insumo_editar", args=[i.pk]),
            {
                "nombre": "Insumo",
                "unidad": "ml",
                "minimo": 0,
                "activo": "on",
                "volver": "https://example.test/",
            },
        )
        self.assertRedirects(r, reverse("operaciones:panel"))

    def test_usuarios_y_servicios_conservan_regreso_a_filtros(self):
        for nombre, pk, base in [
            ("usuarios:editar", self.cliente.pk, "usuarios:gestion"),
            ("servicios:editar", self.servicio.pk, "servicios:gestion"),
        ]:
            volver = reverse(base) + "?q=cliente&pagina=2"
            r = self.client.get(reverse(nombre, args=[pk]), {"volver": volver})
            self.assertURLEqual(r.context["volver_url"], volver)
            self.assertContains(r, 'name="volver"')

    def test_lista_espera_admin_actualiza_oportunidad_y_preserva_seguimiento(self):
        e = Espera.objects.create(
            cliente=self.cliente,
            servicio=self.servicio,
            barbero=self.barbero,
            fecha=momento(9).date(),
        )
        r = self.client.get(
            reverse("operaciones:espera"),
            {"estado": "PENDIENTE", "servicio": self.servicio.pk},
        )
        e.refresh_from_db()
        self.assertIsNotNone(e.oportunidad_inicio)
        self.assertEqual(r.context["pagina"].paginator.count, 1)
        self.assertContains(r, "Registrada el")
        volver = reverse("operaciones:espera") + "?estado=CONTACTADO"
        r = self.client.post(
            reverse("operaciones:actualizar_espera", args=[e.pk]),
            {"estado": "CONTACTADO", "volver": volver},
        )
        self.assertRedirects(r, volver)
        e.refresh_from_db()
        self.assertIsNotNone(e.contactada_en)
        self.client.post(
            reverse("operaciones:actualizar_espera", args=[e.pk]),
            {"estado": "CERRADO", "volver": volver},
        )
        e.refresh_from_db()
        self.assertEqual(e.finalizada_por, self.admin)
        self.assertIsNotNone(e.finalizada_en)

    def test_retirada_cliente_se_refleja_en_lista_admin(self):
        e = Espera.objects.create(
            cliente=self.cliente, servicio=self.servicio, fecha=momento(9).date()
        )
        self.client.force_login(self.cliente)
        self.client.post(reverse("operaciones:cancelar_espera", args=[e.pk]))
        self.client.force_login(self.admin)
        r = self.client.get(reverse("operaciones:espera"), {"estado": "CANCELADA"})
        self.assertContains(r, "Retirada")
        self.assertEqual(r.context["pagina"].paginator.count, 1)

    def test_clientes_y_barberos_no_gestionan_operaciones(self):
        for actor in (self.cliente, self.usuario):
            self.client.force_login(actor)
            for nombre in (
                "operaciones:panel",
                "operaciones:movimiento",
                "operaciones:insumo_crear",
                "operaciones:cupon_crear",
                "operaciones:comision_crear",
            ):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 403)

    def test_django_admin_no_permite_cambiar_pago_ni_eliminar_historial(self):
        c = self.confirmar_pago(self.reservar())
        self.admin.is_staff = True
        self.admin.is_superuser = True
        self.admin.save()
        self.client.force_login(self.admin)
        for nombre, pk in [("reservas_pago", c.pago.pk), ("reservas_cita", c.pk)]:
            url = reverse("admin:" + nombre + "_change", args=[pk])
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(
                self.client.post(url, {"estado": "CANCELADA"}).status_code, 403
            )
            self.assertEqual(
                self.client.post(
                    reverse("admin:" + nombre + "_delete", args=[pk]), {"post": "yes"}
                ).status_code,
                403,
            )
        c.refresh_from_db()
        self.assertEqual(c.estado, "CONFIRMADA")
        self.assertEqual(c.pago.estado, "COMPLETADO")

    def test_django_admin_preserva_identidad_de_perfil_y_rol_existente(self):
        self.admin.is_staff = True
        self.admin.is_superuser = True
        self.admin.save()
        self.client.force_login(self.admin)
        url = reverse("admin:barberos_perfilbarbero_change", args=[self.barbero.pk])
        r = self.client.post(
            url,
            {
                "usuario": self.otro_usuario.pk,
                "especialidad": "Cortes",
                "servicios": [self.servicio.pk],
                "activo": "on",
                "_save": "Guardar",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.barbero.refresh_from_db()
        self.assertEqual(self.barbero.usuario_id, self.usuario.pk)
        solicitud = RequestFactory().get("/admin/")
        solicitud.user = self.admin
        administrador = admin.site._registry[Usuario]
        self.assertIn("rol", administrador.get_readonly_fields(solicitud, self.cliente))

    def test_barbero_detalle_y_edicion_conservan_listado_filtrado(self):
        volver = reverse("barberos:gestion") + "?q=barbero&activo=si"
        r = self.client.get(
            reverse("barberos:detalle", args=[self.barbero.pk]), {"volver": volver}
        )
        self.assertEqual(r.context["listado_url"], volver)
        r = self.client.get(
            reverse("barberos:editar", args=[self.barbero.pk]), {"volver": volver}
        )
        self.assertIn("volver=", r.context["volver_url"])

    def test_editar_insumo_no_sobrescribe_un_movimiento_concurrente(self):
        i = Insumo.objects.create(nombre="Gel", unidad="ml")
        form = InsumoForm(
            {"nombre": "Gel nuevo", "unidad": "ml", "minimo": 2, "activo": "on"},
            instance=i,
        )
        self.assertTrue(form.is_valid())
        registrar_movimiento(self.admin, i.pk, "ENTRADA", 5, uuid.uuid4())
        form.save()
        i.refresh_from_db()
        self.assertEqual(i.cantidad, 5)
        self.assertEqual(i.nombre, "Gel nuevo")

    def test_unidad_no_cambia_si_se_registra_movimiento_despues_de_abrir_formulario(
        self,
    ):
        from django.core.exceptions import ValidationError

        i = Insumo.objects.create(nombre="Gel", unidad="ml")
        form = InsumoForm(
            {"nombre": "Gel", "unidad": "litros", "minimo": 2, "activo": "on"},
            instance=i,
        )
        self.assertTrue(form.is_valid())
        registrar_movimiento(self.admin, i.pk, "ENTRADA", 5, uuid.uuid4())
        with self.assertRaises(ValidationError):
            form.save()
        i.refresh_from_db()
        self.assertEqual(i.unidad, "ml")
        self.assertEqual(i.cantidad, 5)

    def test_alerta_pago_verificando_abre_el_mismo_conjunto(self):
        c = self.reservar()
        Pago.objects.filter(cita=c).update(estado="VERIFICANDO")
        r = self.client.get(reverse("usuarios:panel_admin"))
        self.assertEqual(r.context["pagos_en_proceso"], 1)
        self.assertContains(r, "finanzas=verificacion")
        r = self.client.get(reverse("reservas:gestion"), {"finanzas": "verificacion"})
        self.assertEqual(list(r.context["citas"]), [c])
