from io import BytesIO
from xml.sax.saxutils import escape
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from usuarios.permisos import rol_requerido
from reservas.consultas import contexto_agenda
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


@never_cache
@rol_requerido("ADMIN")
@require_GET
def reservas_pdf(request):
    datos = contexto_agenda(request.user, request.GET)
    if not datos["filtros"].is_valid():
        return render(request, "reservas/gestion.html", datos, status=400)
    salida = BytesIO()
    doc = SimpleDocTemplate(
        salida,
        pagesize=landscape(A4),
        leftMargin=30,
        rightMargin=30,
        topMargin=30,
        bottomMargin=30,
        title="Third Cut, reporte de reservas",
        author="Third Cut",
    )
    estilo = getSampleStyleSheet()

    def parrafo(valor):
        return Paragraph(escape(str(valor)), estilo["BodyText"])

    contenido = [
        Paragraph("THIRD CUT", estilo["Title"]),
        Paragraph("Reporte de reservas", estilo["Heading1"]),
        parrafo(
            timezone.localtime().strftime("Emitido el %d/%m/%Y a las %H:%M (Panamá)")
        ),
        Spacer(1, 14),
    ]
    filtros = datos["filtros"].cleaned_data
    for campo in ("q", "cliente", "desde", "hasta", "estado", "barbero", "servicio", "finanzas"):
        if filtros.get(campo):
            valor = filtros[campo]
            if campo in ("estado", "finanzas"):
                valor = dict(datos["filtros"].fields[campo].choices).get(valor, valor)
            contenido.append(
                parrafo(
                    f"{datos['filtros'].fields[campo].label or campo}: {valor}"
                )
            )
    contenido.append(Spacer(1, 14))
    filas = [
        [
            parrafo(x)
            for x in ("Fecha", "Cliente", "Servicio", "Barbero", "Estado", "Total")
        ]
    ]
    total = 0
    for cita in datos["consulta"].iterator(chunk_size=100):
        total += 1
        filas.append(
            [
                parrafo(x)
                for x in (
                    timezone.localtime(cita.inicio).strftime("%d/%m/%Y %H:%M"),
                    cita.cliente_nombre or cita.cliente.username,
                    cita.servicio_nombre,
                    cita.barbero_nombre,
                    (
                        "Cancelación en proceso"
                        if cita.cancelacion_pendiente
                        else cita.get_estado_display()
                    ),
                    f"{cita.moneda} {cita.precio:.2f}",
                )
            ]
        )
    if not total:
        contenido.append(parrafo("No hay reservas para los filtros seleccionados."))
    else:
        tabla = Table(filas, repeatRows=1, colWidths=[100, 140, 160, 135, 160, 85])
        tabla.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D6A663")),
                    ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#C5C5CC")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ]
            )
        )
        contenido.extend(
            [tabla, Spacer(1, 12), parrafo(f"Reservas incluidas: {total}")]
        )
    doc.build(contenido)
    respuesta = HttpResponse(salida.getvalue(), content_type="application/pdf")
    respuesta["Content-Disposition"] = 'attachment; filename="reporte-reservas.pdf"'
    respuesta["X-Content-Type-Options"] = "nosniff"
    return respuesta
