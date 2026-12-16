"""
Puerto principal: CommerceProvider. Es exactamente la interfaz que el motor del checkout ya usaba
con ClubHx (execute_canonical / contracts / create_shopping_list / send_whatsapp_message), mas
capacidades. Cualquier proveedor (ClubHx, API generica, Shopify...) la implementa.

Herramientas canonicas (domain.types.STRUCTURED_TOOL_NAMES): get_product_availability,
get_order_status, get_shipping_options, get_payment_options, create_payment_link, create_order,
create_order_draft, send_verification_code, verify_verification_code. Respuesta: dict con "ok" y
"data" (forma documentada en commerce/README.md).
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from clasificacion_langchain.commerce.domain.capabilities import ProviderCapabilities


@runtime_checkable
class CommerceProvider(Protocol):
    provider_key: str
    tenant_id: str

    def capabilities(self) -> ProviderCapabilities: ...

    def execute_canonical(self, *, tenant_id: str, tool: str, channel: str, user_id: str | None, arguments: dict[str, Any]) -> dict[str, Any]: ...

    def contracts(self) -> dict[str, Any]: ...

    def create_shopping_list(self, **kwargs: Any) -> dict[str, Any]: ...

    def send_whatsapp_message(self, *, tenant_id: str, to: str, message: str) -> dict[str, Any]: ...


class ProviderError(RuntimeError):
    """Error del proveedor con mensaje legible (sin secretos)."""
