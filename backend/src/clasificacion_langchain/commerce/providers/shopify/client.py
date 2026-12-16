"""
Cliente GraphQL de Shopify (httpx). Storefront API: https://{shop}/api/{version}/graphql.json con
Shopify-Storefront-Private-Token (o X-Shopify-Storefront-Access-Token si el token es publico).
Admin API: https://{shop}/admin/api/{version}/graphql.json con X-Shopify-Access-Token.

Errores legibles en espanol; THROTTLED se reintenta con espera segun extensions.cost (max 3 intentos).
"""

from __future__ import annotations

import time
from typing import Any, Callable

import httpx

from clasificacion_langchain.commerce.ports.provider import ProviderError

MAX_ATTEMPTS = 3


class ShopifyError(ProviderError):
    def __init__(self, message: str, code: str = "shopify_error") -> None:
        super().__init__(message)
        self.code = code


def _throttle_wait(payload: dict[str, Any], attempt: int) -> float:
    cost = ((payload.get("extensions") or {}).get("cost") or {})
    status = cost.get("throttleStatus") or {}
    try:
        missing = float(cost.get("requestedQueryCost") or 0) - float(status.get("currentlyAvailable") or 0)
        rate = float(status.get("restoreRate") or 50)
        wait = max(missing / rate, 0.0) if rate else 1.0
    except (TypeError, ValueError):
        wait = 0.0
    return min(max(wait, 0.5 * attempt), 2.0)


class ShopifyClient:
    def __init__(self, *, shop_domain: str, api_version: str, storefront_token: str, token_type: str = "private",
                 admin_token: str = "", country: str = "", language: str = "", timeout: float = 12.0,
                 transport: Any = None, sleep: Callable[[float], None] | None = None) -> None:
        self.shop_domain = shop_domain
        self.api_version = api_version
        self.storefront_token = storefront_token
        self.token_type = token_type
        self.admin_token = admin_token
        self.country = country.upper()
        self.language = language.upper()
        self.timeout = timeout
        self.transport = transport
        self.sleep = sleep or time.sleep

    def _client(self) -> httpx.Client:
        kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.Client(**kwargs)

    def _post(self, url: str, headers: dict[str, str], query: str, variables: dict[str, Any], api: str) -> dict[str, Any]:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                with self._client() as client:
                    response = client.post(url, headers={"Content-Type": "application/json", **headers}, json={"query": query, "variables": variables})
            except httpx.HTTPError as exc:
                raise ShopifyError(f"No se pudo conectar con Shopify ({type(exc).__name__})", "unreachable") from exc
            if response.status_code == 429 and attempt < MAX_ATTEMPTS:
                self.sleep(min(float(response.headers.get("Retry-After") or 1), 2.0))
                continue
            if response.status_code in {401, 403}:
                raise ShopifyError(f"Shopify rechazó el token de {api} ({response.status_code}): revisa el token y los permisos de la app", "auth")
            if response.status_code == 402:
                raise ShopifyError("La tienda de Shopify está congelada o sin plan activo (402)", "payment_required")
            if response.status_code == 404:
                raise ShopifyError(f"No se encontró la API de {api}: revisa el dominio .myshopify.com y la versión de API", "not_found")
            if response.status_code >= 400:
                raise ShopifyError(f"Shopify respondió {response.status_code}: {response.text[:200]}", "http")
            payload = response.json()
            errors = payload.get("errors") or []
            if isinstance(errors, dict):
                errors = [{"message": str(errors)}]
            codes = {str((error.get("extensions") or {}).get("code") or "") for error in errors if isinstance(error, dict)}
            if "THROTTLED" in codes and attempt < MAX_ATTEMPTS:
                self.sleep(_throttle_wait(payload, attempt))
                continue
            if "THROTTLED" in codes:
                raise ShopifyError("Shopify limitó las consultas (THROTTLED): intenta de nuevo en unos segundos", "throttled")
            if "ACCESS_DENIED" in codes:
                raise ShopifyError(f"La app de Shopify no tiene el permiso necesario ({api}): {errors[0].get('message', '')[:160]}", "access_denied")
            if errors:
                raise ShopifyError("Error de Shopify: " + "; ".join(str(error.get("message")) for error in errors if isinstance(error, dict))[:300], "graphql")
            return payload.get("data") or {}
        raise ShopifyError("Shopify no respondió después de varios intentos", "throttled")

    def storefront(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        header = "Shopify-Storefront-Private-Token" if self.token_type != "public" else "X-Shopify-Storefront-Access-Token"
        return self._post(f"https://{self.shop_domain}/api/{self.api_version}/graphql.json", {header: self.storefront_token},
                          query, variables or {}, "Storefront")

    def admin(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.admin_token:
            raise ShopifyError("Falta el token de Admin API de Shopify para esta acción", "admin_required")
        return self._post(f"https://{self.shop_domain}/admin/api/{self.api_version}/graphql.json", {"X-Shopify-Access-Token": self.admin_token},
                          query, variables or {}, "Admin")

    def in_context(self) -> str:
        parts = []
        if self.country:
            parts.append(f"country: {self.country}")
        if self.language:
            parts.append(f"language: {self.language}")
        return f" @inContext({', '.join(parts)})" if parts else ""
