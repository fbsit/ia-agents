"""Contrato de registro de un proveedor: especificacion, esquema de configuracion (la UI lo dibuja) y fabrica."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from clasificacion_langchain.commerce.domain.capabilities import ProviderCapabilities
from clasificacion_langchain.commerce.ports.provider import CommerceProvider

FIELD_TYPES = {"text", "url", "secret", "uuid", "number", "select", "json", "multiselect"}


@dataclass(frozen=True)
class ConfigField:
    name: str
    label: str
    type: str = "text"
    required: bool = False
    help: str = ""
    options: tuple[str, ...] = ()
    default: Any = None
    placeholder: str = ""

    @property
    def secret(self) -> bool:
        return self.type == "secret"

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data["options"] = list(self.options)
        data["secret"] = self.secret
        return data


@dataclass
class ProviderSettings:
    """Configuracion resuelta de una conexion de tienda (secretos ya descifrados; nunca sale por la API)."""

    base_url: str
    tenant_id: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)
    timeout_seconds: int = 12
    transport: Any = None  # httpx transport inyectable (pruebas)
    cart_refs: Any = None  # fase 23: CartRefStore (carrito del proveedor por sesion), lo inyecta la infraestructura
    company_id: str = ""
    sleep: Any = None  # espera entre reintentos (pruebas)

    def value(self, name: str, default: Any = None) -> Any:
        if name in self.secrets and self.secrets[name]:
            return self.secrets[name]
        value = self.config.get(name)
        return default if value in (None, "") else value


DEFAULT_BRAND = {"color": "#64748B", "icon": "pi-shopping-cart", "monogram": "?"}
# Flujo de compra sin proveedor (genérico heredado): se muestra con esta identidad y el aviso "Asigna una tienda".
NO_PROVIDER_BRAND = {"key": "", "label": "Sin proveedor", "color": "#F59E0B", "icon": "pi-exclamation-triangle", "monogram": "!"}


@dataclass(frozen=True)
class ProviderSpec:
    key: str
    label: str
    description: str
    fields: tuple[ConfigField, ...]
    factory: Callable[[ProviderSettings], CommerceProvider]
    capabilities: Callable[[ProviderSettings], ProviderCapabilities]
    supports_tool_test: bool = False
    docs: str = ""
    # Fase 23: guia de configuracion (pasos que la consola muestra en el formulario de la tienda).
    setup_guide: tuple[str, ...] = ()
    # Fase 23: flujo de compra propio del proveedor: {"name", "managed_by", "stage_names", "messages", "channel_behavior"}.
    # Si es None, el proveedor usa el "Flujo de compra" generico.
    workflow: dict[str, Any] | None = None
    # Fase 25: identidad visual del proveedor (la consola la usa en flujos, editor, nodos, comercio y tiendas):
    # {"color": "#RRGGBB", "icon": "pi-...", "monogram": "HX"}.
    brand: dict[str, str] | None = None

    def public(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "description": self.description, "docs": self.docs,
                "supports_tool_test": self.supports_tool_test, "fields": [item.public() for item in self.fields],
                "setup_guide": list(self.setup_guide), "has_workflow": self.workflow is not None,
                "brand": dict(self.brand or DEFAULT_BRAND)}

    def missing(self, base_url: str, config: dict[str, Any], secret_names: set[str]) -> list[str]:
        missing = []
        for item in self.fields:
            if not item.required:
                continue
            if item.name == "base_url":
                present = bool(base_url)
            elif item.secret:
                present = item.name in secret_names
            else:
                present = config.get(item.name) not in (None, "", [], {})
            if not present:
                missing.append(item.label)
        return missing
