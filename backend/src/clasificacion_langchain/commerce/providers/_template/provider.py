"""Esqueleto de proveedor (no se registra: la carpeta empieza con "_"). Ver README.md."""

from __future__ import annotations

from typing import Any

from clasificacion_langchain.commerce.domain.capabilities import ProviderCapabilities
from clasificacion_langchain.commerce.ports.provider import ProviderError
from clasificacion_langchain.commerce.providers.base import ConfigField, ProviderSettings, ProviderSpec


class TemplateProvider:
    provider_key = "mi_proveedor"

    def __init__(self, settings: ProviderSettings) -> None:
        self.settings = settings
        self.tenant_id = settings.tenant_id

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities()

    def execute_canonical(self, *, tenant_id: str, tool: str, channel: str, user_id: str | None, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "error": "not_implemented", "message": f"{tool} no implementada"}

    def contracts(self) -> dict[str, Any]:
        return {"provider": self.provider_key, "tools": []}

    def create_shopping_list(self, **kwargs: Any) -> dict[str, Any]:
        raise ProviderError("No soportado")

    def send_whatsapp_message(self, *, tenant_id: str, to: str, message: str) -> dict[str, Any]:
        raise ProviderError("No soportado")


SPEC = ProviderSpec(
    key="mi_proveedor", label="Mi proveedor", description="Describe la tienda",
    fields=(ConfigField("base_url", "URL de la API", "url", True), ConfigField("api_token", "Token", "secret", True)),
    factory=TemplateProvider, capabilities=lambda settings: ProviderCapabilities(),
)
