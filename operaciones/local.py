from django.conf import settings
from reservas.paypal import PayPalError


def reembolso_local(cita, pago):
    """Adaptador exclusivo de registros locales, sin acceso a servicios externos."""
    if not settings.DEBUG or not cita.es_local or not pago.captura_para_operar:
        raise PayPalError("El pago requiere revisión antes de confirmar su devolución.")
    return "LOCAL-R" + pago.solicitud_reembolsar.hex, "COMPLETED"
