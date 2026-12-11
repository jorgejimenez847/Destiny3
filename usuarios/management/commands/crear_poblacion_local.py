from pathlib import Path
import secrets
from datetime import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from usuarios.models import Usuario
from servicios.models import Servicio
from barberos.models import PerfilBarbero, Horario

CLIENTES = [
    "Ana Ríos",
    "Carlos Medina",
    "María Vega",
    "Diego Torres",
    "Lucía Soto",
    "Gabriel Mora",
    "Valeria Cruz",
    "Andrés Luna",
    "Camila Reyes",
    "Mateo Pineda",
    "Sofía Acosta",
    "Daniel Ruiz",
    "Paula Solís",
    "Javier León",
    "Elena Vargas",
    "Ricardo Paz",
    "Natalia Gil",
    "Samuel Duarte",
    "Isabel Cedeño",
    "Emilio Prado",
]
BARBEROS = [
    "Luis Navarro",
    "Gabriel Castillo",
    "Sebastián Rojas",
    "David Ponce",
    "Marco Salazar",
    "Nicolás Arias",
    "Hugo Méndez",
    "Bruno Fuentes",
    "Adrián Herrera",
    "Tomás Serrano",
]
SERVICIOS = [
    ("Corte clásico", 30, "12.00", True),
    ("Degradado", 40, "16.00", True),
    ("Corte con tijera", 40, "18.00", True),
    ("Arreglo de barba", 20, "8.00", False),
    ("Corte y barba", 55, "22.00", True),
    ("Diseño de líneas", 20, "10.00", True),
    ("Corte infantil", 30, "10.00", True),
    ("Afeitado tradicional", 30, "14.00", False),
    ("Lavado y peinado", 20, "8.00", True),
    ("Corte premium", 60, "28.00", True),
    ("Perfilado de cejas", 10, "5.00", False),
    ("Mantenimiento de barba", 25, "10.00", False),
]

DESCRIPCIONES_SERVICIOS = {
    "Corte clásico": "Laterales y parte superior equilibrados, con un acabado sencillo de mantener.",
    "Degradado": "Transición gradual en los laterales y la nuca, con el largo que elijas arriba.",
    "Corte con tijera": "Forma y textura trabajadas con tijera para conservar el largo que prefieras.",
    "Arreglo de barba": "Recorte y definición de la barba y sus contornos.",
    "Corte y barba": "Corte de cabello y arreglo de barba en una misma cita.",
    "Diseño de líneas": "Líneas y detalles definidos para personalizar el acabado del corte.",
    "Corte infantil": "Corte de cabello para niños, ajustado al largo y la forma que necesiten.",
    "Afeitado tradicional": "Afeitado y definición del contorno para un acabado al ras.",
    "Lavado y peinado": "Lavado del cabello y peinado con el acabado que prefieras.",
    "Corte premium": "Una cita más larga para trabajar el corte y afinar los detalles del acabado.",
    "Perfilado de cejas": "Definición y limpieza del contorno de las cejas.",
    "Mantenimiento de barba": "Ajuste del largo y repaso de contornos para conservar la forma de la barba.",
}

DESCRIPCIONES_BARBEROS = [
    "Prefiere el trabajo con tijera y los acabados sencillos. También ofrece corte y barba en una misma visita.",
    "Combina cortes clásicos con detalles de líneas. Una opción para quien quiere definir el contorno o cambiar el peinado.",
    "Alterna el cuidado de la barba con cortes y degradados. Puedes elegir una cita de afeitado o un servicio completo.",
    "Trabaja el corte con tijera, el lavado y el peinado. Atiende también el mantenimiento de barba.",
    "Ofrece cortes clásicos e infantiles, además de diseños de líneas para dar un detalle distinto al acabado.",
    "Su catálogo reúne afeitado tradicional, arreglo de barba y cortes. Consulta los horarios de cada servicio.",
    "Se ocupa del corte y el acabado con peinado. Cuenta además con opciones de barba y perfilado de cejas.",
    "Entre sus servicios encontrarás corte con tijera y diseño de líneas. También puedes reservar un arreglo de barba.",
    "Puedes reservar con él un afeitado, un corte clásico o una combinación de corte y barba.",
    "Ofrece corte con tijera y degradado, junto con lavado y peinado para completar la visita.",
]


class Command(BaseCommand):
    help = "Añade cuentas y catálogo locales sin modificar los registros existentes."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "Este comando solo está disponible en desarrollo local con DEBUG=True."
            )
        destino = Path(settings.BASE_DIR) / "credenciales_locales.txt"
        if not any(
            line.strip() == "/credenciales_locales.txt"
            for line in (Path(settings.BASE_DIR) / ".gitignore")
            .read_text(encoding="utf-8")
            .splitlines()
        ):
            raise CommandError(
                "Excluye /credenciales_locales.txt en .gitignore antes de ejecutar el comando."
            )
        registros = []
        with transaction.atomic():
            servicios = []
            for nombre, duracion, precio, admite_estilo in SERVICIOS:
                servicio, _ = Servicio.objects.get_or_create(
                    nombre=nombre,
                    defaults={
                        "duracion_minutos": duracion,
                        "admite_estilo": admite_estilo,
                        "precio": precio,
                        "descripcion": DESCRIPCIONES_SERVICIOS[nombre],
                    },
                )
                servicios.append(servicio)
            for rol, nombres in [
                ("CLIENTE", CLIENTES),
                ("BARBERO", BARBEROS),
                ("ADMIN", ["Jorge Mendoza", "Laura Cabrera", "Pedro Velasco"]),
            ]:
                for i, nombre in enumerate(nombres):
                    # El nombre de usuario permanece estable entre ejecuciones.
                    from django.utils.text import slugify

                    usuario_nombre = slugify(nombre).replace("-", ".") + str(27 + i)
                    if Usuario.objects.filter(username=usuario_nombre).exists():
                        continue
                    clave = (
                        secrets.choice(["Corte", "Agenda", "Barba"])
                        + str(secrets.randbelow(900000) + 100000)
                        + "!"
                    )
                    primero, apellido = nombre.split(" ", 1)
                    usuario = Usuario.objects.create_user(
                        username=usuario_nombre,
                        password=clave,
                        first_name=primero,
                        last_name=apellido,
                        email=usuario_nombre + "@example.com",
                        rol=rol,
                    )
                    registros.append(
                        f"{nombre} | {rol} | {usuario_nombre} | {usuario.email} | {clave}\n"
                    )
                    if rol == "BARBERO":
                        perfil = PerfilBarbero.objects.create(
                            usuario=usuario,
                            especialidad=[
                                "Corte clásico",
                                "Degradados",
                                "Barba y afeitado",
                            ][i % 3],
                            descripcion=DESCRIPCIONES_BARBEROS[i],
                        )
                        perfil.servicios.set(
                            [s for j, s in enumerate(servicios) if j % 3 != i % 3]
                        )
                        for dia in range(6):
                            Horario.objects.create(
                                barbero=perfil,
                                dia=dia,
                                inicio=time(9 + i % 2),
                                fin=time(17 + i % 2),
                                descanso_inicio=time(12 + i % 2),
                                descanso_fin=time(13 + i % 2),
                            )
            if registros:
                # Solo se incluyen contraseñas de las cuentas recién creadas.
                with destino.open("a", encoding="utf-8") as archivo:
                    if archivo.tell() == 0:
                        archivo.write("Nombre | Rol | Usuario | Correo | Contraseña\n")
                    archivo.writelines(registros)
        self.stdout.write(
            f"Cuentas nuevas: {len(registros)}. Accesos guardados en credenciales_locales.txt. Los usuarios y contraseñas anteriores se conservan."
        )
