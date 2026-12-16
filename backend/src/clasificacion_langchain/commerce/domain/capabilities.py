"""Capacidades de un proveedor de tienda: el flujo de compra se adapta a ellas (sin if/else por proveedor)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any


@dataclass(frozen=True)
class ProviderCapabilities:
    supports_otp_auth: bool = False  # send_verification_code / verify_verification_code
    supports_payment_link: bool = False  # create_payment_link
    supports_shareable_cart: bool = False  # link de checkout compartible (carrito precargado)
    supports_order_status: bool = False  # get_order_status
    supports_documents: bool = False  # boleta / factura
    supports_whatsapp_send: bool = False  # envio proactivo por WhatsApp (recordatorios)
    supports_payment_options: bool = False  # elegir medio de pago en el chat (si no, lo resuelve el checkout del proveedor)
    supports_shipping_quote: bool = False  # cotizar despacho en el chat (si no, se calcula en el checkout del proveedor)

    def public(self) -> dict[str, bool]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, raw: Any) -> "ProviderCapabilities":
        names = {item.name for item in fields(cls)}
        if isinstance(raw, (list, tuple, set)):
            return cls(**{name: name in raw for name in names})
        if isinstance(raw, dict):
            return cls(**{name: bool(raw.get(name)) for name in names})
        return cls()


CAPABILITY_LABELS = {
    "supports_otp_auth": "Autenticación por código (OTP)",
    "supports_payment_link": "Link de pago",
    "supports_shareable_cart": "Carrito compartible (link de checkout)",
    "supports_order_status": "Estado de pedidos",
    "supports_documents": "Boleta / factura",
    "supports_whatsapp_send": "Envío por WhatsApp",
    "supports_payment_options": "Medios de pago en el chat",
    "supports_shipping_quote": "Cotización de despacho en el chat",
}
