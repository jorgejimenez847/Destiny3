from decimal import Decimal
from urllib.parse import urlencode, urlsplit, parse_qs
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from barberos.forms import DisponibilidadForm
from barberos.models import Ocupacion
from barberos.tests.base import momento
from reservas.tests.base import ReservaTestCase
from reservas.models import Cita, Pago
from operaciones.models import Estilo
from servicios.models import Servicio
from usuarios.models import Usuario


class ExperienciaVisitanteTests(ReservaTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # La foto no necesita almacenarse para comprobar los enlaces y permisos.
        cls.estilo = Estilo.objects.create(
            nombre="Fade bajo",
            descripcion="Laterales cortos.",
            foto="estilos/referencia.jpg",
            procedencia="Autor, https://example.test/foto",
            licencia="CC BY 4.0 https://creativecommons.org/licenses/by/4.0/",
        )
        cls.cejas = Servicio.objects.create(
            nombre="Cejas", precio=3, duracion_minutos=10, admite_estilo=False
        )
        cls.barbero.servicios.add(cls.cejas)

    def seleccion(self, **cambios):
        datos = {
            "servicio": self.servicio.pk,
            "barbero": self.barbero.pk,
            "fecha": "2030-01-07",
            "estilo": self.estilo.pk,
        }
        datos.update(cambios)
        return datos

    def resumen_url(self, **cambios):
        datos = self.seleccion()
        datos.pop("fecha")
        datos["inicio"] = momento(9).isoformat()
        datos.update(cambios)
        return reverse("reservas:resumen") + "?" + urlencode(datos)

    def test_catalogo_ofrece_reservar_y_conserva_el_servicio_sin_crear_retencion(self):
        r = self.client.get(reverse("servicios:lista"))
        self.assertContains(
            r, reverse("barberos:disponibilidad") + "?servicio=" + str(self.servicio.pk)
        )
        r = self.client.get(
            reverse("barberos:disponibilidad"), {"servicio": self.cejas.pk}
        )
        self.assertEqual(str(r.context["form"]["servicio"].value()), str(self.cejas.pk))
        self.assertFalse(Cita.objects.exists())
        self.assertFalse(Ocupacion.objects.exists())

    def test_visitante_consulta_y_recibe_opciones_de_acceso_sin_apartar_horario(self):
        r = self.client.get(reverse("barberos:disponibilidad"), self.seleccion())
        self.assertContains(r, 'id="reserva-acceso"')
        self.assertContains(r, "data-auth-required")
        self.assertContains(r, "data-register")
        self.assertContains(r, "data-login")
        self.assertFalse(Cita.objects.exists())
        self.assertFalse(Ocupacion.objects.exists())

    def test_estilo_no_se_admite_en_cejas_aunque_se_manipule_el_formulario(self):
        form = DisponibilidadForm(self.seleccion(servicio=self.cejas.pk))
        self.assertFalse(form.is_valid())
        self.assertIn("estilo", form.errors)

    def test_compatibilidad_no_depende_del_nombre(self):
        self.servicio.nombre = "Servicio personalizado"
        self.servicio.save()
        form = DisponibilidadForm(self.seleccion())
        self.assertTrue(form.is_valid(), form.errors)
        self.cejas.nombre = "Corte"
        self.cejas.save()
        self.assertFalse(
            DisponibilidadForm(self.seleccion(servicio=self.cejas.pk)).is_valid()
        )

    def test_servicio_sin_estilo_permite_reservar_sin_referencia(self):
        cita = self.reservar(servicio_id=self.cejas.pk, precio_esperado=Decimal("3"))
        self.assertIsNone(cita.estilo_id)
        self.assertEqual(cita.duracion_minutos, 10)

    def test_backend_rechaza_referencia_incompatible_sin_crear_pago_ni_ocupacion(self):
        with self.assertRaises(ValidationError):
            self.reservar(
                servicio_id=self.cejas.pk,
                precio_esperado=Decimal("3"),
                estilo_id=self.estilo.pk,
            )
        self.assertFalse(Cita.objects.exists())
        self.assertFalse(Pago.objects.exists())
        self.assertFalse(Ocupacion.objects.exists())

    def test_referencia_opcional_no_cambia_precio_ni_duracion(self):
        cita = self.reservar(estilo_id=self.estilo.pk)
        self.assertEqual(cita.precio, Decimal(self.servicio.precio))
        self.assertEqual(cita.duracion_minutos, self.servicio.duracion_minutos)

    def test_resumen_rechaza_estilo_incompatible(self):
        self.client.force_login(self.cliente)
        r = self.client.get(self.resumen_url(servicio=self.cejas.pk))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(urlsplit(r.url).path, reverse("barberos:disponibilidad"))
        self.assertFalse(Cita.objects.exists())

    def test_cambio_de_compatibilidad_entre_resumen_y_confirmacion_se_revalida(self):
        self.client.force_login(self.cliente)
        r = self.client.get(self.resumen_url())
        token = r.context["form"]["seleccion"].value()
        self.servicio.admite_estilo = False
        self.servicio.save()
        r = self.client.post(reverse("reservas:confirmar"), {"seleccion": token})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Cita.objects.exists())
        self.assertFalse(Ocupacion.objects.exists())

    def test_barbero_incompatible_es_rechazado(self):
        self.otro.servicios.remove(self.servicio)
        form = DisponibilidadForm(self.seleccion(barbero=self.otro.pk))
        self.assertFalse(form.is_valid())
        self.assertIn("barbero", form.errors)

    def test_horario_ocupado_durante_el_login_se_rechaza_y_conserva_la_consulta(self):
        self.reservar()
        self.client.force_login(self.cliente)
        r = self.client.get(self.resumen_url())
        self.assertEqual(r.status_code, 302)
        datos = parse_qs(urlsplit(r.url).query)
        self.assertEqual(datos["servicio"], [str(self.servicio.pk)])
        self.assertEqual(datos["fecha"], ["2030-01-07"])
        self.assertEqual(Cita.objects.count(), 1)

    def test_cambiar_horario_conserva_servicio_barbero_estilo_y_fecha(self):
        self.client.force_login(self.cliente)
        r = self.client.get(self.resumen_url())
        destino = r.context["consulta_url"]
        datos = parse_qs(urlsplit(destino).query)
        self.assertEqual(datos["servicio"], [str(self.servicio.pk)])
        self.assertEqual(datos["estilo"], [str(self.estilo.pk)])
        self.assertEqual(datos["barbero"], [str(self.barbero.pk)])
        self.assertEqual(datos["fecha"], ["2030-01-07"])
        self.assertContains(r, 'href="' + destino.replace("&", "&amp;") + '"')
        self.assertFalse(Cita.objects.exists())

    def test_resumen_sigue_exigiendo_autenticacion_en_el_servidor(self):
        self.assertEqual(self.client.get(self.resumen_url()).status_code, 302)
        self.assertFalse(Cita.objects.exists())

    def test_creditos_se_conservan_fuera_de_las_tarjetas(self):
        r = self.client.get(reverse("operaciones:estilos"))
        html = r.content.decode()
        tarjeta = html.split("<article", 1)[1].split("</article>", 1)[0]
        self.assertNotIn("https://example.test/foto", tarjeta)
        self.assertContains(r, "Créditos de las fotografías")
        self.assertContains(r, "https://example.test/foto")
        self.assertContains(r, "CC BY 4.0")

    def test_barberos_publicos_muestran_servicios_activos_y_excluyen_otros_roles(self):
        self.cejas.activo = False
        self.cejas.save()
        r = self.client.get(reverse("operaciones:barberos"))
        self.assertContains(r, self.servicio.nombre)
        self.assertNotContains(r, "Cejas")
        self.usuario.rol = "CLIENTE"
        self.usuario.save()
        self.assertNotIn(
            self.barbero.pk,
            [
                p.pk
                for p in self.client.get(reverse("operaciones:barberos")).context[
                    "perfiles"
                ]
            ],
        )


class ContinuidadAutenticacionTests(TestCase):
    def datos(self, **cambios):
        datos = {
            "username": "nuevo",
            "email": "nuevo@example.test",
            "password1": "Clave-Completamente-Distinta-8754!",
            "password2": "Clave-Completamente-Distinta-8754!",
        }
        datos.update(cambios)
        return datos

    def test_registro_conserva_destino_y_no_crea_reserva(self):
        destino = reverse("barberos:disponibilidad") + "?servicio=1&barbero=2"
        r = self.client.post(reverse("usuarios:registro"), self.datos(next=destino))
        self.assertRedirects(r, destino, fetch_redirect_response=False)
        self.assertEqual(Usuario.objects.get(username="nuevo").rol, "CLIENTE")
        self.assertFalse(Cita.objects.exists())

    def test_registro_rechaza_redireccion_externa(self):
        for i, destino in enumerate(
            ("https://ajeno.example/", "//ajeno.example/", "javascript:alert(1)")
        ):
            self.client.logout()
            r = self.client.post(
                reverse("usuarios:registro"),
                self.datos(
                    username=f"nuevo{i}", email=f"nuevo{i}@example.test", next=destino
                ),
            )
            self.assertRedirects(
                r, reverse("usuarios:redirigir_por_rol"), fetch_redirect_response=False
            )

    def test_error_de_registro_y_enlaces_conservan_next(self):
        destino = reverse("barberos:disponibilidad") + "?servicio=1"
        r = self.client.post(
            reverse("usuarios:registro"), self.datos(password2="distinta", next=destino)
        )
        self.assertEqual(r.context["next"], destino)
        self.assertContains(r, 'name="next"')
        self.assertFalse(Usuario.objects.exists())

    def test_login_conserva_destino_local(self):
        Usuario.objects.create_user(
            "cliente", password="Acceso-seguro-56789", rol="CLIENTE"
        )
        destino = reverse("barberos:disponibilidad") + "?servicio=1"
        r = self.client.post(
            reverse("usuarios:login"),
            {"username": "cliente", "password": "Acceso-seguro-56789", "next": destino},
        )
        self.assertRedirects(r, destino, fetch_redirect_response=False)

    def test_descripciones_iniciales_son_individuales_y_catalogo_tiene_configuracion(
        self,
    ):
        from usuarios.management.commands.crear_poblacion_local import (
            BARBEROS,
            DESCRIPCIONES_BARBEROS,
            SERVICIOS,
        )

        self.assertEqual(len(BARBEROS), len(DESCRIPCIONES_BARBEROS))
        self.assertEqual(len(set(DESCRIPCIONES_BARBEROS)), len(BARBEROS))
        servicios = {nombre: admite for nombre, _, _, admite in SERVICIOS}
        self.assertFalse(servicios["Perfilado de cejas"])
        self.assertFalse(servicios["Arreglo de barba"])
        self.assertTrue(servicios["Corte clásico"])
