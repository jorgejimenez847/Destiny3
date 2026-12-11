import secrets
import uuid
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from PIL import Image


def validar_foto(archivo):
    if archivo.size > 3 * 1024 * 1024:
        raise ValidationError("La fotografía no debe superar 3 MB.")
    try:
        archivo.seek(0)
        with Image.open(archivo) as imagen:
            if (
                imagen.format not in ("JPEG", "PNG", "WEBP")
                or imagen.width * imagen.height > 16000000
            ):
                raise ValueError()
            imagen.verify()
        archivo.seek(0)
    except Exception:
        raise ValidationError(
            "Utiliza una fotografía JPEG, PNG o WebP válida."
        ) from None


class Estilo(models.Model):
    nombre = models.CharField(max_length=100)
    descripcion = models.TextField()
    foto = models.ImageField(upload_to="estilos/", validators=[validar_foto])
    procedencia = models.CharField(max_length=600)
    licencia = models.CharField(max_length=300)
    activo = models.BooleanField(default=True)

    def __str__(self):
        return self.nombre


class Insumo(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    unidad = models.CharField(max_length=30)
    cantidad = models.DecimalField(
        max_digits=12, decimal_places=3, default=0, editable=False
    )
    minimo = models.DecimalField(
        max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)]
    )
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(cantidad__gte=0, minimo__gte=0),
                name="insumo_existencias_validas",
            )
        ]

    @property
    def requiere_reposicion(self):
        return self.cantidad <= self.minimo

    def __str__(self):
        return f"{self.nombre} ({self.unidad})"


class Movimiento(models.Model):
    solicitud = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    tipo = models.CharField(
        max_length=8, choices=[("ENTRADA", "Entrada"), ("CONSUMO", "Consumo")]
    )
    cantidad = models.DecimalField(max_digits=12, decimal_places=3)
    cita = models.ForeignKey(
        "reservas.Cita", null=True, blank=True, on_delete=models.PROTECT
    )
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(cantidad__gt=0, tipo__in=["ENTRADA", "CONSUMO"]),
                name="movimiento_cantidad_valida",
            )
        ]
        ordering = ["-fecha", "-pk"]


class ConfiguracionComision(models.Model):
    barbero = models.OneToOneField("barberos.PerfilBarbero", on_delete=models.PROTECT)
    porcentaje = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(porcentaje__gte=0, porcentaje__lte=100),
                name="porcentaje_comision_valido",
            )
        ]


class Comision(models.Model):
    cita = models.OneToOneField("reservas.Cita", on_delete=models.PROTECT)
    barbero = models.ForeignKey("barberos.PerfilBarbero", on_delete=models.PROTECT)
    base = models.DecimalField(max_digits=8, decimal_places=2)
    porcentaje = models.DecimalField(max_digits=5, decimal_places=2)
    importe = models.DecimalField(max_digits=8, decimal_places=2)
    creada_en = models.DateTimeField(auto_now_add=True)
    liquidada_en = models.DateTimeField(null=True, blank=True)
    liquidada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )

    class Meta:
        ordering = ["-creada_en", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    base__gt=0, porcentaje__gte=0, porcentaje__lte=100, importe__gte=0
                ),
                name="comision_importes_validos",
            )
        ]


def codigo_nuevo():
    return secrets.token_urlsafe(12)


class Llegada(models.Model):
    cita = models.OneToOneField(
        "reservas.Cita", on_delete=models.PROTECT, related_name="llegada"
    )
    codigo = models.CharField(
        max_length=24, unique=True, default=codigo_nuevo, editable=False
    )
    fecha = models.DateTimeField(null=True, blank=True)
    validada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True
    )


class Reprogramacion(models.Model):
    solicitud = models.UUIDField(unique=True, default=uuid.uuid4)
    cita = models.ForeignKey("reservas.Cita", on_delete=models.PROTECT)
    anterior = models.DateTimeField()
    nuevo = models.DateTimeField()
    motivo = models.CharField(max_length=120)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    fecha = models.DateTimeField(auto_now_add=True)


class Espera(models.Model):
    cliente = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    servicio = models.ForeignKey("servicios.Servicio", on_delete=models.PROTECT)
    barbero = models.ForeignKey(
        "barberos.PerfilBarbero", on_delete=models.PROTECT, null=True, blank=True
    )
    estilo = models.ForeignKey("operaciones.Estilo", null=True, blank=True, on_delete=models.PROTECT)
    fecha = models.DateField()
    desde_hora = models.TimeField(null=True, blank=True)
    hasta_hora = models.TimeField(null=True, blank=True)
    oportunidad_inicio = models.DateTimeField(null=True, blank=True, editable=False)
    oportunidad_barbero = models.ForeignKey("barberos.PerfilBarbero", related_name="oportunidades_espera", null=True, blank=True, on_delete=models.PROTECT)
    contactada_en = models.DateTimeField(null=True, blank=True, editable=False)
    finalizada_en = models.DateTimeField(null=True, blank=True, editable=False)
    finalizada_por = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="esperas_finalizadas", null=True, blank=True, on_delete=models.PROTECT)
    cierre = models.CharField(max_length=180, blank=True, editable=False)
    estado = models.CharField(
        max_length=12,
        choices=[
            ("PENDIENTE", "Pendiente"),
            ("CONTACTADO", "Contactado"),
            ("CERRADO", "Cerrada"),
            ("CANCELADA", "Retirada"),
            ("EXPIRADA", "Vencida"),
        ],
        default="PENDIENTE",
    )
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creada_en"]
        constraints = [
            models.CheckConstraint(condition=models.Q(desde_hora__isnull=True, hasta_hora__isnull=True) | models.Q(desde_hora__isnull=False, hasta_hora__isnull=False, hasta_hora__gt=models.F("desde_hora")), name="espera_rango_valido"),
            models.UniqueConstraint(
                fields=["cliente", "servicio", "fecha"],
                condition=models.Q(estado="PENDIENTE"),
                name="espera_pendiente_unica",
            )
        ]


    @property
    def estado_cliente(self):
        if self.estado in ("PENDIENTE", "CONTACTADO") and self.oportunidad_inicio:
            return "Hay un horario disponible"
        return self.get_estado_display()

    @property
    def puede_retirarse(self):
        return self.estado in ("PENDIENTE", "CONTACTADO")

    @property
    def consulta_url(self):
        from django.urls import reverse
        from urllib.parse import urlencode
        datos = {"servicio": self.servicio_id, "fecha": self.fecha.isoformat()}
        if self.estilo_id:
            datos["estilo"] = self.estilo_id
        if self.oportunidad_barbero_id or self.barbero_id:
            datos["barbero"] = self.oportunidad_barbero_id or self.barbero_id
        return reverse("barberos:disponibilidad") + "?" + urlencode(datos)


class Preferencia(models.Model):
    cliente = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    barberos = models.ManyToManyField("barberos.PerfilBarbero", blank=True)
    servicios = models.ManyToManyField("servicios.Servicio", blank=True)


class Resena(models.Model):
    cita = models.OneToOneField(
        "reservas.Cita", on_delete=models.PROTECT, related_name="resena"
    )
    cliente = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    barbero = models.ForeignKey(
        "barberos.PerfilBarbero", on_delete=models.PROTECT, related_name="valoraciones"
    )
    calificacion = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comentario = models.CharField(max_length=700)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(calificacion__gte=1, calificacion__lte=5),
                name="resena_calificacion_valida",
            )
        ]


class Correo(models.Model):
    clave = models.CharField(max_length=160, unique=True)
    cita = models.ForeignKey("reservas.Cita", null=True, blank=True, on_delete=models.PROTECT)
    espera = models.ForeignKey(Espera, null=True, blank=True, on_delete=models.PROTECT)
    tipo = models.CharField(max_length=20)
    destinatario = models.EmailField()
    asunto = models.CharField(max_length=160)
    contenido = models.TextField()
    creado_en = models.DateTimeField(auto_now_add=True)
    enviado_en = models.DateTimeField(null=True, blank=True)
    procesando_hasta = models.DateTimeField(null=True, blank=True)
    intentos = models.PositiveSmallIntegerField(default=0)


class Cupon(models.Model):
    codigo = models.CharField(max_length=40, unique=True)
    tipo = models.CharField(
        max_length=10, choices=[("PORCENTAJE", "Porcentaje"), ("FIJO", "Importe fijo")]
    )
    valor = models.DecimalField(
        max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal(".01"))]
    )
    desde = models.DateTimeField()
    hasta = models.DateTimeField()
    max_usos = models.PositiveIntegerField(
        default=100, validators=[MinValueValidator(1)]
    )
    limite_cliente = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1)]
    )
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    valor__gt=0,
                    max_usos__gt=0,
                    limite_cliente__gt=0,
                    hasta__gt=models.F("desde"),
                ),
                name="cupon_datos_validos",
            ),
            models.CheckConstraint(
                condition=models.Q(tipo="FIJO")
                | models.Q(tipo="PORCENTAJE", valor__lte=100),
                name="cupon_porcentaje_valido",
            ),
        ]

    def clean(self):
        if self.codigo:
            self.codigo = self.codigo.strip().upper()
        if self.desde and self.hasta and self.hasta <= self.desde:
            raise ValidationError("La vigencia final debe ser posterior a la inicial.")
        if self.tipo == "PORCENTAJE" and self.valor is not None and self.valor > 100:
            raise ValidationError("El porcentaje no puede superar 100.")

    def __str__(self):
        return self.codigo


class AplicacionCupon(models.Model):
    cupon = models.ForeignKey(Cupon, on_delete=models.PROTECT)
    cita = models.OneToOneField("reservas.Cita", on_delete=models.PROTECT)
    cliente = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    descuento = models.DecimalField(max_digits=8, decimal_places=2)
    fecha = models.DateTimeField(auto_now_add=True)
