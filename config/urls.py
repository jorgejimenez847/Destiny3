"""
URL configuration for config project.
"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import TemplateView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", TemplateView.as_view(template_name="home.html"), name="home"),
    path("cuentas/", include("usuarios.urls")),
    path("servicios/", include("servicios.urls")),
    path("barberos/", include("barberos.urls")),
    path("reservas/", include("reservas.urls")),
    path("operaciones/", include("operaciones.urls")),
]

# Recarga automática del navegador (solo desarrollo)
if settings.DEBUG:
    urlpatterns += [
        path("__reload__/", include("django_browser_reload.urls")),
    ]

if settings.DEBUG:
    from django.conf.urls.static import static
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
