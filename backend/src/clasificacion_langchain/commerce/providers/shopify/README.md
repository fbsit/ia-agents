# Proveedor Shopify (fase 23, fase 1)

Conecta una tienda Shopify al motor de compra. Transporte: **Storefront API GraphQL** (catálogo, carrito,
`checkoutUrl`) y, opcional, **Admin API GraphQL** (borradores de pedido con `invoiceUrl` y estado de pedidos).

| Archivo | Contenido |
|---|---|
| `client.py` | `ShopifyClient`: POST GraphQL con httpx, versión de API configurable, cabeceras de token, `@inContext`, errores en español, reintentos por `THROTTLED` (espera calculada con `extensions.cost`) y HTTP 429 (`Retry-After`). |
| `mapping.py` | Consultas GraphQL y traducción a las formas canónicas (`data.items` con `id`/`code`/`name`/`price`/`available_units`/`image_url`). |
| `provider.py` | `ShopifyProvider` (puerto `CommerceProvider`) + `SPEC` (formulario, guía de configuración y flujo de compra propio). |

## Configuración (Tenant > Conexiones > Tienda)

| Campo | Notas |
|---|---|
| `shop_domain` | Obligatorio. Debe ser `xxx.myshopify.com` (se valida). |
| `storefront_token` | Obligatorio, secreto. Por defecto se envía como `Shopify-Storefront-Private-Token` (token privado, recomendado en servidor). Con `token_type = public` se usa `X-Shopify-Storefront-Access-Token`. |
| `admin_token` | Opcional, secreto (`X-Shopify-Access-Token`). Habilita borradores de pedido y estado de pedidos. |
| `api_version` | Por defecto `2026-10`. |
| `storefront_url` | Opcional, para links a productos. |
| `country` / `language` | Opcionales; se aplican con `@inContext(country:, language:)` (precios y disponibilidad del mercado). |
| `shipping_quote` | `no` (por defecto): el despacho se calcula en el checkout y la etapa Despacho se omite. `si`: se cotiza con `deliveryGroups` cuando hay dirección y carrito. |

Permisos de la app (Shopify admin > Configuración > Apps y canales de venta > Desarrollar apps, o Dev Dashboard):

- Storefront: `unauthenticated_read_product_listings`, `unauthenticated_read_product_inventory`,
  `unauthenticated_write_checkouts`, `unauthenticated_read_checkouts`.
- Admin (opcional): `read_orders`, `write_draft_orders`, `read_draft_orders`.

Las tiendas de desarrollo son gratuitas desde Shopify Partners.

## Capacidades

| Capacidad | Valor | Por qué |
|---|---|---|
| Autenticación por código (OTP) | No | El checkout de Shopify identifica al cliente. La etapa se omite. |
| Link de pago | Sí | `checkoutUrl` del carrito (o `invoiceUrl` del borrador con Admin). |
| Carrito compartible | Sí | Carrito de Storefront por sesión (`provider_cart_ref`). |
| Estado de pedidos | Solo con `admin_token` | `orders(query: "name:#1001")`, exige el correo del pedido (privacidad). |
| Boleta / factura | No | No existe en Shopify. La etapa se omite (se podría guardar en atributos del carrito en una fase 2). |
| Envío por WhatsApp | No | Shopify no envía mensajes. |
| Medios de pago en el chat | No | El medio de pago se elige en el checkout. La etapa Pago se omite. |
| Cotización de despacho en el chat | Configurable (`shipping_quote`) | Por defecto se calcula en el checkout. |

## Herramientas canónicas

| Herramienta | Implementación |
|---|---|
| `get_product_availability` | `products(query:)`. Un item por variante; `id`/`code` = gid de la variante. Si el token no tiene permiso de inventario, se reintenta sin `quantityAvailable`. |
| `create_checkout_link` (`create_shopping_list`) | Crea el carrito (`cartCreate`) o lo sincroniza (`cartLinesUpdate` / `cartLinesRemove` / `cartLinesAdd`). La referencia se guarda por sesión en `commerce_provider_carts`. Devuelve `public_url = checkoutUrl`. |
| `create_payment_link` | `checkoutUrl` del carrito de la sesión (si recibe items, primero sincroniza el carrito). |
| `create_order_draft` | Con `admin_token`: `draftOrderCreate` y devuelve `invoiceUrl` como link de pago. Sin `admin_token`: carrito de Storefront y `checkoutUrl` (`mode = checkout`): el pedido lo crea Shopify cuando el cliente paga. |
| `get_order_status` | Solo con `admin_token`. Pide número y correo. Si el pedido no existe o el correo no coincide, el mensaje es el mismo, para no revelar que existe. |
| `get_shipping_options` | Con `shipping_quote = si`, dirección y carrito: `cartBuyerIdentityUpdate` + `deliveryGroups`. Si no: "El costo de despacho se calcula en el checkout de Shopify." |
| `get_payment_options`, `send_verification_code`, `verify_verification_code`, `create_order` | `ok: false`, `error: not_supported` (lo gestiona el checkout de Shopify). |

## Errores

Todos los mensajes están en español:

- HTTP 401: token inválido.
- HTTP 403: faltan permisos.
- HTTP 402: tienda congelada.
- HTTP 404: dominio o versión de API inexistente.
- `ACCESS_DENIED`: falta un permiso (scope).
- `THROTTLED`: se reintenta hasta 3 veces, con la espera calculada desde `extensions.cost`.
- `userErrors`: se muestran como "Shopify rechazó el carrito: ...".

## Flujo de compra propio

El `SPEC.workflow` declara el flujo "Flujo de compra · Shopify" (marcador `[flujo-compra:shopify]`):

- Etapas: Descubrir → Carrito → Despacho (cotización opcional) → Revisión → Checkout Shopify (link) → Postventa, más Derivar a humano.
- Autenticación, Pago y Documento quedan apagadas, rotuladas "gestionado por Shopify".
- Lo crea y publica la plataforma (una sola vez) al crear o activar una tienda Shopify del tenant.
- Los agentes con una tienda Shopify y sin flujo elegido lo usan automáticamente.

## Opción futura: UCP MCP (no implementada)

Shopify expone el Universal Commerce Protocol por MCP en `https://{shop}/api/ucp/mcp`. Las herramientas del antiguo
Storefront MCP fueron retiradas. Una fase 2 podría agregar `transport = ucp_mcp` en este mismo paquete: el puerto
canónico no cambia, solo `client.py`.
