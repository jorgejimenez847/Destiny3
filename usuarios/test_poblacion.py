from pathlib import Path
from tempfile import TemporaryDirectory
from io import StringIO
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from usuarios.models import Usuario
from servicios.models import Servicio


class PoblacionLocalTests(TestCase):
    @override_settings(DEBUG=False)
    def test_no_crea_cuentas_en_produccion(self):
        with self.assertRaises(CommandError):
            call_command("crear_poblacion_local")
        self.assertFalse(Usuario.objects.exists())

    def test_creacion_repetida_conserva_cuentas_claves_y_catalogo(self):
        with TemporaryDirectory() as carpeta, override_settings(
            DEBUG=True, BASE_DIR=Path(carpeta)
        ):
            Path(carpeta, ".gitignore").write_text(
                "/credenciales_locales.txt\n", encoding="utf-8"
            )
            existente = Usuario.objects.create_user(
                username="cuenta_anterior", password="Anterior-2026!"
            )
            call_command("crear_poblacion_local", stdout=StringIO())
            usuarios = list(Usuario.objects.order_by("pk").values())
            servicios = list(Servicio.objects.order_by("pk").values())
            archivo = Path(carpeta, "credenciales_locales.txt")
            contenido = archivo.read_text(encoding="utf-8")
            self.assertEqual(len(usuarios), 34)
            self.assertEqual(len(servicios), 12)
            self.assertNotIn("cuenta_anterior", contenido)
            call_command("crear_poblacion_local", stdout=StringIO())
            self.assertEqual(list(Usuario.objects.order_by("pk").values()), usuarios)
            self.assertEqual(list(Servicio.objects.order_by("pk").values()), servicios)
            self.assertEqual(archivo.read_text(encoding="utf-8"), contenido)
            existente.refresh_from_db()
            self.assertTrue(existente.check_password("Anterior-2026!"))

    def test_exige_exclusion_de_credenciales_antes_de_crear_datos(self):
        with TemporaryDirectory() as carpeta, override_settings(
            DEBUG=True, BASE_DIR=Path(carpeta)
        ):
            Path(carpeta, ".gitignore").write_text("", encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("crear_poblacion_local")
            self.assertFalse(Usuario.objects.exists())
