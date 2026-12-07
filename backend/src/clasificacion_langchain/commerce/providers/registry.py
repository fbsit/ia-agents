"""
Registro de proveedores de tienda. Descubre cada subpaquete de providers/ (sin "_" inicial) que exponga
SPEC en su modulo provider.py. Es el UNICO lugar que conoce proveedores por clave: el motor y la API
piden un proveedor por su clave al registro.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from typing import Any

from clasificacion_langchain.commerce.ports.provider import CommerceProvider

from .base import ProviderSettings, ProviderSpec

logger = logging.getLogger(__name__)
_REGISTRY: dict[str, ProviderSpec] = {}
_DISCOVERED = False


def register(spec: ProviderSpec) -> ProviderSpec:
    _REGISTRY[spec.key] = spec
    return spec


def _discover() -> None:
    global _DISCOVERED
    if _DISCOVERED:
        return
    _DISCOVERED = True
    package = importlib.import_module(__package__)
    for info in pkgutil.iter_modules(package.__path__):
        if not info.ispkg or info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__package__}.{info.name}.provider")
        except Exception as exc:  # noqa: BLE001 - un proveedor roto no tumba a los demas
            logger.warning("commerce_provider_discovery_failed provider=%s detail=%s", info.name, exc)
            continue
        spec = getattr(module, "SPEC", None)
        if isinstance(spec, ProviderSpec):
            register(spec)


def all_specs() -> list[ProviderSpec]:
    _discover()
    return sorted(_REGISTRY.values(), key=lambda spec: spec.label)


def get_spec(key: str) -> ProviderSpec:
    _discover()
    spec = _REGISTRY.get(key)
    if spec is None:
        raise KeyError(f"Proveedor de tienda desconocido: {key}")
    return spec


def build(key: str, settings: ProviderSettings) -> CommerceProvider:
    return get_spec(key).factory(settings)


def probe(provider: Any) -> dict[str, Any]:
    """Prueba barata y de solo lectura: buscar un producto."""
    result = provider.execute_canonical(tenant_id=getattr(provider, "tenant_id", ""), tool="get_product_availability", channel="web",
                                        user_id=None, arguments={"query": "a", "limit": 1})
    return result if isinstance(result, dict) else {"ok": False, "raw": result}
