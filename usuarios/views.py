from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render
from django.views.generic import TemplateView
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import LoginForm, RegistroForm
from .models import Usuario
from .permisos import RolRequeridoMixin


def registro(request):
    if request.user.is_authenticated:
        return redirect("usuarios:redirigir_por_rol")
    destino = request.POST.get("next", request.GET.get("next", ""))
    if not url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        destino = ""
    form = RegistroForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "¡Cuenta creada correctamente!")
        return redirect(destino or "usuarios:redirigir_por_rol")
    return render(request, "usuarios/registro.html", {"form": form, "next": destino})


class CustomLoginView(LoginView):
    template_name = "usuarios/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True


@login_required
def redirigir_por_rol(request):
    """Envía al usuario a la pantalla que le corresponde según su rol."""
    destinos = {
        Usuario.Rol.CLIENTE: "usuarios:panel_cliente",
        Usuario.Rol.BARBERO: "usuarios:panel_barbero",
        Usuario.Rol.ADMIN: "usuarios:panel_admin",
    }
    return redirect(destinos.get(request.user.rol, "home"))


class PanelClienteView(RolRequeridoMixin, TemplateView):
    template_name = "usuarios/panel_cliente.html"
    roles_permitidos = [Usuario.Rol.CLIENTE]

    def get_context_data(self, **kwargs):
        from reservas.models import Cita
        from django.utils import timezone
        contexto = super().get_context_data(**kwargs)
        contexto["proximas"] = Cita.objects.filter(cliente=self.request.user, fin__gt=timezone.now(), estado__in=["PENDIENTE", "CONFIRMADA", "EN_ATENCION"]).select_related("pago", "cancelacion").prefetch_related("eventos").order_by("inicio")[:5]
        from operaciones.espera import actualizar_oportunidades
        from operaciones.models import Espera, Preferencia
        actualizar_oportunidades(self.request.user.pk)
        contexto["oportunidades"] = Espera.objects.filter(cliente=self.request.user, estado__in=["PENDIENTE","CONTACTADO"], oportunidad_inicio__isnull=False).select_related("servicio","oportunidad_barbero__usuario")[:5]
        preferencia = Preferencia.objects.filter(cliente=self.request.user).first()
        contexto["servicios_preferidos"] = preferencia.servicios.filter(activo=True) if preferencia else []
        contexto["resenas_pendientes"] = Cita.objects.filter(cliente=self.request.user, estado="COMPLETADA", pago__estado="COMPLETADO", resena__isnull=True).order_by("-inicio")[:3]
        return contexto


class PanelBarberoView(RolRequeridoMixin, TemplateView):
    template_name = "usuarios/panel_barbero.html"
    roles_permitidos = [Usuario.Rol.BARBERO]

    def get_context_data(self, **kwargs):
        from reservas.consultas import contexto_agenda

        contexto = super().get_context_data(**kwargs)
        contexto.update(contexto_agenda(self.request.user, self.request.GET))
        return contexto


class PanelAdminView(RolRequeridoMixin, TemplateView):
    template_name = "usuarios/panel_admin.html"
    roles_permitidos = [Usuario.Rol.ADMIN]

    def get_context_data(self, **kwargs):
        from reservas.consultas import resumen_dashboard

        contexto = super().get_context_data(**kwargs)
        contexto.update(resumen_dashboard())
        from reservas.consultas import atencion_dashboard
        contexto.update(atencion_dashboard())
        return contexto
