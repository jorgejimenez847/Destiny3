from django.test import TestCase
from django.urls import reverse


class NavegacionParcialTests(TestCase):
    def test_redireccion_no_sigue_operaciones_y_conserva_la_ruta(self):
        url = reverse("reservas:lista")
        normal = self.client.get(url)
        self.assertEqual(normal.status_code, 302)
        parcial = self.client.get(url, HTTP_X_THIRD_CUT="1")
        self.assertEqual(parcial.status_code, 200)
        self.assertEqual(parcial.json()["redirect"], normal.url)
        self.assertIn("no-store", parcial["Cache-Control"])

    def test_fragmento_contiene_shell_sin_quitar_el_reproductor_del_documento(self):
        respuesta = self.client.get(reverse("home"), HTTP_X_THIRD_CUT="1")
        self.assertContains(respuesta, 'id="content-shell"')
        self.assertContains(respuesta, 'id="ambiente"', count=1)
        self.assertIn("X-Third-Cut", respuesta["Vary"])

    def test_visitante_puede_descubrir_barberos_desde_la_navegacion(self):
        respuesta = self.client.get(reverse("home"))
        self.assertContains(respuesta, 'href="' + reverse("operaciones:barberos") + '">Barberos</a>')
