from django import forms
from .models import Bloqueo, Horario, PerfilBarbero

CAMPO = "w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-zinc-100 focus:border-amber-400"

class EstiloForm:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = CAMPO
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs["class"] = "h-5 w-5 accent-amber-500"

class ServiciosPerfilField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, servicio):
        from django.utils.html import format_html

        return format_html(
            '<span class="servicio-nombre">{}<small>{} min</small></span><span class="servicio-estado">{}</span>',
            servicio.nombre,
            servicio.duracion_minutos,
            "Activo" if servicio.activo else "Inactivo",
        )


class PerfilForm(EstiloForm, forms.ModelForm):
    from servicios.models import Servicio

    servicios = ServiciosPerfilField(
        queryset=Servicio.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Servicios asignados",
        help_text="Los servicios inactivos se conservan para consulta y no están disponibles para nuevas reservas.",
    )

    class Meta:
        model = PerfilBarbero
        fields = ["usuario", "especialidad", "descripcion", "servicios", "activo"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}
        help_texts = {
            "activo": "Solo los perfiles activos de usuarios activos aparecerán en disponibilidad."
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["usuario"].disabled = True
        self.fields["usuario"].queryset = self.fields["usuario"].queryset.filter(
            rol="BARBERO"
        )
        self.fields["servicios"].widget.attrs["class"] = "servicios-opciones"

class HorarioForm(EstiloForm, forms.ModelForm):
    class Meta:
        model = Horario
        fields = ["dia", "inicio", "fin", "descanso_inicio", "descanso_fin"]
        widgets = {name: forms.TimeInput(format="%H:%M", attrs={"type": "time"})
                   for name in ["inicio", "fin", "descanso_inicio", "descanso_fin"]}
        help_texts = {"dia": "Puedes añadir varios turnos por día si no se superponen.",
                      "descanso_inicio": "Opcional. Completa ambas horas para descontar el descanso."}

class BloqueoForm(EstiloForm, forms.ModelForm):
    class Meta:
        model = Bloqueo
        fields = ["inicio", "fin", "motivo", "nota"]
        widgets = {name: forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"})
                   for name in ["inicio", "fin"]}
        help_texts = {"inicio": "Hora de Panamá. Para un día completo, comienza a las 00:00.",
                      "fin": "Para bloquear un día completo, termina a las 00:00 del día siguiente. También puedes bloquear varios días."}


class DisponibilidadForm(EstiloForm, forms.Form):
    from operaciones.models import Estilo

    estilo = forms.ModelChoiceField(
        queryset=Estilo.objects.filter(activo=True),
        required=False,
        empty_label="Sin estilo de referencia",
    )
    cupon = forms.CharField(
        max_length=40,
        required=False,
        label="Cupón (opcional)",
        widget=forms.TextInput(
            attrs={"placeholder": "Ej.: TU-CODIGO", "autocomplete": "off"}
        ),
    )
    servicio = forms.ModelChoiceField(
        queryset=None, empty_label="Selecciona un servicio"
    )
    barbero = forms.ModelChoiceField(queryset=None, empty_label="Selecciona un barbero")
    fecha = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )

    def __init__(self, *args, cliente=None, **kwargs):
        from servicios.models import Servicio
        from django.utils import timezone

        super().__init__(*args, **kwargs)
        self.order_fields(["servicio", "estilo", "cupon", "barbero", "fecha"])
        self.fields["servicio"].queryset = Servicio.objects.filter(activo=True)
        perfiles = PerfilBarbero.objects.filter(
            activo=True, usuario__is_active=True, usuario__rol="BARBERO"
        )
        servicio_id = (
            self.data.get("servicio") if self.is_bound else self.initial.get("servicio")
        )
        if servicio_id and str(servicio_id).isdigit():
            perfiles = perfiles.filter(servicios=servicio_id)
        self.barberos_favoritos = []
        if cliente is not None and cliente.is_authenticated and cliente.rol == "CLIENTE":
            from operaciones.models import Preferencia
            from django.db.models import Case, When, Value, IntegerField
            preferencia = Preferencia.objects.filter(cliente=cliente).first()
            if preferencia:
                favoritos = list(preferencia.servicios.values_list("pk", flat=True))
                self.barberos_favoritos = list(preferencia.barberos.values_list("pk", flat=True))
                self.fields["servicio"].queryset = self.fields["servicio"].queryset.annotate(prioridad=Case(When(pk__in=favoritos, then=Value(0)), default=Value(1), output_field=IntegerField())).order_by("prioridad", "nombre")
                perfiles = perfiles.annotate(prioridad=Case(When(pk__in=self.barberos_favoritos, then=Value(0)), default=Value(1), output_field=IntegerField())).order_by("prioridad", "usuario__first_name", "usuario__username")
        self.fields["barbero"].queryset = perfiles.select_related("usuario").distinct()
        self.fields["fecha"].widget.attrs["min"] = timezone.localdate().isoformat()
        self.fields["estilo"].label = "Estilo de referencia (opcional)"
        self.fields["estilo"].widget.attrs["aria-describedby"] = "estilo-ayuda"

    def clean(self):
        datos = super().clean()
        servicio = datos.get("servicio")
        if servicio and datos.get("estilo") and not servicio.admite_estilo:
            self.add_error("estilo", "Este servicio no admite un estilo de corte.")
        return datos

    def clean_fecha(self):
        from django.utils import timezone

        fecha = self.cleaned_data["fecha"]
        if fecha < timezone.localdate():
            raise forms.ValidationError("Selecciona hoy o una fecha futura.")
        return fecha


class FiltroBarberosForm(EstiloForm, forms.Form):
    q = forms.CharField(label="Buscar nombre o especialidad", max_length=100, required=False)
    activo = forms.ChoiceField(label="Perfil", required=False, choices=[("", "Todos los perfiles"), ("si", "Activos"), ("no", "Inactivos")])
    servicio = forms.ModelChoiceField(queryset=None, required=False, empty_label="Todos los servicios")

    def __init__(self, *args, **kwargs):
        from servicios.models import Servicio
        super().__init__(*args, **kwargs)
        self.fields["servicio"].queryset = Servicio.objects.all()


class DisponibilidadGestionForm(DisponibilidadForm):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields.pop("estilo")
        self.fields.pop("cupon")
