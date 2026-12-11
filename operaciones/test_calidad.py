from datetime import timedelta
from html.parser import HTMLParser
from unittest.mock import patch
import re

from django import forms
from django.core.exceptions import ValidationError
from django.contrib.auth.password_validation import get_default_password_validators
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from barberos.forms import PerfilForm
from barberos.models import Ocupacion
from servicios.forms import ServicioForm
from servicios.models import Servicio
from usuarios.forms import (
    RegistroForm,
    AltaUsuarioForm,
    UsuarioGestionForm,
    NuevaContrasenaForm,
)
from reservas.tests.base import ReservaTestCase
from reservas.tests import test_gestion
from reservas.consultas import motivo_bloqueo_atencion
from reservas.models import Cita, Pago
from .models import Movimiento


class EnlacesParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.enlaces = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.enlaces.append(dict(attrs).get("href"))


class CalidadInterfazTests(ReservaTestCase):
    confirmar_pago = test_gestion.GestionReservaTests.confirmar_pago

    def datos_registro(self, **cambios):
        datos = {
            "username": "nuevacuenta",
            "email": "cuenta@example.test",
            "password1": "CorteSeguro_8361!Az",
            "password2": "CorteSeguro_8361!Az",
        }
        datos.update(cambios)
        return datos

    def test_registro_tutea_y_conserva_ayudas_de_todos_los_validadores(self):
        for form in (RegistroForm(), AltaUsuarioForm()):
            ayuda = str(form.fields["password1"].help_text)
            self.assertNotIn("Su contraseña", ayuda)
            self.assertNotIn("introduzca", str(form.fields["password2"].help_text))
            self.assertEqual(
                ayuda.count("<li>"), len(get_default_password_validators())
            )
            self.assertEqual(form.fields["password2"].label, "Confirmar contraseña")
            self.assertEqual(form.fields["telefono"].label, "Teléfono")

    def test_registro_no_acepta_claves_debiles_ni_confirmaciones_distintas(self):
        for datos in (
            self.datos_registro(password1="12345678", password2="12345678"),
            self.datos_registro(password2="OtraClave_789!"),
        ):
            form = RegistroForm(datos)
            self.assertFalse(form.is_valid())
            self.assertTrue("password1" in form.errors or "password2" in form.errors)
        self.assertTrue(RegistroForm(self.datos_registro()).is_valid())

    def test_ayuda_refleja_longitud_configurada_sin_fijar_una_regla_nueva(self):
        from django.contrib.auth.password_validation import get_password_validators

        validadores = get_password_validators(
            [
                {
                    "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
                    "OPTIONS": {"min_length": 13},
                }
            ]
        )
        with patch(
            "django.contrib.auth.password_validation.get_default_password_validators",
            return_value=validadores,
        ):
            form = RegistroForm()
        self.assertIn("13", str(form.fields["password1"].help_text))
        self.assertIn("Tu contraseña", str(form.fields["password1"].help_text))

    def test_nueva_contrasena_comparte_redaccion_y_mantiene_validacion(self):
        form = NuevaContrasenaForm(
            self.cliente, {"new_password1": "12345678", "new_password2": "12345678"}
        )
        self.assertFalse(form.is_valid())
        self.assertNotIn("Su contraseña", str(form.fields["new_password1"].help_text))
        self.assertEqual(form.fields["new_password2"].label, "Confirmar contraseña")

    def test_etiquetas_acentuadas_en_cuentas_y_servicios(self):
        self.assertEqual(UsuarioGestionForm().fields["telefono"].label, "Teléfono")
        self.assertEqual(ServicioForm().fields["descripcion"].label, "Descripción")
        from django.contrib import admin
        from django.test import RequestFactory
        from usuarios.models import Usuario

        request = RequestFactory().get("/admin/")
        request.user = self.admin
        request.user.is_staff = request.user.is_superuser = True
        self.assertEqual(
            admin.site._registry[Usuario]
            .get_form(request, obj=self.cliente)
            .base_fields["telefono"]
            .label,
            "Teléfono",
        )
        self.assertEqual(
            admin.site._registry[Servicio]
            .get_form(request)
            .base_fields["descripcion"]
            .label,
            "Descripción",
        )

    def test_registro_renderiza_ayudas_en_contenedor_valido_y_uniforme(self):
        r = self.client.get(reverse("usuarios:registro"))
        html = r.content.decode()
        self.assertContains(r, 'id="id_password1_helptext"')
        self.assertContains(r, "form-help")
        self.assertContains(r, "Los campos con * son obligatorios.")
        self.assertNotRegex(html, r"<p[^>]*>\s*<ul>")
        self.assertNotContains(r, "Su contraseña")

    def test_reprogramacion_y_resena_regresan_a_su_reserva_sin_alterarla(self):
        c = self.confirmar_pago(self.reservar())
        self.client.force_login(self.cliente)
        antes = (
            c.inicio,
            c.fin,
            c.expira_en,
            c.estado,
            c.pago.estado,
            c.eventos.count(),
            Ocupacion.objects.count(),
        )
        for nombre in ("operaciones:reprogramar", "operaciones:resena"):
            with patch("reservas.paypal.requests.Session") as paypal:
                r = self.client.get(reverse(nombre, args=[c.pk]))
                self.assertEqual(r.status_code, 200)
                destino = reverse("reservas:detalle", args=[c.pk])
                self.assertEqual(r.context["volver_url"], destino)
                self.assertContains(r, "Volver a mi reserva")
                self.assertNotContains(r, "Volver a la gestión")
                parser = EnlacesParser()
                parser.feed(r.content.decode())
                self.assertNotIn("", parser.enlaces)
                self.assertNotIn(None, parser.enlaces)
                self.client.get(destino)
                paypal.assert_not_called()
        c.refresh_from_db()
        self.assertEqual(
            (
                c.inicio,
                c.fin,
                c.expira_en,
                c.estado,
                c.pago.estado,
                c.eventos.count(),
                Ocupacion.objects.count(),
            ),
            antes,
        )

    def test_regreso_de_cliente_no_acepta_destinos_inyectados(self):
        c = self.reservar()
        self.client.force_login(self.cliente)
        r = self.client.get(
            reverse("operaciones:reprogramar", args=[c.pk]),
            {"volver": "https://example.test"},
        )
        self.assertEqual(
            r.context["volver_url"], reverse("reservas:detalle", args=[c.pk])
        )

    def test_otro_cliente_o_barbero_no_accede_al_formulario_ajeno(self):
        c = self.reservar()
        for actor, codigo in (
            (self.admin, 403),
            (self.usuario, 403),
            (self.otro_usuario, 403),
        ):
            self.client.force_login(actor)
            self.assertEqual(
                self.client.get(
                    reverse("operaciones:reprogramar", args=[c.pk])
                ).status_code,
                codigo,
            )
        from usuarios.models import Usuario

        ajeno = Usuario.objects.create_user("ajeno-calidad", rol="CLIENTE")
        self.client.force_login(ajeno)
        self.assertEqual(
            self.client.get(
                reverse("operaciones:reprogramar", args=[c.pk])
            ).status_code,
            404,
        )

    def test_servicios_del_perfil_muestran_casillas_seleccion_y_estado(self):
        inactivo = Servicio.objects.create(
            nombre="Servicio retirado", precio=6, duracion_minutos=20, activo=False
        )
        self.barbero.servicios.add(inactivo)
        self.client.force_login(self.admin)
        r = self.client.get(reverse("barberos:editar", args=[self.barbero.pk]))
        form = r.context["form"]
        self.assertIsInstance(
            form.fields["servicios"].widget, forms.CheckboxSelectMultiple
        )
        self.assertSetEqual(
            set(form["servicios"].value()), {self.servicio.pk, inactivo.pk}
        )
        self.assertContains(r, "Inactivo")
        self.assertContains(r, "Activo")
        self.assertNotContains(r, "Ctrl")
        self.assertContains(r, "servicios-barbero")

    def test_etiquetas_de_servicio_escapan_contenido_html(self):
        s = Servicio.objects.create(
            nombre="<script>alert(1)</script>", precio=5, duracion_minutos=10
        )
        texto = str(PerfilForm().fields["servicios"].label_from_instance(s))
        self.assertNotIn("<script>", texto)
        self.assertIn("&lt;script&gt;", texto)

    def test_edicion_con_casillas_agrega_retira_y_conserva_historial(self):
        c = self.reservar()
        otro = Servicio.objects.create(nombre="Barba", precio=5, duracion_minutos=20)
        self.client.force_login(self.admin)
        r = self.client.post(
            reverse("barberos:editar", args=[self.barbero.pk]),
            {
                "usuario": self.usuario.pk,
                "especialidad": "Cortes",
                "servicios": [otro.pk],
                "activo": "on",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertSetEqual(
            set(self.barbero.servicios.values_list("pk", flat=True)), {otro.pk}
        )
        c.refresh_from_db()
        self.assertEqual(c.servicio_nombre, "Corte")
        self.assertEqual(c.duracion_minutos, 30)
        self.assertEqual(c.precio, 8)

    def test_servicio_inactivo_asignado_no_se_puede_reservar(self):
        self.servicio.activo = False
        self.servicio.save()
        with self.assertRaises(ValidationError):
            self.reservar()
        self.assertTrue(self.barbero.servicios.filter(pk=self.servicio.pk).exists())

    def test_formularios_comparten_campos_y_acciones_con_destinos_validos(self):
        self.client.force_login(self.admin)
        for nombre, args in [
            ("usuarios:crear", None),
            ("servicios:crear", None),
            ("barberos:editar", [self.barbero.pk]),
            ("operaciones:insumo_crear", None),
            ("operaciones:movimiento", None),
        ]:
            r = self.client.get(reverse(nombre, args=args))
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "Los campos con * son obligatorios.")
            self.assertContains(r, ">Cancelar</a>")
            self.assertNotContains(r, 'href=""')
            self.assertContains(r, "campo-edicion")

    def test_crear_editar_y_movimiento_tienen_acciones_distintas(self):
        from .models import Insumo

        i = Insumo.objects.create(nombre="Gel", unidad="ml")
        self.client.force_login(self.admin)
        for nombre, args, accion in [
            ("operaciones:insumo_crear", None, "Guardar"),
            ("operaciones:insumo_editar", [i.pk], "Guardar cambios"),
            ("operaciones:movimiento", None, "Registrar movimiento"),
        ]:
            r = self.client.get(reverse(nombre, args=args))
            self.assertEqual(r.context["texto_guardar"], accion)

    def test_titulos_especificos_con_marca_en_paginas_y_fragmentos(self):
        self.client.force_login(self.admin)
        for nombre, datos, titulo in [
            ("operaciones:insumo_crear", {}, "Registrar insumo"),
            ("operaciones:estilo_crear", {}, "Registrar estilo"),
            ("operaciones:panel", {"seccion": "comisiones"}, "Gestión de comisiones"),
            ("reservas:gestion", {}, "Gestionar reservas"),
        ]:
            for extra in ({}, {"HTTP_X_THIRD_CUT": "1"}):
                r = self.client.get(reverse(nombre), datos, **extra)
                self.assertContains(
                    r, "<title>" + titulo + " | Third Cut</title>", html=True
                )
        self.client.logout()
        for nombre, titulo in [
            ("home", "Inicio"),
            ("operaciones:barberos", "Nuestros barberos"),
            ("operaciones:estilos", "Estilos de corte"),
        ]:
            self.assertContains(
                self.client.get(reverse(nombre)),
                "<title>" + titulo + " | Third Cut</title>",
                html=True,
            )

    def test_revision_financiera_se_explica_antes_del_horario(self):
        c = self.confirmar_pago(self.reservar())
        Pago.objects.filter(cita=c).update(estado="REEMBOLSO_REVISION")
        self.client.force_login(self.admin)
        r = self.client.get(reverse("reservas:gestion_detalle", args=[c.pk]))
        self.assertContains(r, "El reembolso requiere revisión.")
        self.assertContains(r, "Consulta el reembolso en PayPal desde esta página.")
        self.assertNotContains(r, "cuando llegue su hora")
        self.assertContains(r, "Consultar reembolso en PayPal")
        self.assertEqual(r.context["opciones"], [])

    def test_barbero_con_revision_recibe_orientacion_sin_acciones_de_admin(self):
        c = self.confirmar_pago(self.reservar())
        Pago.objects.filter(cita=c).update(estado="REEMBOLSO_REVISION")
        self.client.force_login(self.usuario)
        r = self.client.get(reverse("reservas:gestion_detalle", args=[c.pk]))
        self.assertContains(r, "Contacta con la administración")
        self.assertNotContains(r, "Consultar reembolso en PayPal")
        self.assertEqual(r.context["opciones"], [])

    def test_pago_verificacion_reembolso_y_captura_incompleta_tienen_mensajes_distintos(
        self,
    ):
        c = self.confirmar_pago(self.reservar())
        for estado, parte in [
            ("VERIFICANDO", "pendiente de verificación"),
            ("REEMBOLSO_PENDIENTE", "reembolso está en proceso"),
            ("REEMBOLSADO", "pago fue reembolsado"),
        ]:
            Pago.objects.filter(cita=c).update(estado=estado)
            c = Cita.objects.select_related("pago").get(pk=c.pk)
            self.assertIn(parte, motivo_bloqueo_atencion(c, self.admin))
        Pago.objects.filter(cita=c).update(estado="COMPLETADO", captura_id=None)
        c = Cita.objects.select_related("pago").get(pk=c.pk)
        self.assertIn("pago requiere revisión", motivo_bloqueo_atencion(c, self.admin))

    def test_estados_terminales_no_sugieren_esperar_la_hora(self):
        c = self.confirmar_pago(self.reservar())
        for estado, parte in [
            ("CANCELADA", "cancelada"),
            ("EXPIRADA", "retención"),
            ("COMPLETADA", "finalizó"),
            ("NO_ASISTIO", "no asistida"),
            ("PAGO_FALLIDO", "rechazado"),
        ]:
            c.estado = estado
            texto = motivo_bloqueo_atencion(c, self.admin)
            self.assertIn(parte, texto)
            self.assertNotIn("a partir", texto)

    def test_motivo_horario_solo_cuando_pago_esta_verificado(self):
        c = self.confirmar_pago(self.reservar())
        self.assertIn(
            "a partir del 07/01/2030 a las 09:00",
            motivo_bloqueo_atencion(
                c, self.admin, ahora=c.inicio - timedelta(minutes=1)
            ),
        )

    def test_formularios_no_exponen_guardado_financiero(self):
        c = self.reservar()
        self.client.force_login(self.admin)
        r = self.client.post(
            reverse("reservas:estado", args=[c.pk]),
            {"estado": "CONFIRMADA", "confirmar": "on"},
        )
        self.assertEqual(r.status_code, 400)
        c.refresh_from_db()
        self.assertEqual(c.estado, "PENDIENTE")
        self.assertEqual(c.pago.estado, "NUEVO")
