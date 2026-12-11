import time
from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections
from operaciones.servicios import procesar_correos


class Command(BaseCommand):
    help = "Entrega las notificaciones y prepara recordatorios de próximas citas."

    def add_arguments(self, parser):
        parser.add_argument("--una-vez", action="store_true")

    def handle(self, *args, **options):
        self.stdout.write("Procesador de correos iniciado.")
        try:
            while True:
                close_old_connections()
                try:
                    procesar_correos()
                except DatabaseError:
                    self.stderr.write(
                        "No se pudo consultar la bandeja de salida. Se reintentará."
                    )
                    if options["una_vez"]:
                        raise
                if options["una_vez"]:
                    break
                time.sleep(5)
        except KeyboardInterrupt:
            self.stdout.write("Procesador de correos detenido.")
