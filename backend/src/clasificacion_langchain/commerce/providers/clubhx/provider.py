"""Adaptador ClubHx -> CommerceProvider. Reutiliza el cliente y el fijado de tenant originales (mismo comportamiento)."""

from __future__ import annotations

from typing import Any

from clasificacion_langchain.commerce.domain.capabilities import ProviderCapabilities
from clasificacion_langchain.commerce.providers.base import ConfigField, ProviderSettings, ProviderSpec

from .client import ClubHxToolsClient
from .tenant_config import TenantScopedClubHxClient

CLUBHX_CAPABILITIES = ProviderCapabilities(
    supports_otp_auth=True, supports_payment_link=True, supports_shareable_cart=True, supports_order_status=True,
    supports_documents=True, supports_whatsapp_send=True, supports_payment_options=True, supports_shipping_quote=True,
)


class ClubHxProvider(TenantScopedClubHxClient):
    provider_key = "clubhx"

    def capabilities(self) -> ProviderCapabilities:
        return CLUBHX_CAPABILITIES

    def send_whatsapp_message(self, *, tenant_id: str, to: str, message: str) -> dict[str, Any]:
        return self._inner.send_whatsapp_message(tenant_id=self.tenant_id, to=to, message=message)


def build_clubhx(settings: ProviderSettings) -> ClubHxProvider:
    inner = ClubHxToolsClient(
        base_url=settings.base_url,
        service_token=str(settings.value("service_token", "")),
        shop_domain=str(settings.value("shop_domain", "") or "") or None,
        timeout_seconds=int(settings.value("timeout_seconds", settings.timeout_seconds) or 12),
        shopping_list_service_token=str(settings.value("shopping_list_service_token", "") or "") or None,
    )
    return ClubHxProvider(inner=inner, tenant_id=str(settings.value("tenant_id", "") or settings.tenant_id),
                          storefront_url=str(settings.value("storefront_url", "") or "") or None)


SPEC = ProviderSpec(
    key="clubhx",
    label="ClubHx",
    description="Tienda ClubHx (whsflow): herramientas canonicas, OTP, links de pago, carrito compartible y WhatsApp.",
    fields=(
        ConfigField("base_url", "URL de la API", "url", True, "Ej.: https://api.clubhx.com/api/v1", placeholder="https://.../api/v1"),
        ConfigField("service_token", "Token de servicio (tools de IA)", "secret", True, "Header X-Club-Service-Token"),
        ConfigField("shopping_list_service_token", "Token de listas de compra", "secret", False, "Scope shopping_lists:write (si falta, se usa el token de servicio)"),
        ConfigField("tenant_id", "Tenant ID (UUID de whsflow)", "uuid", True, "ClubHx rechaza otro formato"),
        ConfigField("shop_domain", "Dominio de la tienda", "text", True, "Header X-Shop-Domain, ej. mi-tienda.up.railway.app"),
        ConfigField("storefront_url", "URL del storefront", "url", False, "Para armar el link del carrito si la API no devuelve public_url"),
        ConfigField("timeout_seconds", "Timeout (s)", "number", False, default=12),
    ),
    factory=build_clubhx,
    capabilities=lambda settings: CLUBHX_CAPABILITIES,
    supports_tool_test=True,
    docs="POST /api/v1/ai/tools/execute-canonical, /api/v1/shopping-lists, /api/v1/whatsapp/send",
    # Fase 25: flujo de compra propio (mismas etapas que el generico; las capacidades se aplican en ejecucion).
    workflow={"name": "Flujo de compra · ClubHx", "managed_by": "ClubHx", "apply_capabilities": False},
    brand={"color": "#8B5CF6", "icon": "pi-shopping-bag", "monogram": "HX"},
)


def build_legacy(company_id: str | None, agent: Any | None = None) -> ClubHxProvider | None:
    """Compatibilidad: sin conexion de tienda, CLUBHX_* (env) + campos clubhx_* del agente, exactamente como antes."""
    import os

    from .tenant_config import resolve_commerce_tenant

    base_url = os.getenv("CLUBHX_API_BASE_URL", "").strip()
    service_token = os.getenv("CLUBHX_SERVICE_TOKEN", "").strip()
    if not base_url or not service_token:
        return None
    config = resolve_commerce_tenant(company_id, agent=agent)
    if config is None:
        return None
    settings = ProviderSettings(
        base_url=base_url, tenant_id=config.tenant_id,
        config={"tenant_id": config.tenant_id, "shop_domain": config.shop_domain or "", "storefront_url": config.storefront_url or "",
                "timeout_seconds": int(os.getenv("CLUBHX_TOOLS_TIMEOUT_SECONDS", "12") or "12")},
        secrets={"service_token": service_token, "shopping_list_service_token": os.getenv("CLUBHX_SHOPPING_LIST_SERVICE_TOKEN", "").strip()},
    )
    return build_clubhx(settings)
