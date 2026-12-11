from django.test import TestCase
from django.urls import reverse
from usuarios.models import Usuario
from servicios.models import Servicio


class AdministracionRolesTests(TestCase):
    def setUp(self):
        self.servicio = Servicio.objects.create(
            nombre="Corte", precio=8, duracion_minutos=30
        )

    def test_staff_de_otro_rol_no_puede_entrar_al_administrador(self):
        for rol in ("CLIENTE", "BARBERO"):
            usuario = Usuario.objects.create_user(
                username=rol.lower(), rol=rol, is_staff=True, is_superuser=True
            )
            self.client.force_login(usuario)
            respuesta = self.client.get(
                reverse("admin:servicios_servicio_change", args=[self.servicio.pk])
            )
            self.assertEqual(respuesta.status_code, 403)

    def test_administrador_autorizado_conserva_acceso(self):
        usuario = Usuario.objects.create_superuser("admin", password="Clave-segura-123")
        self.client.force_login(usuario)
        self.assertEqual(
            self.client.get(
                reverse("admin:servicios_servicio_change", args=[self.servicio.pk])
            ).status_code,
            200,
        )

    def test_rol_administrador_sin_staff_no_obtiene_acceso(self):
        usuario = Usuario.objects.create_user("gestor", rol="ADMIN")
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
