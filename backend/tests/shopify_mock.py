"""Tienda Shopify simulada (GraphQL Storefront + Admin) para pruebas: httpx.MockTransport con estado."""

from __future__ import annotations

import json
from typing import Any

import httpx

CATALOG = [
    {"id": "gid://shopify/Product/1", "title": "Cafe de grano 1kg", "handle": "cafe-grano", "image": "https://cdn.test/cafe.png",
     "variants": [{"id": "gid://shopify/ProductVariant/11", "title": "Default Title", "sku": "CAF-1", "price": "12990.0", "qty": 8}]},
    {"id": "gid://shopify/Product/2", "title": "Taza de ceramica", "handle": "taza", "image": None,
     "variants": [{"id": "gid://shopify/ProductVariant/21", "title": "Blanca", "sku": "TAZ-B", "price": "5990.0", "qty": 3},
                  {"id": "gid://shopify/ProductVariant/22", "title": "Negra", "sku": "TAZ-N", "price": "5990.0", "qty": 0}]},
]
PRICES = {variant["id"]: float(variant["price"]) for product in CATALOG for variant in product["variants"]}


class MockShopify:
    def __init__(self, *, domain: str = "mi-tienda.myshopify.com", throttle_first: int = 0, status_code: int = 200,
                 deny_inventory: bool = False, currency: str = "CLP") -> None:
        self.domain = domain
        self.requests: list[dict[str, Any]] = []
        self.carts: dict[str, dict[str, Any]] = {}
        self.drafts: list[dict[str, Any]] = []
        self.throttle_first = throttle_first
        self.status_code = status_code
        self.deny_inventory = deny_inventory
        self.currency = currency
        self.orders = [{"name": "#1001", "email": "ana@cliente.test", "displayFinancialStatus": "PAID", "displayFulfillmentStatus": "UNFULFILLED",
                        "createdAt": "2026-11-20T10:00:00Z", "totalPriceSet": {"shopMoney": {"amount": "25980.0", "currencyCode": currency}},
                        "fulfillments": []}]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    # ---------------------------------------------------------------- utiles
    def _money(self, amount: float) -> dict[str, str]:
        return {"amount": f"{amount:.1f}", "currencyCode": self.currency}

    def _cart_view(self, cart_id: str) -> dict[str, Any]:
        cart = self.carts[cart_id]
        total = sum(PRICES.get(line["merchandise"], 0) * line["quantity"] for line in cart["lines"])
        return {"id": cart_id, "checkoutUrl": f"https://{self.domain}/cart/c/{cart_id.rsplit('/', 1)[-1]}?key=k",
                "cost": {"totalAmount": self._money(total)},
                "lines": {"nodes": [{"id": line["id"], "quantity": line["quantity"], "merchandise": {"id": line["merchandise"]}} for line in cart["lines"]]}}

    def _new_line(self, cart: dict[str, Any], merchandise: str, quantity: int) -> None:
        cart["seq"] += 1
        cart["lines"].append({"id": f"gid://shopify/CartLine/{cart['seq']}", "merchandise": merchandise, "quantity": quantity})

    def _bad_variant(self, lines: list[dict[str, Any]]) -> dict[str, Any] | None:
        for line in lines:
            if line["merchandiseId"] not in PRICES:
                return {"cart": None, "userErrors": [{"field": ["lines"], "message": "La variante no existe"}]}
        return None

    def _products(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        term = str(variables.get("q") or "").lower()
        nodes = []
        for product in CATALOG:
            if term and term not in product["title"].lower() and not any(term in v["sku"].lower() for v in product["variants"]):
                continue
            variants = []
            for variant in product["variants"]:
                item = {"id": variant["id"], "title": variant["title"], "sku": variant["sku"], "availableForSale": variant["qty"] > 0,
                        "price": {"amount": variant["price"], "currencyCode": self.currency}}
                if "quantityAvailable" in query:
                    item["quantityAvailable"] = variant["qty"]
                variants.append(item)
            nodes.append({"id": product["id"], "title": product["title"], "handle": product["handle"],
                          "featuredImage": {"url": product["image"]} if product["image"] else None, "variants": {"nodes": variants}})
        return {"products": {"nodes": nodes[: int(variables.get("first") or 5)]}}

    # --------------------------------------------------------------- handler
    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        query, variables = body.get("query") or "", body.get("variables") or {}
        admin = "/admin/api/" in request.url.path
        self.requests.append({"path": request.url.path, "headers": dict(request.headers), "query": query, "variables": variables, "admin": admin})
        if self.status_code != 200:
            return httpx.Response(self.status_code, json={"errors": "Unauthorized"})
        if self.throttle_first > 0:
            self.throttle_first -= 1
            return httpx.Response(200, json={"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}],
                                             "extensions": {"cost": {"requestedQueryCost": 10, "throttleStatus": {
                                                 "maximumAvailable": 1000, "currentlyAvailable": 2, "restoreRate": 50}}}})
        if self.deny_inventory and "quantityAvailable" in query:
            return httpx.Response(200, json={"errors": [{"message": "Access denied for quantityAvailable field.",
                                                         "extensions": {"code": "ACCESS_DENIED"}}]})
        return httpx.Response(200, json={"data": self._dispatch(query, variables)})

    def _dispatch(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if "shop {" in query:
            return {"shop": {"name": "Mi Tienda Demo", "primaryDomain": {"url": f"https://{self.domain}"}}}
        if "products(" in query:
            return self._products(query, variables)
        if "cartCreate" in query:
            lines = variables["input"].get("lines") or []
            bad = self._bad_variant(lines)
            if bad:
                return {"cartCreate": bad}
            cart_id = f"gid://shopify/Cart/c{len(self.carts) + 1}"
            self.carts[cart_id] = {"lines": [], "seq": 0, "attributes": variables["input"].get("attributes") or [],
                                   "note": variables["input"].get("note")}
            for line in lines:
                self._new_line(self.carts[cart_id], line["merchandiseId"], int(line["quantity"]))
            return {"cartCreate": {"cart": self._cart_view(cart_id), "userErrors": []}}
        if "cartLinesAdd" in query:
            cart = self.carts[variables["cartId"]]
            for line in variables["lines"]:
                self._new_line(cart, line["merchandiseId"], int(line["quantity"]))
            return {"cartLinesAdd": {"cart": self._cart_view(variables["cartId"]), "userErrors": []}}
        if "cartLinesUpdate" in query:
            cart = self.carts[variables["cartId"]]
            for update in variables["lines"]:
                for line in cart["lines"]:
                    if line["id"] == update["id"]:
                        line["quantity"] = int(update["quantity"])
            return {"cartLinesUpdate": {"cart": self._cart_view(variables["cartId"]), "userErrors": []}}
        if "cartLinesRemove" in query:
            cart = self.carts[variables["cartId"]]
            cart["lines"] = [line for line in cart["lines"] if line["id"] not in variables["lineIds"]]
            return {"cartLinesRemove": {"cart": self._cart_view(variables["cartId"]), "userErrors": []}}
        if "cartBuyerIdentityUpdate" in query:
            return {"cartBuyerIdentityUpdate": {"cart": {"deliveryGroups": {"nodes": [{"deliveryOptions": [
                {"handle": "std", "title": "Envio estandar", "estimatedCost": self._money(3990)},
                {"handle": "exp", "title": "Envio express", "estimatedCost": self._money(6990)}]}]}}, "userErrors": []}}
        if "cart(id" in query:
            cart_id = variables["id"]
            return {"cart": self._cart_view(cart_id) if cart_id in self.carts else None}
        if "draftOrderCreate" in query:
            items = variables["input"]["lineItems"]
            number = 1 + len(self.drafts)
            total = sum(PRICES.get(item["variantId"], 0) * item["quantity"] for item in items)
            draft = {"id": f"gid://shopify/DraftOrder/{number}", "name": f"#D{number}",
                     "invoiceUrl": f"https://{self.domain}/1/invoices/inv{number}", "totalPriceSet": {"shopMoney": self._money(total)}}
            self.drafts.append({**draft, "input": variables["input"]})
            return {"draftOrderCreate": {"draftOrder": draft, "userErrors": []}}
        if "orders(" in query:
            name = str(variables.get("q") or "").replace("name:", "")
            return {"orders": {"nodes": [order for order in self.orders if order["name"] == name][:1]}}
        return {}
