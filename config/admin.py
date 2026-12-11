from functools import wraps
from django.contrib.admin import AdminSite
from django.core.exceptions import PermissionDenied
from usuarios.permisos import es_administrador


class SitioAdministracion(AdminSite):
    def has_permission(self, request):
        return es_administrador(request.user) and super().has_permission(request)

    def admin_view(self, view, cacheable=False):
        protegida = super().admin_view(view, cacheable=cacheable)

        @wraps(protegida)
        def comprobar_rol(request, *args, **kwargs):
            usuario = request.user
            if (
                usuario.is_authenticated
                and usuario.is_active
                and usuario.is_staff
                and not es_administrador(usuario)
            ):
                raise PermissionDenied
            return protegida(request, *args, **kwargs)

        return comprobar_rol
