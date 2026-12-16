"""
Proveedor Shopify (fase 23, fase 1): Storefront API para catalogo, carrito y link de checkout; Admin API
opcional para borradores de pedido (link de pago por factura) y estado de pedidos. Lo que Shopify resuelve
en su propio checkout (identificacion del cliente, medio de pago, despacho, documento) no se pide en el chat.
"""

from __future__ import annotations

import re
from typing import Any

from clasificacion_langchain.commerce.domain.capabilities import ProviderCapabilities
from clasificacion_langchain.commerce.providers.base import ConfigField, ProviderSettings, ProviderSpec

from .client import ShopifyClient, ShopifyError
from .mapping import CART_FIELDS, cart_lines, money, order_view, product_items, products_query, user_errors

DEFAULT_API_VERSION = "2026-10"
DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$")
NOT_SUPPORTED = {
    "get_payment_options": "El medio de pago se elige en el checkout de Shopify.",
    "send_verification_code": "La identificación del cliente la hace el checkout de Shopify.",
    "verify_verification_code": "La identificación del cliente la hace el checkout de Shopify.",
    "create_order": "Shopify crea el pedido cuando el cliente paga en su checkout.",
}


def normalize_domain(value: str) -> str:
    domain = re.sub(r"^https?://", "", str(value or "").strip().lower()).strip("/")
    return domain


def shopify_capabilities(settings: ProviderSettings) -> ProviderCapabilities:
    admin = bool(settings.value("admin_token", ""))
    return ProviderCapabilities(
        supports_otp_auth=False, supports_payment_link=True, supports_shareable_cart=True, supports_order_status=admin,
        supports_documents=False, supports_whatsapp_send=False, supports_payment_options=False,
        supports_shipping_quote=bool(settings.value("shipping_quote", False) in (True, "true", "1", "si")),
    )


def _variant_id(item: dict[str, Any]) -> str:
    for key in ("code", "variant_id", "product_id", "id"):
        value = str(item.get(key) or "")
        if value.startswith("gid://shopify/ProductVariant/"):
            return value
    return ""


class ShopifyProvider:
    provider_key = "shopify"

    def __init__(self, settings: ProviderSettings) -> None:
        self.settings = settings
        self.shop_domain = normalize_domain(settings.value("shop_domain", ""))
        self.tenant_id = self.shop_domain
        self.base_url = f"https://{self.shop_domain}"
        self.storefront_url = str(settings.value("storefront_url", "") or "") or None
        self.cart_refs = settings.cart_refs
        self.company_id = settings.company_id
        self.client = ShopifyClient(
            shop_domain=self.shop_domain, api_version=str(settings.value("api_version", DEFAULT_API_VERSION) or DEFAULT_API_VERSION),
            storefront_token=str(settings.value("storefront_token", "") or ""), token_type=str(settings.value("token_type", "private") or "private"),
            admin_token=str(settings.value("admin_token", "") or ""), country=str(settings.value("country", "") or ""),
            language=str(settings.value("language", "") or ""), timeout=float(settings.value("timeout_seconds", settings.timeout_seconds) or 12),
            transport=settings.transport, sleep=settings.sleep,
        )

    def capabilities(self) -> ProviderCapabilities:
        return shopify_capabilities(self.settings)

    # ---------------------------------------------------------------- utiles
    @staticmethod
    def _ok(tool: str, data: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "tool": tool, "data": data}

    @staticmethod
    def _fail(tool: str, error: str, message: str) -> dict[str, Any]:
        return {"ok": False, "tool": tool, "error": error, "message": message, "data": {}}

    def describe(self) -> dict[str, Any]:
        data = self.client.storefront("query { shop { name primaryDomain { url } } }")
        shop = data.get("shop") or {}
        return {"name": shop.get("name"), "url": (shop.get("primaryDomain") or {}).get("url")}

    def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        variables = {"q": query if len(str(query or "").strip()) > 1 else None, "first": max(1, min(int(limit or 5), 20))}
        try:
            data = self.client.storefront(products_query(self.client.in_context(), True), variables)
        except ShopifyError as exc:
            if exc.code != "access_denied" and "quantityAvailable" not in str(exc):
                raise
            # Sin el permiso de inventario: se consulta solo disponibilidad (availableForSale).
            data = self.client.storefront(products_query(self.client.in_context(), False), variables)
        nodes = ((data.get("products") or {}).get("nodes") or [])
        return product_items(nodes, self.storefront_url or "", max(1, int(limit or 5)))

    # ---------------------------------------------------------------- carrito
    def _session_ref(self, kwargs: dict[str, Any]) -> str:
        return str(kwargs.get("external_ref") or kwargs.get("session_id") or "")

    def _cart_ref(self, session_ref: str) -> str | None:
        if self.cart_refs is None or not session_ref:
            return None
        return self.cart_refs.get(company_id=self.company_id, provider_key=self.provider_key, session_ref=session_ref)

    def _fetch_cart(self, cart_id: str) -> dict[str, Any] | None:
        data = self.client.storefront(f"query Carrito($id: ID!){self.client.in_context()} {{ cart(id: $id) {{ {CART_FIELDS} }} }}", {"id": cart_id})
        return data.get("cart")

    def _mutate(self, name: str, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        data = self.client.storefront(query, variables).get(name) or {}
        errors = user_errors(data)
        if errors:
            raise ShopifyError(f"Shopify rechazó el carrito: {errors}", "user_errors")
        return data.get("cart") or {}

    def sync_cart(self, lines: list[dict[str, Any]], session_ref: str, attributes: dict[str, str] | None = None, note: str | None = None) -> dict[str, Any]:
        """Crea el carrito o lo deja igual a `lines` (agrega, actualiza cantidades y quita) conservando su referencia por sesion."""
        wanted = {line["merchandiseId"]: int(line["quantity"]) for line in lines}
        cart_id = self._cart_ref(session_ref)
        cart = self._fetch_cart(cart_id) if cart_id else None
        if not cart:
            input_: dict[str, Any] = {"lines": [{"merchandiseId": key, "quantity": qty} for key, qty in wanted.items()]}
            if attributes:
                input_["attributes"] = [{"key": key, "value": value} for key, value in attributes.items()]
            if note:
                input_["note"] = note
            cart = self._mutate("cartCreate", f"mutation Crear($input: CartInput){self.client.in_context()} {{ cartCreate(input: $input) {{ cart {{ {CART_FIELDS} }} userErrors {{ field message }} }} }}",
                                {"input": input_})
        else:
            current = cart_lines(cart)
            remove = [info["line_id"] for key, info in current.items() if key not in wanted]
            update = [{"id": current[key]["line_id"], "quantity": qty} for key, qty in wanted.items() if key in current and current[key]["quantity"] != qty]
            add = [{"merchandiseId": key, "quantity": qty} for key, qty in wanted.items() if key not in current]
            if remove:
                cart = self._mutate("cartLinesRemove", f"mutation Quitar($cartId: ID!, $lineIds: [ID!]!) {{ cartLinesRemove(cartId: $cartId, lineIds: $lineIds) {{ cart {{ {CART_FIELDS} }} userErrors {{ field message }} }} }}",
                                    {"cartId": cart_id, "lineIds": remove})
            if update:
                cart = self._mutate("cartLinesUpdate", f"mutation Cambiar($cartId: ID!, $lines: [CartLineUpdateInput!]!) {{ cartLinesUpdate(cartId: $cartId, lines: $lines) {{ cart {{ {CART_FIELDS} }} userErrors {{ field message }} }} }}",
                                    {"cartId": cart_id, "lines": update})
            if add:
                cart = self._mutate("cartLinesAdd", f"mutation Agregar($cartId: ID!, $lines: [CartLineInput!]!) {{ cartLinesAdd(cartId: $cartId, lines: $lines) {{ cart {{ {CART_FIELDS} }} userErrors {{ field message }} }} }}",
                                    {"cartId": cart_id, "lines": add})
        if self.cart_refs is not None and session_ref and cart.get("id"):
            self.cart_refs.put(company_id=self.company_id, provider_key=self.provider_key, session_ref=session_ref, cart_ref=cart["id"])
        return cart

    def _lines_from_items(self, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        lines, unmatched = [], 0
        for item in items or []:
            if not isinstance(item, dict):
                continue
            quantity = max(1, int(item.get("quantity") or 1))
            variant = _variant_id(item)
            if not variant:
                found = self.search(str(item.get("query") or item.get("name") or item.get("code") or ""), 1)
                variant = str(found[0]["id"]) if found else ""
            if variant:
                lines.append({"merchandiseId": variant, "quantity": quantity})
            else:
                unmatched += 1
        return lines, unmatched

    # ---------------------------------------------------------------- puerto
    def execute_canonical(self, *, tenant_id: str, tool: str, channel: str, user_id: str | None, arguments: dict[str, Any]) -> dict[str, Any]:
        arguments = arguments or {}
        if tool in NOT_SUPPORTED:
            return self._fail(tool, "not_supported", NOT_SUPPORTED[tool])
        try:
            if tool == "get_product_availability":
                return self._ok(tool, {"items": self.search(str(arguments.get("query") or ""), int(arguments.get("limit") or 5))})
            if tool == "create_payment_link":
                session_ref = self._session_ref(arguments) or str(user_id or "")
                items = arguments.get("items") or arguments.get("products") or []
                if items:
                    lines, _ = self._lines_from_items(items)
                    cart = self.sync_cart(lines, session_ref)
                else:
                    cart_id = self._cart_ref(session_ref)
                    cart = self._fetch_cart(cart_id) if cart_id else None
                if not cart or not cart.get("checkoutUrl"):
                    return self._fail(tool, "empty_cart", "No hay productos en el carrito para generar el link de pago.")
                total = (cart.get("cost") or {}).get("totalAmount") or {}
                return self._ok(tool, {"payment_url": cart["checkoutUrl"], "checkout_url": cart["checkoutUrl"], "cart_id": cart["id"],
                                       "total": money(total), "currency": total.get("currencyCode")})
            if tool == "get_shipping_options":
                return self._shipping(arguments)
            if tool == "create_order_draft":
                return self._draft_order(arguments)
            if tool == "get_order_status":
                return self._order_status(arguments)
        except ShopifyError as exc:
            return self._fail(tool, exc.code, str(exc))
        return self._fail(tool, "unknown_tool", f"Herramienta desconocida: {tool}")

    def _shipping(self, arguments: dict[str, Any]) -> dict[str, Any]:
        tool = "get_shipping_options"
        address = arguments.get("address") if isinstance(arguments.get("address"), dict) else None
        cart_id = self._cart_ref(self._session_ref(arguments))
        if not self.capabilities().supports_shipping_quote or not address or not cart_id:
            return self._ok(tool, {"items": [], "options": [], "message": "El costo de despacho se calcula en el checkout de Shopify."})
        delivery = {key: address.get(key) for key in ("address1", "city", "province", "country", "zip") if address.get(key)}
        query = (f"mutation Despacho($cartId: ID!, $buyer: CartBuyerIdentityInput!) {{ cartBuyerIdentityUpdate(cartId: $cartId, buyerIdentity: $buyer) "
                 "{ cart { deliveryGroups(first: 5) { nodes { deliveryOptions { handle title estimatedCost { amount currencyCode } } } } } userErrors { field message } } }")
        data = self.client.storefront(query, {"cartId": cart_id, "buyer": {"deliveryAddressPreferences": [{"deliveryAddress": delivery}]}})
        result = data.get("cartBuyerIdentityUpdate") or {}
        if user_errors(result):
            return self._fail(tool, "user_errors", user_errors(result))
        options = [{"id": option.get("handle"), "label": option.get("title"), "price": money(option.get("estimatedCost"))}
                   for group in ((result.get("cart") or {}).get("deliveryGroups") or {}).get("nodes") or []
                   for option in group.get("deliveryOptions") or []]
        return self._ok(tool, {"items": options, "options": options})

    def _draft_order(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Con token de Admin: draftOrderCreate (invoiceUrl = link de pago). Sin token de Admin: el carrito de Storefront
        y su checkoutUrl (el pedido lo crea Shopify cuando el cliente paga)."""
        tool = "create_order_draft"
        items = arguments.get("items") or arguments.get("products") or []
        lines, _ = self._lines_from_items(items) if items else ([], 0)
        session_ref = self._session_ref(arguments)
        if not lines:
            cart_id = self._cart_ref(session_ref)
            cart = self._fetch_cart(cart_id) if cart_id else None
            lines = [{"merchandiseId": key, "quantity": info["quantity"]} for key, info in cart_lines(cart or {}).items()]
        if not lines:
            return self._fail(tool, "empty_cart", "No hay productos para crear el pedido.")
        if not self.capabilities().supports_order_status:
            cart = self.sync_cart(lines, session_ref)
            total = (cart.get("cost") or {}).get("totalAmount") or {}
            return self._ok(tool, {"payment_url": cart.get("checkoutUrl"), "checkout_url": cart.get("checkoutUrl"), "cart_id": cart.get("id"),
                                   "total": money(total), "currency": total.get("currencyCode"), "mode": "checkout"})
        input_: dict[str, Any] = {"lineItems": [{"variantId": line["merchandiseId"], "quantity": line["quantity"]} for line in lines]}
        if arguments.get("email"):
            input_["email"] = str(arguments["email"])
        if arguments.get("note"):
            input_["note"] = str(arguments["note"])[:500]
        data = self.client.admin("mutation Borrador($input: DraftOrderInput!) { draftOrderCreate(input: $input) { draftOrder { id name invoiceUrl "
                                 "totalPriceSet { shopMoney { amount currencyCode } } } userErrors { field message } } }", {"input": input_})
        result = data.get("draftOrderCreate") or {}
        if user_errors(result):
            return self._fail(tool, "user_errors", f"Shopify rechazó el borrador: {user_errors(result)}")
        draft = result.get("draftOrder") or {}
        total = ((draft.get("totalPriceSet") or {}).get("shopMoney") or {})
        return self._ok(tool, {"order_reference": draft.get("name"), "draft_order_id": draft.get("id"), "invoice_url": draft.get("invoiceUrl"),
                               "payment_url": draft.get("invoiceUrl"), "total": money(total), "currency": total.get("currencyCode"), "mode": "draft_order"})

    def _order_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        tool = "get_order_status"
        if not self.capabilities().supports_order_status:
            return self._fail(tool, "admin_required", "Para consultar pedidos hace falta el token de Admin API.")
        reference = str(arguments.get("order_reference") or arguments.get("order_id") or "").strip().lstrip("#")
        email = str(arguments.get("email") or "").strip().lower()
        if not reference:
            return self._fail(tool, "missing_order_reference", "Necesito el número del pedido (por ejemplo #1001).")
        if not email:
            return self._fail(tool, "email_required", "Por privacidad, necesito el correo con el que hiciste la compra.")
        data = self.client.admin("query Pedido($q: String!) { orders(first: 1, query: $q) { nodes { name email displayFinancialStatus "
                                 "displayFulfillmentStatus createdAt totalPriceSet { shopMoney { amount currencyCode } } "
                                 "fulfillments(first: 5) { trackingInfo { number url company } } } } }", {"q": f"name:#{reference}"})
        nodes = ((data.get("orders") or {}).get("nodes") or [])
        order = nodes[0] if nodes else None
        if order is None or str(order.get("email") or "").strip().lower() != email:
            # Mismo mensaje si no existe o si el correo no coincide (no se revela que el pedido existe).
            return self._fail(tool, "not_found", "No encontré un pedido con ese número para ese correo.")
        return self._ok(tool, order_view(order))

    def contracts(self) -> dict[str, Any]:
        tools = ["get_product_availability", "create_payment_link", "create_order_draft", "get_shipping_options", "create_checkout_link"]
        if self.capabilities().supports_order_status:
            tools += ["get_order_status"]
        return {"provider": self.provider_key, "tools": tools}

    def create_shopping_list(self, **kwargs: Any) -> dict[str, Any]:
        """Link de checkout compartible: carrito de Shopify con las lineas pedidas (lo usa el canal web y WhatsApp)."""
        lines, unmatched = self._lines_from_items(kwargs.get("items") or [])
        if not lines:
            raise ShopifyError("Ningún producto del carrito existe en la tienda de Shopify", "empty_cart")
        attributes = kwargs.get("attributes") if isinstance(kwargs.get("attributes"), dict) else None
        cart = self.sync_cart(lines, self._session_ref(kwargs), attributes=attributes, note=kwargs.get("note"))
        total = (cart.get("cost") or {}).get("totalAmount") or {}
        return {"public_url": cart.get("checkoutUrl"), "cart_id": cart.get("id"), "total": money(total), "currency": total.get("currencyCode"),
                "totals": {"unmatched_count": unmatched, "ambiguous_count": 0}}

    def send_whatsapp_message(self, *, tenant_id: str, to: str, message: str) -> dict[str, Any]:
        raise ShopifyError("Shopify no envía mensajes de WhatsApp", "not_supported")


SPEC = ProviderSpec(
    key="shopify",
    label="Shopify",
    description="Tienda Shopify: catálogo y carrito por Storefront API, link de checkout de Shopify; Admin API opcional para borradores y estado de pedidos.",
    fields=(
        ConfigField("shop_domain", "Dominio de la tienda", "text", True, "El dominio .myshopify.com (no el dominio propio)", placeholder="mi-tienda.myshopify.com"),
        ConfigField("storefront_token", "Token de Storefront API", "secret", True, "Token privado (recomendado) o publico de la app"),
        ConfigField("token_type", "Tipo de token de Storefront", "select", False, "private: Shopify-Storefront-Private-Token; public: X-Shopify-Storefront-Access-Token",
                    options=("private", "public"), default="private"),
        ConfigField("admin_token", "Token de Admin API (opcional)", "secret", False, "Habilita borradores de pedido (link de pago) y estado de pedidos"),
        ConfigField("api_version", "Versión de API", "text", False, default=DEFAULT_API_VERSION),
        ConfigField("storefront_url", "URL publica de la tienda", "url", False, "Para links a productos"),
        ConfigField("country", "País (ISO, opcional)", "text", False, "Precios y disponibilidad del mercado, ej. CL"),
        ConfigField("language", "Idioma (ISO, opcional)", "text", False, "Ej. ES"),
        ConfigField("shipping_quote", "Cotizar despacho en el chat", "select", False, "Si es 'no', el despacho se calcula en el checkout", options=("no", "si"), default="no"),
        ConfigField("timeout_seconds", "Timeout (s)", "number", False, default=12),
    ),
    factory=ShopifyProvider,
    capabilities=shopify_capabilities,
    supports_tool_test=True,
    docs="Storefront API: products, cartCreate / cartLinesAdd / cartLinesUpdate / cartLinesRemove, checkoutUrl. Admin API: draftOrderCreate, orders.",
    setup_guide=(
        "Para probar sin costo crea una tienda de desarrollo gratis desde Shopify Partners (partners.shopify.com).",
        "En el admin de Shopify: Configuración > Apps y canales de venta > Desarrollar apps > Crear una app (o desde el Dev Dashboard).",
        "Storefront API: activa unauthenticated_read_product_listings, unauthenticated_read_product_inventory, "
        "unauthenticated_write_checkouts y unauthenticated_read_checkouts (carrito). Instala la app y copia el token de Storefront.",
        "Admin API (opcional): read_orders, read_draft_orders y write_draft_orders. Copia el token de Admin (se muestra una sola vez).",
        "Pega el dominio .myshopify.com y los tokens aqui; 'Probar conexión' lee el nombre de la tienda y busca un producto.",
    ),
    workflow={
        "name": "Flujo de compra · Shopify",
        "managed_by": "Shopify",
        "stage_names": {"order": "Checkout Shopify (link)", "post_sale": "Postventa (estado de pedido)", "shipping": "Despacho (cotización opcional)"},
        "messages": {
            "payment": "El pago se realiza en el checkout seguro de Shopify.",
            "shipping": "El despacho se calcula en el checkout de Shopify.",
        },
        "channel_behavior": {"web": "redirect_checkout_link", "whatsapp": "payment_link_in_chat"},
    },
    brand={"color": "#95BF47", "icon": "pi-shopping-cart", "monogram": "S"},
)


def validate_shop_domain(value: str) -> str:
    domain = normalize_domain(value)
    if not DOMAIN_RE.match(domain):
        raise ValueError("El dominio debe ser el .myshopify.com de la tienda (ej. mi-tienda.myshopify.com)")
    return domain
