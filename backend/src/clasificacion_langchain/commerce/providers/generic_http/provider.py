"""
Proveedor generico HTTP: cada herramienta canonica (y create_checkout_link / send_whatsapp) se mapea a un
request REST configurable por tenant. Autenticacion: none | bearer | api_key (header) | basic.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx

from clasificacion_langchain.commerce.domain.capabilities import ProviderCapabilities
from clasificacion_langchain.commerce.domain.types import STRUCTURED_TOOL_NAMES
from clasificacion_langchain.commerce.ports.provider import ProviderError
from clasificacion_langchain.commerce.providers.base import ConfigField, ProviderSettings, ProviderSpec

from .mapping import MappingError, map_response, render_text, render_value, validate_tool_mapping

EXTRA_TOOLS = ("create_checkout_link", "send_whatsapp")
AUTH_TYPES = ("none", "bearer", "api_key", "basic")


def _tool_mappings(settings: ProviderSettings) -> dict[str, Any]:
    raw = settings.value("tool_mappings", {})
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except ValueError as exc:
            raise ProviderError(f"tool_mappings no es JSON valido: {exc}") from exc
    return raw if isinstance(raw, dict) else {}


def generic_capabilities(settings: ProviderSettings) -> ProviderCapabilities:
    declared = settings.value("capabilities", [])
    mapped = set(_tool_mappings(settings))
    caps = ProviderCapabilities.from_mapping(declared)
    # Una capacidad declarada sin la herramienta mapeada no cuenta.
    return ProviderCapabilities(
        supports_otp_auth=caps.supports_otp_auth and {"send_verification_code", "verify_verification_code"} <= mapped,
        supports_payment_link=caps.supports_payment_link and "create_payment_link" in mapped,
        supports_shareable_cart=caps.supports_shareable_cart and "create_checkout_link" in mapped,
        supports_order_status=caps.supports_order_status and "get_order_status" in mapped,
        supports_documents=caps.supports_documents,
        supports_whatsapp_send=caps.supports_whatsapp_send and "send_whatsapp" in mapped,
        supports_payment_options=caps.supports_payment_options and "get_payment_options" in mapped,
        supports_shipping_quote=caps.supports_shipping_quote and "get_shipping_options" in mapped,
    )


class GenericHttpProvider:
    provider_key = "generic_http"

    def __init__(self, settings: ProviderSettings) -> None:
        self.settings = settings
        self.base_url = settings.base_url.rstrip("/")
        self.tenant_id = settings.tenant_id or str(settings.value("store_id", "") or "")
        self.shop_domain = None
        self.storefront_url = str(settings.value("storefront_url", "") or "") or None
        self.mappings = _tool_mappings(settings)

    def capabilities(self) -> ProviderCapabilities:
        return generic_capabilities(self.settings)

    def _auth_headers(self) -> dict[str, str]:
        kind = str(self.settings.value("auth_type", "none") or "none")
        token = str(self.settings.value("auth_token", "") or "")
        if kind == "bearer" and token:
            return {"Authorization": f"Bearer {token}"}
        if kind == "api_key" and token:
            return {str(self.settings.value("api_key_header", "X-API-Key") or "X-API-Key"): token}
        if kind == "basic":
            user = str(self.settings.value("username", "") or "")
            password = str(self.settings.value("password", "") or "")
            return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}
        return {}

    def call(self, name: str, context: dict[str, Any]) -> dict[str, Any]:
        mapping = self.mappings.get(name)
        if not isinstance(mapping, dict):
            return {"ok": False, "error": "tool_not_mapped", "message": f"La herramienta {name} no esta configurada en esta tienda"}
        errors = validate_tool_mapping(name, mapping)
        if errors:
            raise ProviderError("; ".join(errors))
        context = {**context, "config": self.settings.config, "tenant_id": self.tenant_id}
        method = str(mapping.get("method", "GET")).upper()
        url = self.base_url + "/" + render_text(str(mapping["path"]), context, url=True).lstrip("/")
        headers = {"Accept": "application/json", **self._auth_headers(),
                   **{key: render_text(str(value), context) for key, value in (mapping.get("headers") or {}).items()}}
        body = render_value(mapping.get("body"), context) if mapping.get("body") is not None else None
        kwargs: dict[str, Any] = {"timeout": float(self.settings.value("timeout_seconds", self.settings.timeout_seconds) or 12)}
        if self.settings.transport is not None:
            kwargs["transport"] = self.settings.transport
        try:
            with httpx.Client(**kwargs) as client:
                response = client.request(method, url, headers=headers, json=body if method != "GET" else None)
        except httpx.HTTPError as exc:
            raise ProviderError(f"generic_http_unreachable:{type(exc).__name__}") from exc
        if response.status_code >= 400:
            raise ProviderError(f"generic_http_error:{response.status_code}:{response.text[:200]}")
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {"text": response.text[:2000]}
        try:
            mapped = map_response(mapping.get("response"), data)
        except MappingError as exc:
            raise ProviderError(str(exc)) from exc
        if isinstance(mapped, dict):
            mapped.setdefault("ok", True)
            mapped.setdefault("tool", name)  # forma canonica: {"ok", "tool", "data"}
        return mapped

    # ---------------------------------------------------------------- puerto
    def execute_canonical(self, *, tenant_id: str, tool: str, channel: str, user_id: str | None, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool not in STRUCTURED_TOOL_NAMES or not tool:
            return {"ok": False, "error": "unknown_tool", "message": f"Herramienta desconocida: {tool}"}
        return self.call(tool, {"arguments": arguments or {}, "user_id": user_id or "", "channel": channel})

    def contracts(self) -> dict[str, Any]:
        return {"provider": self.provider_key, "tools": sorted(name for name in self.mappings if name in STRUCTURED_TOOL_NAMES or name in EXTRA_TOOLS)}

    def create_shopping_list(self, **kwargs: Any) -> dict[str, Any]:
        kwargs.pop("tenant_id", None)
        if "create_checkout_link" not in self.mappings:
            raise ProviderError("Esta tienda no tiene configurado create_checkout_link")
        return self.call("create_checkout_link", {"arguments": kwargs})

    def send_whatsapp_message(self, *, tenant_id: str, to: str, message: str) -> dict[str, Any]:
        if "send_whatsapp" not in self.mappings:
            raise ProviderError("Esta tienda no tiene configurado send_whatsapp")
        return self.call("send_whatsapp", {"arguments": {"to": to, "message": message}})


EXAMPLE_MAPPINGS = {
    "get_product_availability": {
        "method": "GET", "path": "/products?q={{arguments.query}}&limit={{arguments.limit}}",
        "response": {"ok": "=true", "data.items": {"from": "items", "map": {"name": "title", "sku": "sku", "product_id": "id",
                                                                            "price": "price", "available_units": "inventory"}}},
    },
    "create_checkout_link": {
        "method": "POST", "path": "/carts", "body": {"items": "{{arguments.items}}", "ref": "{{arguments.external_ref}}"},
        "response": {"public_url": "checkout_url"},
    },
}

SPEC = ProviderSpec(
    key="generic_http",
    label="API genérica (REST)",
    description="Cualquier tienda con API REST: cada herramienta canonica se mapea a un request (metodo, ruta, headers, body y respuesta).",
    fields=(
        ConfigField("base_url", "URL base de la API", "url", True, placeholder="https://api.mitienda.cl/v1"),
        ConfigField("auth_type", "Autenticación", "select", True, options=AUTH_TYPES, default="bearer"),
        ConfigField("auth_token", "Token / API key", "secret", False, "Bearer o valor del header de API key"),
        ConfigField("api_key_header", "Header de la API key", "text", False, default="X-API-Key"),
        ConfigField("username", "Usuario (basic)", "text", False),
        ConfigField("password", "Contraseña (basic)", "secret", False),
        ConfigField("store_id", "Id de la tienda (opcional)", "text", False, "Disponible como {{tenant_id}} en las plantillas"),
        ConfigField("storefront_url", "URL del storefront", "url", False),
        ConfigField("capabilities", "Capacidades", "multiselect", False,
                    options=("supports_otp_auth", "supports_payment_link", "supports_shareable_cart", "supports_order_status",
                             "supports_documents", "supports_whatsapp_send", "supports_payment_options", "supports_shipping_quote")),
        ConfigField("tool_mappings", "Mapeo de herramientas (JSON)", "json", True,
                    "Por herramienta: {method, path, headers, body, response}. Plantillas {{arguments.x}}; respuesta con rutas punteadas.",
                    default=EXAMPLE_MAPPINGS),
        ConfigField("timeout_seconds", "Timeout (s)", "number", False, default=12),
    ),
    factory=GenericHttpProvider,
    capabilities=generic_capabilities,
    supports_tool_test=True,
    docs="Herramientas: " + ", ".join(name for name in STRUCTURED_TOOL_NAMES if name) + ", create_checkout_link, send_whatsapp",
    # Fase 25: flujo de compra propio (mismas etapas que el generico; las capacidades se aplican en ejecucion).
    workflow={"name": "Flujo de compra · API genérica", "apply_capabilities": False},
    brand={"color": "#06B6D4", "icon": "pi-server", "monogram": "API"},
)
