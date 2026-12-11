from django import forms
from barberos.forms import EstiloForm


class SeleccionForm(EstiloForm, forms.Form):
    servicio = forms.IntegerField(min_value=1)
    barbero = forms.IntegerField(min_value=1)
    inicio = forms.DateTimeField()
    estilo = forms.IntegerField(min_value=1, required=False)
    cupon = forms.CharField(max_length=40, required=False)


class ConfirmacionForm(forms.Form):
    seleccion = forms.CharField(widget=forms.HiddenInput)


class CancelacionForm(EstiloForm, forms.Form):
    motivo = forms.CharField(
        label="Motivo de la cancelación",
        max_length=180,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class EstadoCitaForm(EstiloForm, forms.Form):
    estado = forms.ChoiceField(label="Nuevo estado", choices=[])
    confirmar = forms.BooleanField(label="Confirmo el cambio de estado")

    def __init__(self, *args, opciones=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["estado"].choices = opciones


class FiltroCitasForm(EstiloForm, forms.Form):
    q = forms.CharField(
        label="Buscar cliente, servicio o barbero", max_length=100, required=False
    )
    desde = forms.DateField(
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    hasta = forms.DateField(
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    estado = forms.ChoiceField(required=False)
    barbero = forms.ModelChoiceField(
        queryset=None, required=False, empty_label="Todos los barberos"
    )
    servicio = forms.ModelChoiceField(
        queryset=None, required=False, empty_label="Todos los servicios"
    )

    def __init__(
        self, *args, administrador=False, actor=None, seccion="agenda", **kwargs
    ):
        from barberos.models import PerfilBarbero
        from servicios.models import Servicio
        from .models import Cita

        super().__init__(*args, **kwargs)
        self.fields["estado"].choices = [
            ("", "Todos los estados"),
            *Cita.Estado.choices,
        ]
        self.fields["servicio"].queryset = Servicio.objects.all()
        if administrador:
            from usuarios.models import Usuario
            from django.db.models import Q
            self.fields["q"].label = "Buscar cliente"
            self.fields["q"].widget.attrs["placeholder"] = "Nombre o usuario"
            self.fields["cliente"] = forms.ModelChoiceField(queryset=Usuario.objects.filter(Q(rol="CLIENTE") | Q(citas__isnull=False)).distinct().order_by("username"), required=False, empty_label="Todos los clientes")
            self.fields["cliente"].widget = forms.HiddenInput()
            self.fields["finanzas"] = forms.ChoiceField(label="Pago", required=False, choices=[("", "Todos los pagos"), ("pendiente", "Pendientes de pago"), ("verificacion", "Pagos en verificación"), ("reembolso", "Reembolsos pendientes"), ("revision", "Reembolsos en revisión"), ("verificado", "Pagos verificados"), ("local", "Registros locales")])
            self.fields["finanzas"].widget.attrs.update(self.fields["servicio"].widget.attrs)
            self.fields["barbero"].queryset = PerfilBarbero.objects.select_related(
                "usuario"
            )
        else:
            from django.db.models import Q

            self.fields.pop("barbero")
            self.fields["q"].label = "Cliente"
            self.fields["q"].widget.attrs.update(
                {
                    "list": "clientes-agenda",
                    "placeholder": "Nombre o usuario",
                    "autocomplete": "off",
                }
            )
            self.fields["servicio"].queryset = Servicio.objects.none()
            self.fields["servicio"].label_from_instance = (
                lambda servicio: servicio.nombre
                + (" (inactivo)" if not servicio.activo else "")
            )
            if actor is not None and actor.is_authenticated and actor.rol == "BARBERO":
                self.fields["servicio"].queryset = Servicio.objects.filter(
                    Q(barberos__usuario=actor) | Q(cita__barbero__usuario=actor)
                ).distinct()
            self.fields["periodo"] = forms.ChoiceField(
                label="Período de las citas",
                choices=[
                    ("hoy", "Hoy"),
                    ("semana", "Esta semana"),
                    ("todas", "Todas"),
                    ("personalizado", "Rango de fechas"),
                ],
                widget=forms.RadioSelect(attrs={"class": "periodo-opciones"}),
            )
            if seccion != "agenda":
                self.fields.pop("estado")
            if seccion == "comisiones":
                self.fields["liquidacion"] = forms.ChoiceField(
                    label="Liquidación",
                    required=False,
                    choices=[
                        ("", "Todas"),
                        ("pendiente", "Pendientes"),
                        ("liquidada", "Liquidadas"),
                    ],
                    widget=forms.Select(
                        attrs={
                            "class": self.fields["servicio"].widget.attrs.get(
                                "class", ""
                            )
                        }
                    ),
                )
            self.order_fields(
                ["periodo", "desde", "hasta", "q", "servicio", "estado", "liquidacion"]
            )

    def clean(self):
        datos = super().clean()
        if (
            datos.get("desde")
            and datos.get("hasta")
            and datos["desde"] > datos["hasta"]
        ):
            raise forms.ValidationError(
                "La fecha final debe ser igual o posterior a la inicial."
            )
        if datos.get("periodo") == "personalizado" and not (
            datos.get("desde") or datos.get("hasta")
        ):
            raise forms.ValidationError(
                "Indica al menos una fecha para consultar el rango."
            )
        return datos
