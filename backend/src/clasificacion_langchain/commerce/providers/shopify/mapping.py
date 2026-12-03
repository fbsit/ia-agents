"""Consultas GraphQL de Shopify y traduccion a las formas canonicas del motor (data.items, payment_url, ...)."""

from __future__ import annotations

from typing import Any

PRODUCT_FIELDS = """
id title handle
featuredImage { url }
variants(first: 5) { nodes { id title sku availableForSale %s price { amount currencyCode } } }
"""

CART_FIELDS = """
id checkoutUrl
cost { totalAmount { amount currencyCode } }
lines(first: 100) { nodes { id quantity merchandise { ... on ProductVariant { id } } } }
"""


def products_query(in_context: str, with_inventory: bool) -> str:
    fields = PRODUCT_FIELDS % ("quantityAvailable" if with_inventory else "")
    return f"query Productos($q: String, $first: Int!){in_context} {{ products(first: $first, query: $q) {{ nodes {{ {fields} }} }} }}"


def money(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    amount = str(value.get("amount") or "")
    if amount.endswith(".0"):
        amount = amount[:-2]
    return amount


def product_items(nodes: list[dict[str, Any]], storefront_url: str, limit: int) -> list[dict[str, Any]]:
    """Un item canonico por variante (id/code = gid de la variante, que es lo que necesita el carrito)."""
    items: list[dict[str, Any]] = []
    for product in nodes:
        variants = ((product.get("variants") or {}).get("nodes") or [])
        for variant in variants:
            title = str(product.get("title") or "Producto")
            if variant.get("title") and variant["title"] != "Default Title":
                title = f"{title} - {variant['title']}"
            available = variant.get("quantityAvailable")
            items.append({
                "id": variant.get("id"), "code": variant.get("id"), "variant_id": variant.get("id"), "product_id": variant.get("id"),
                "shopify_product_id": product.get("id"),
                "sku": variant.get("sku") or "", "name": title, "price": money(variant.get("price")),
                "currency": (variant.get("price") or {}).get("currencyCode"),
                "available_units": available if available is not None else ("disponible" if variant.get("availableForSale") else "0"),
                "available": bool(variant.get("availableForSale")),
                "image_url": ((product.get("featuredImage") or {}).get("url")),
                "handle": product.get("handle"),
                "url": f"{storefront_url.rstrip('/')}/products/{product.get('handle')}" if storefront_url and product.get("handle") else None,
            })
            if len(items) >= limit:
                return items
    return items


def user_errors(payload: dict[str, Any]) -> str:
    errors = payload.get("userErrors") or []
    return "; ".join(str(error.get("message")) for error in errors if isinstance(error, dict))


def cart_lines(cart: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """merchandiseId -> {line_id, quantity}"""
    lines = {}
    for node in ((cart.get("lines") or {}).get("nodes") or []):
        merchandise = (node.get("merchandise") or {}).get("id")
        if merchandise:
            lines[merchandise] = {"line_id": node.get("id"), "quantity": int(node.get("quantity") or 0)}
    return lines


FULFILLMENT_LABELS = {
    "UNFULFILLED": "pendiente de despacho", "PARTIALLY_FULFILLED": "despachado parcialmente", "FULFILLED": "despachado",
    "IN_PROGRESS": "en preparación", "ON_HOLD": "en espera", "SCHEDULED": "programado", "RESTOCKED": "anulado",
    "PENDING_FULFILLMENT": "pendiente de despacho", "OPEN": "pendiente de despacho",
}
FINANCIAL_LABELS = {
    "PAID": "pagado", "PENDING": "pago pendiente", "AUTHORIZED": "pago autorizado", "PARTIALLY_PAID": "pagado parcialmente",
    "REFUNDED": "reembolsado", "PARTIALLY_REFUNDED": "reembolsado parcialmente", "VOIDED": "anulado", "EXPIRED": "pago vencido",
}


def order_view(order: dict[str, Any]) -> dict[str, Any]:
    tracking = []
    for fulfillment in order.get("fulfillments") or []:
        for info in fulfillment.get("trackingInfo") or []:
            tracking.append({"number": info.get("number"), "url": info.get("url"), "company": info.get("company")})
    total = ((order.get("totalPriceSet") or {}).get("shopMoney") or {})
    raw_fulfillment = str(order.get("displayFulfillmentStatus") or "")
    fulfillment = FULFILLMENT_LABELS.get(raw_fulfillment, raw_fulfillment.lower().replace("_", " "))
    raw_financial = str(order.get("displayFinancialStatus") or "")
    financial = FINANCIAL_LABELS.get(raw_financial, raw_financial.lower().replace("_", " "))
    # Sin despacho aun, lo relevante para el cliente es el pago; despues, el despacho.
    status = financial if raw_fulfillment in {"", "UNFULFILLED", "PENDING_FULFILLMENT", "OPEN"} and financial else fulfillment
    return {
        "order_reference": order.get("name"), "status": status, "fulfillment_status": fulfillment, "payment_status": financial,
        "created_at": order.get("createdAt"), "total": money(total), "currency": total.get("currencyCode"), "tracking": tracking,
    }
