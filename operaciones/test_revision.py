import uuid
from datetime import timedelta
from unittest.mock import patch
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from reservas.tests.base import ReservaTestCase
from reservas.models import Cita, Pago
from reservas.servicios import cambiar_estado_operativo, estados_operativos_permitidos
from operaciones.models import Insumo, Movimiento, Espera
from operaciones.servicios import registrar_movimiento


class RevisionIntegracionTests(ReservaTestCase):
    def test_movimientos_antiguos_siguen_accesibles_mediante_paginacion(self):
        insumo = Insumo.objects.create(nombre="Cuchillas", unidad="unidades")
        for i in range(51):
            registrar_movimiento(self.admin, insumo.pk, "ENTRADA", 1, uuid.uuid4())
        primero = Movimiento.objects.order_by("pk").first()
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("operaciones:panel"), {"mov_pagina": 3})
        pagina = respuesta.context["movimientos"]
        self.assertEqual(pagina.paginator.count, 51)
        self.assertEqual(len(pagina.object_list), 1)
        self.assertIn(primero, pagina.object_list)
        self.assertContains(respuesta, "Página 3 de 3")

    def test_lista_espera_paginada_muestra_barbero_y_no_expone_otros_clientes(self):
        desde = timezone.localdate() + timedelta(days=1)
        for i in range(26):
            Espera.objects.create(
                cliente=self.cliente,
                servicio=self.servicio,
                barbero=self.barbero,
                fecha=desde + timedelta(days=i),
            )
        Espera.objects.create(cliente=self.admin, servicio=self.servicio, fecha=desde)
        self.client.force_login(self.cliente)
        respuesta = self.client.get(reverse("operaciones:espera"), {"pagina": 2})
        pagina = respuesta.context["solicitudes"]
        self.assertEqual(pagina.paginator.count, 26)
        self.assertEqual(len(pagina.object_list), 1)
        self.assertContains(respuesta, str(self.barbero))
        self.assertNotContains(respuesta, "Consultar contacto del cliente")

    def test_contacto_de_espera_solo_se_muestra_a_administradores(self):
        Espera.objects.create(
            cliente=self.cliente,
            servicio=self.servicio,
            barbero=self.barbero,
            fecha=timezone.localdate(),
        )
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("operaciones:espera"))
        self.assertContains(
            respuesta, reverse("usuarios:editar", args=[self.cliente.pk])
        )

    def test_atencion_rechaza_un_estado_pagado_sin_evidencia_de_captura(self):
        cita = self.reservar()
        Cita.objects.filter(pk=cita.pk).update(estado="CONFIRMADA")
        Pago.objects.filter(cita=cita).update(estado="COMPLETADO")
        cita.refresh_from_db()
        with patch("reservas.servicios.timezone.now", return_value=cita.inicio):
            self.assertEqual(estados_operativos_permitidos(cita, self.usuario), [])
            with self.assertRaises(ValidationError):
                cambiar_estado_operativo(cita.pk, "EN_ATENCION", self.usuario)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, "CONFIRMADA")

    def test_los_selectores_no_consultan_cada_usuario_de_barbero_por_separado(self):
        from usuarios.models import Usuario
        from barberos.models import PerfilBarbero
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from operaciones.forms import PreferenciaForm, ComisionForm, EsperaForm

        for i in range(10):
            usuario = Usuario.objects.create_user(username=f"perfil{i}", rol="BARBERO")
            PerfilBarbero.objects.create(usuario=usuario, especialidad="Cortes")
        for clase in (PreferenciaForm, ComisionForm, EsperaForm):
            with CaptureQueriesContext(connection) as consultas:
                html = clase().as_p()
            self.assertIn("perfil9", html)
            self.assertLessEqual(
                len(consultas),
                4,
                f"{clase.__name__}: {len(consultas)} consultas para renderizar selectores",
            )

    def test_carga_de_fotografias_cierra_el_archivo_almacenado(self):
        from tempfile import TemporaryDirectory
        from io import BytesIO, StringIO
        from PIL import Image
        from unittest.mock import Mock
        from django.test import override_settings
        from django.core.management import call_command
        from operaciones.models import Estilo

        imagen = BytesIO()
        Image.new("RGB", (64, 64), "#d6a663").save(imagen, "JPEG")
        meta = Mock()
        meta.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "imageinfo": [
                            {
                                "url": "https://upload.wikimedia.org/referencia.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Referencia.jpg",
                                "extmetadata": {
                                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                    "Artist": {"value": "Autor"},
                                    "LicenseUrl": {
                                        "value": "https://creativecommons.org/licenses/by-sa/4.0/"
                                    },
                                },
                            }
                        ]
                    }
                }
            }
        }
        foto = Mock()
        foto.iter_content.return_value = [imagen.getvalue()]
        guardados = []
        original = Estilo.save

        def guardar(estilo, *args, **kwargs):
            original(estilo, *args, **kwargs)
            guardados.append(estilo)

        with TemporaryDirectory() as carpeta, override_settings(
            DEBUG=True, MEDIA_ROOT=carpeta
        ):
            with patch(
                "operaciones.management.commands.cargar_estilos_abiertos.REFERENCIAS",
                [("Referencia", "Referencia.jpg", "Corte")],
            ), patch(
                "operaciones.management.commands.cargar_estilos_abiertos.requests.Session"
            ) as sesion, patch.object(
                Estilo, "save", guardar
            ):
                sesion.return_value.get.side_effect = [meta, foto]
                call_command("cargar_estilos_abiertos", stdout=StringIO())
            self.assertEqual(len(guardados), 1)
            self.assertTrue(guardados[0].foto.closed)
            self.assertEqual(Estilo.objects.count(), 1)

    def test_selector_de_consumos_identifica_fecha_cliente_y_barbero(self):
        from operaciones.forms import CitaCompletadaChoiceField

        cita = self.reservar()
        texto = CitaCompletadaChoiceField(
            queryset=Cita.objects.none()
        ).label_from_instance(cita)
        self.assertIn(cita.cliente_nombre, texto)
        self.assertIn(cita.barbero_nombre, texto)
        self.assertIn("07/01/2030", texto)

    def test_asistente_comienza_por_el_servicio(self):
        from barberos.forms import DisponibilidadForm

        self.assertEqual(
            list(DisponibilidadForm().fields),
            ["servicio", "estilo", "cupon", "barbero", "fecha"],
        )

    def test_fallo_de_correo_se_registra_sin_exponer_el_mensaje_privado(self):
        from reservas.servicios import procesar_pago
        from operaciones.servicios import procesar_correos

        self.cliente.email = "cliente@example.test"
        self.cliente.save()
        cita = self.con_orden()
        with patch("reservas.servicios.PayPalClient") as api:
            api._id.side_effect = lambda valor: valor
            api.return_value.consultar.return_value = self.orden(
                cita, "COMPLETED", self.captura()
            )
            procesar_pago(cita.pk)
        with self.assertLogs(
            "operaciones.servicios", level="WARNING"
        ) as registros, patch(
            "django.core.mail.EmailMessage.send",
            side_effect=OSError("contenido privado"),
        ):
            procesar_correos()
        self.assertIn("OSError", " ".join(registros.output))
        self.assertNotIn("contenido privado", " ".join(registros.output))
        cita.refresh_from_db()
        self.assertEqual(cita.estado, "CONFIRMADA")

    def test_volver_desde_llegada_regresa_a_la_cita_autorizada(self):
        cita = self.reservar()
        self.client.force_login(self.usuario)
        respuesta = self.client.get(reverse("operaciones:llegada", args=[cita.pk]))
        destino = reverse("reservas:gestion_detalle", args=[cita.pk])
        self.assertContains(respuesta, 'href="' + destino + '">Volver</a>')
        self.assertEqual(self.client.get(destino).status_code, 200)
