from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Usuario


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("Información adicional", {"fields": ("rol", "telefono")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (("Información adicional", {"fields": ("rol", "telefono", "email", "first_name", "last_name")}),)
    list_display = ("username", "email", "rol", "is_staff")
    def get_readonly_fields(self, request, obj=None):
        campos = super().get_readonly_fields(request, obj)
        return (*campos, "rol") if obj else campos

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "telefono":
            kwargs["label"] = "Teléfono"
        return super().formfield_for_dbfield(db_field, request, **kwargs)
