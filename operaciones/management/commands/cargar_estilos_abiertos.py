import re
import uuid
from html import unescape
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from django.core.files.uploadedfile import SimpleUploadedFile
from operaciones.models import validar_foto
from urllib.parse import urlsplit
from io import BytesIO
from PIL import Image
import requests
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from django.core.exceptions import ValidationError
from operaciones.models import Estilo

REFERENCIAS = [
    (
        "Degradado clásico",
        "Fade Hair Cut.jpg",
        "Laterales degradados con transición progresiva.",
    ),
    (
        "Pompadour",
        "Pompadour hairstyle.jpg",
        "Volumen hacia atrás en la parte superior.",
    ),
    (
        "Degradado alto con volumen",
        "Hi-top fade.jpg",
        "Parte superior elevada y laterales cortos.",
    ),
]
REFERENCIAS += [
    (
        "Crew cut clásico",
        "Crew Cut, Semi Short Taper.jpg",
        "Parte superior corta con laterales de transición suave.",
    ),
    (
        "Undercut con textura",
        "Paul De La Cruz pauldlc undercut hair style.PNG",
        "Contraste entre laterales cortos y cabello más largo arriba.",
    ),
    (
        "Undercut clásico",
        "Undercut.jpg",
        "Laterales reducidos y parte superior definida.",
    ),
    (
        "César corto",
        "Tom Daley.jpg",
        "Corte corto con el frente dirigido hacia adelante.",
    ),
    (
        "Peinado hacia atrás",
        "Charlie Carver by Gage Skidmore.jpg",
        "Cabello dirigido hacia atrás con acabado pulido.",
    ),
    (
        "Clásico con volumen",
        "David Beckham UNICEF (cropped).jpg",
        "Línea clásica con volumen superior y peinado hacia atrás.",
    ),
    (
        "Corto con textura",
        "Colton Haynes Comic-Con 2012.jpg",
        "Largo corto con movimiento en la parte superior.",
    ),
    (
        "Crew cut natural",
        "Jensen Ackles 2015.jpg",
        "Parte superior corta y acabado natural.",
    ),
    (
        "Corto tradicional",
        "Leonardo DiCaprio.jpeg",
        "Corte tradicional de largo corto con laterales definidos.",
    ),
    (
        "Rapado bajo",
        "African American Man.jpg",
        "Corte muy corto que sigue el contorno de la cabeza.",
    ),
    (
        "Tupé marcado",
        "Harajuku tupe.jpg",
        "Volumen frontal pronunciado y peinado estructurado.",
    ),
    (
        "César clásico",
        "Antonio Banderas 2019 (cropped).jpg",
        "Cabello corto con flequillo compacto.",
    ),
    (
        "Rapado deportivo",
        "Channing-Tatum-Unwrapped-Fighting-Press-Junket-04-2009.jpg",
        "Largo reducido y mantenimiento sencillo.",
    ),
]


class Command(BaseCommand):
    help = "Carga fotografías de estilos con atribución y licencia verificadas desde Wikimedia Commons."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("La carga inicial solo se ejecuta en desarrollo local.")
        sesion = requests.Session()
        sesion.headers["User-Agent"] = "ThirdCut/1.0 (hairstyle catalogue)"
        sesion.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=2,
                    backoff_factor=1,
                    status_forcelist=[429, 502, 503, 504],
                    respect_retry_after_header=False,
                )
            ),
        )
        creados = 0
        for nombre, archivo, descripcion in REFERENCIAS:
            if Estilo.objects.filter(nombre=nombre).exists():
                continue
            try:
                respuesta = sesion.get(
                    "https://commons.wikimedia.org/w/api.php",
                    params={
                        "action": "query",
                        "format": "json",
                        "titles": "File:" + archivo,
                        "prop": "imageinfo",
                        "iiprop": "url|extmetadata",
                        "iiurlwidth": 640,
                    },
                    timeout=(5, 20),
                )
                respuesta.raise_for_status()
                pagina = next(iter(respuesta.json()["query"]["pages"].values()))
                info = pagina["imageinfo"][0]
                meta = info["extmetadata"]
                licencia = meta["LicenseShortName"]["value"]
                if licencia not in (
                    "CC BY-SA 2.0",
                    "CC BY-SA 2.5",
                    "CC BY-SA 3.0",
                    "CC BY-SA 4.0",
                    "CC BY 2.0",
                    "CC BY 3.0",
                    "CC BY 4.0",
                    "CC0",
                    "Public domain",
                ):
                    raise ValueError("Licencia no admitida")
                autor = " ".join(
                    unescape(re.sub("<[^>]+>", "", meta["Artist"]["value"])).split()
                )
                fuente = info["descriptionurl"]
                licencia_url = meta.get("LicenseUrl", {}).get("value", "")
                credito = f"{autor}, {fuente}"
                permiso = f"{licencia} {licencia_url} (versión reducida, sin recorte)"
                if len(credito) > 600 or len(permiso) > 300:
                    raise ValueError("La atribución requiere revisión")
                url = info.get("thumburl", info["url"])
                direccion = urlsplit(url)
                if direccion.scheme != "https" or direccion.netloc not in (
                    "upload.wikimedia.org",
                    "thumb.wikimedia.org",
                ):
                    raise ValueError("Servidor de imagen no admitido")
                foto = sesion.get(url, timeout=(5, 20), stream=True)
                foto.raise_for_status()
                datos = bytearray()
                for bloque in foto.iter_content(65536):
                    datos.extend(bloque)
                    if len(datos) > 3 * 1024 * 1024:
                        raise ValueError("Fotografía demasiado grande")
                validar_foto(SimpleUploadedFile("foto.jpg", bytes(datos)))
                estilo = Estilo(
                    nombre=nombre,
                    descripcion=descripcion,
                    procedencia=credito,
                    licencia=permiso,
                )
                with Image.open(BytesIO(datos)) as imagen:
                    extension = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[
                        imagen.format
                    ]
                estilo.foto.save(
                    uuid.uuid5(uuid.NAMESPACE_URL, fuente).hex + extension,
                    ContentFile(datos),
                    save=False,
                )
                try:
                    estilo.full_clean()
                    estilo.save()
                finally:
                    estilo.foto.close()
                creados += 1
            except (
                requests.RequestException,
                ValueError,
                KeyError,
                StopIteration,
                ValidationError,
            ) as exc:
                self.stderr.write(
                    f"No se cargó {nombre}: {type(exc).__name__}. Puedes registrarlo desde administración."
                )
        self.stdout.write(f"Estilos nuevos con fotografía y licencia: {creados}.")
