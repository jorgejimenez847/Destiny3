from decimal import Decimal
import uuid
from django import forms
from barberos.forms import EstiloForm
from reservas.models import Cita
from .models import Estilo, Insumo, ConfiguracionComision


class EstiloCorteForm(EstiloForm, forms.ModelForm):
    class Meta:
        model = Estilo
        fields = ["nombre", "descripcion", "foto", "procedencia", "licencia", "activo"]
        labels = {
            "descripcion": "Descripción",
            "foto": "Fotografía",
            "procedencia": "Autor y fuente",
            "licencia": "Licencia",
        }


class InsumoForm(EstiloForm, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.movimiento_set.exists():
            self.fields["unidad"].disabled = True
            self.fields["unidad"].help_text = "La unidad se conserva porque este insumo ya tiene movimientos."

    def save(self, commit=True):
        from django.db import transaction
        from django.core.exceptions import ValidationError

        instancia = super().save(commit=False)
        if not commit:
            return instancia
        if not instancia.pk:
            instancia.save()
            return instancia
        with transaction.atomic():
            actual = Insumo.objects.select_for_update().get(pk=instancia.pk)
            if actual.movimiento_set.exists() and instancia.unidad != actual.unidad:
                raise ValidationError("La unidad no puede cambiar porque el insumo ya tiene movimientos.")
            instancia.cantidad = actual.cantidad
            instancia.save(update_fields=self.Meta.fields)
        return instancia

    class Meta:
        model = Insumo
        fields = ["nombre", "unidad", "minimo", "activo"]
        labels = {"unidad": "Unidad de medida", "minimo": "Stock mínimo"}


class ComisionForm(EstiloForm, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["barbero"].queryset = self.fields[
            "barbero"
        ].queryset.select_related("usuario")

    class Meta:
        model = ConfiguracionComision
        fields = ["barbero", "porcentaje"]


class CitaCompletadaChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, cita):
        from django.utils import timezone

        fecha = timezone.localtime(cita.inicio).strftime("%d/%m/%Y %H:%M")
        cliente = cita.cliente_nombre or cita.cliente.username
        return f"{fecha}, {cliente}, {cita.servicio_nombre}, {cita.barbero_nombre}"


class MovimientoForm(EstiloForm, forms.Form):
    insumo = forms.ModelChoiceField(queryset=Insumo.objects.filter(activo=True))
    tipo = forms.ChoiceField(choices=[("ENTRADA", "Entrada"), ("CONSUMO", "Consumo")])
    cantidad = forms.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal(".001")
    )
    cita = CitaCompletadaChoiceField(
        queryset=Cita.objects.filter(
            estado="COMPLETADA", pago__estado="COMPLETADO"
        ).select_related("cliente"),
        required=False,
        label="Cita completada (opcional)",
    )
    solicitud = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)


class LlegadaForm(EstiloForm, forms.Form):
    codigo = forms.CharField(max_length=24, label="Código de llegada")


class ReprogramacionForm(EstiloForm, forms.Form):
    inicio = forms.DateTimeField(
        label="Nuevo inicio (hora de Panamá)",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )
    motivo = forms.CharField(max_length=120)
    solicitud = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)


from .models import Preferencia, Espera, Resena


class PreferenciaForm(EstiloForm, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["barberos"].queryset = (
            self.fields["barberos"]
            .queryset.filter(
                activo=True, usuario__is_active=True, usuario__rol="BARBERO"
            )
            .select_related("usuario")
        )
        self.fields["servicios"].queryset = self.fields["servicios"].queryset.filter(
            activo=True
        )

    class Meta:
        model = Preferencia
        fields = ["barberos", "servicios"]
        labels = {"barberos": "Barberos favoritos", "servicios": "Servicios preferidos"}
        widgets = {
            "barberos": forms.CheckboxSelectMultiple(),
            "servicios": forms.CheckboxSelectMultiple(),
        }


class EsperaForm(EstiloForm, forms.ModelForm):
    class Meta:
        model = Espera
        fields = ["servicio", "estilo", "barbero", "fecha", "desde_hora", "hasta_hora"]
        labels = {
            "estilo": "Estilo de referencia (opcional)",
            "barbero": "Barbero (opcional)",
            "desde_hora": "Desde (opcional)",
            "hasta_hora": "Hasta (opcional)",
        }
        widgets = {
            "fecha": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            **{
                n: forms.TimeInput(format="%H:%M", attrs={"type": "time"})
                for n in ("desde_hora", "hasta_hora")
            },
        }

    def __init__(self, *args, **kwargs):
        from django.utils import timezone

        super().__init__(*args, **kwargs)
        self.fields["servicio"].queryset = self.fields["servicio"].queryset.filter(
            activo=True
        )
        self.fields["estilo"].queryset = Estilo.objects.filter(activo=True)
        self.fields["estilo"].empty_label = "Sin estilo de referencia"
        self.fields["servicio"].empty_label = "Selecciona un servicio"
        perfiles = self.fields["barbero"].queryset.filter(
            activo=True, usuario__is_active=True, usuario__rol="BARBERO"
        )
        servicio_id = (
            self.data.get("servicio") if self.is_bound else self.initial.get("servicio")
        )
        if servicio_id and str(servicio_id).isdigit():
            perfiles = perfiles.filter(servicios=servicio_id)
        self.fields["barbero"].queryset = perfiles.select_related("usuario").distinct()
        self.fields["barbero"].empty_label = "Cualquier barbero compatible"
        self.fields["fecha"].widget.attrs["min"] = timezone.localdate().isoformat()
        self.fields["estilo"].widget.attrs["aria-describedby"] = "estilo-ayuda"

    def clean_fecha(self):
        from django.utils import timezone

        fecha = self.cleaned_data["fecha"]
        if fecha < timezone.localdate():
            raise forms.ValidationError("Selecciona hoy o una fecha futura.")
        return fecha

    def clean(self):
        datos = super().clean()
        if (
            datos.get("estilo")
            and datos.get("servicio")
            and not datos["servicio"].admite_estilo
        ):
            self.add_error("estilo", "Este servicio no admite un estilo de corte.")
        desde, hasta = datos.get("desde_hora"), datos.get("hasta_hora")
        if bool(desde) != bool(hasta) or (desde and hasta and desde >= hasta):
            raise forms.ValidationError(
                "Completa ambas horas y selecciona un rango de inicio a fin válido."
            )
        from django.utils import timezone

        if (
            datos.get("fecha") == timezone.localdate()
            and hasta
            and hasta <= timezone.localtime().time().replace(tzinfo=None)
        ):
            self.add_error("hasta_hora", "Ese rango horario ya terminó. Elige otro.")
        return datos


class ResenaForm(EstiloForm, forms.ModelForm):
    class Meta:
        model = Resena
        fields = ["calificacion", "comentario"]
        labels = {"calificacion": "Calificación", "comentario": "Tu opinión"}
        widgets = {"comentario": forms.Textarea(attrs={"rows": 4})}


from .models import Cupon


class CuponForm(EstiloForm, forms.ModelForm):
    class Meta:
        model = Cupon
        fields = [
            "codigo",
            "tipo",
            "valor",
            "desde",
            "hasta",
            "max_usos",
            "limite_cliente",
            "activo",
        ]
        labels = {
            "codigo": "Código",
            "tipo": "Tipo de descuento",
            "valor": "Valor del descuento",
            "desde": "Inicio de vigencia",
            "hasta": "Fin de vigencia",
            "max_usos": "Usos máximos",
            "limite_cliente": "Usos por cliente",
        }
        widgets = {
            nombre: forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}
            )
            for nombre in ("desde", "hasta")
        }
