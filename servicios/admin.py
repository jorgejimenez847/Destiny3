from django.contrib import admin
from .models import Servicio
from .forms import ServicioForm

@admin.register(Servicio)
class ServicioAdmin(admin.ModelAdmin):
    form = ServicioForm