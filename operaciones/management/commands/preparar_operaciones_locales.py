import uuid
from decimal import Decimal
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from usuarios.models import Usuario
from barberos.models import PerfilBarbero
from reservas.models import Cita, Pago
from operaciones.models import Insumo, ConfiguracionComision, Llegada
from operaciones.servicios import registrar_movimiento, generar_comision

INSUMOS = [
    ("Cuchillas", "unidades", 40, 100),
    ("Guantes", "pares", 20, 100),
    ("Champú", "ml", 500, 3000),
    ("Gel", "ml", 200, 1200),
    ("Cera", "g", 100, 600),
    ("Espuma de afeitar", "ml", 300, 1500),
    ("Loción", "ml", 200, 1000),
    ("Desinfectante", "ml", 500, 3000),
    ("Alcohol", "ml", 500, 2000),
    ("Toallas", "unidades", 10, 30),
    ("Capas", "unidades", 5, 15),
    ("Peines", "unidades", 5, 20),
    ("Cepillos", "unidades", 3, 12),
    ("Papel de cuello", "tiras", 50, 300),
    ("Talco", "g", 100, 500),
    ("Aceite de barba", "ml", 100, 400),
    ("Bálsamo", "g", 100, 400),
    ("Jabón", "ml", 500, 2000),
    ("Limpiavidrios", "ml", 300, 1500),
    ("Bolsas", "unidades", 20, 80),
    ("Papel toalla", "rollos", 4, 20),
    ("Lubricante de máquina", "ml", 100, 400),
    ("Mascarillas", "unidades", 20, 60),
    ("Algodón", "g", 100, 300),
    ("Hisopos", "unidades", 30, 100),
]


class Command(BaseCommand):
    help = "Prepara inventario y configuración locales sin fabricar pagos ni modificar datos existentes."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Este comando solo se ejecuta en desarrollo local.")
        actor = Usuario.objects.filter(rol="ADMIN", is_active=True).first()
        if not actor:
            raise CommandError("Necesitas una cuenta administradora activa.")
        with transaction.atomic():
            for nombre, unidad, minimo, entrada in INSUMOS + [
                ("Gel efecto mate", "g", 100, 40),
                ("Papel de cuello hipoalergénico", "tiras", 80, 30),
            ]:
                insumo, nuevo = Insumo.objects.get_or_create(
                    nombre=nombre, defaults={"unidad": unidad, "minimo": minimo}
                )
                if nuevo:
                    solicitud = uuid.uuid5(
                        uuid.NAMESPACE_URL, "thirdcut:inventario:" + nombre
                    )
                    registrar_movimiento(
                        actor, insumo.pk, "ENTRADA", entrada, solicitud
                    )
            for i, barbero in enumerate(PerfilBarbero.objects.order_by("pk")):
                ConfiguracionComision.objects.get_or_create(
                    barbero=barbero, defaults={"porcentaje": Decimal(25 + i % 4 * 5)}
                )
            for cita in Cita.objects.filter(
                estado__in=["CONFIRMADA", "COMPLETADA"], pago__estado="COMPLETADO"
            ).select_related("pago"):
                if not cita.pago.captura_verificada:
                    continue
                if cita.estado == "CONFIRMADA":
                    Llegada.objects.get_or_create(cita=cita)
                else:
                    generar_comision(cita)
        self.stdout.write(
            "Inventario y porcentajes preparados. Códigos y comisiones sincronizados solo para pagos registrados y verificados."
        )
