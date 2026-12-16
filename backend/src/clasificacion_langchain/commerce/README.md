# Comercio conversacional (`clasificacion_langchain.commerce`)

Checkout por chat (buscar producto → carrito → autenticación → despacho → pago → documento → revisión →
orden/link de pago → postventa) **independiente del proveedor de tienda**.

```
commerce/
  domain/          tipos, estado, slots, guardias, capacidades, flujo de compra (sin IO)
    types.py state.py slots.py guards.py commands.py cart_snapshot.py
    capabilities.py   ProviderCapabilities (OTP, link de pago, carrito compartible, pedidos, documentos, WhatsApp)
    workflow.py       StageConfig / WorkflowDefinition, defaults, lectura del grafo publicado, validación
  application/     motor del checkout y casos de uso (usa puertos; no conoce proveedores)
    graph.py router.py resolver.py routing.py resolvers.py checkout_resolver.py lookup_cart.py ...
    workflow_engine.py  flujo de BD + capacidades alrededor del motor (prefill, GuardedProvider, postprocess)
    use_cases.py        CommerceService.handle(): un turno de compra (proveedor + flujo + motor + traza)
  ports/           contratos
    provider.py       CommerceProvider (Protocol)    repositories.py   notifier.py   tool_ports.py
  providers/       registro + un paquete por proveedor
    registry.py base.py
    clubhx/           client.py (cliente HTTP original) tenant_config.py provider.py
    generic_http/     provider.py mapping.py (REST configurable por herramienta)
    _template/        esqueleto + README para un proveedor nuevo (no se registra)
  channels/        salida por canal: widget_payload.py response_mapper.py checkout_link.py
  infrastructure/  persistencia y adaptadores
    store_connections.py  tiendas por tenant (secretos cifrados, solo pistas hacia afuera)
    agent_settings.py     tienda + flujo de compra por agente
    workflow_repository.py  flujo de compra publicado (cache invalidada al publicar)
    provider_factory.py   conexión del agente → proveedor; compatibilidad CLUBHX_* si no hay conexión
    tracing.py            trazas en flow_executions (origin=commerce)
    persistence.py intent_parser.py llm_json.py tool_executor.py bootstrap.py
```

Dependencias: `domain` ← `application` ← `infrastructure` / `providers` / `channels`. El motor solo ve el
puerto `CommerceProvider`; los proveedores concretos se piden al **registro** por clave (no hay if/else por
proveedor fuera de `providers/registry.py`). Compatibilidad: `clasificacion_langchain.agents.commerce.*` e
`integrations.clubhx` son alias de los módulos nuevos.

## Contrato del proveedor

`execute_canonical(tenant_id, tool, channel, user_id, arguments) -> {"ok": bool, "tool": str, "data": {...}}` para las 9
herramientas canónicas (`domain.types.STRUCTURED_TOOL_NAMES`), `create_shopping_list(items=..., ...) -> {"public_url"}`,
`send_whatsapp_message(...)`, `contracts()` y `capabilities()`. Formas mínimas esperadas por el motor:

| herramienta | data |
|---|---|
| get_product_availability | `items: [{id, name, price, available_units, image_url, code}]` |
| get_shipping_options / get_payment_options | `options: [{id, label, price}]` |
| send_verification_code / verify_verification_code | `sent` / `verified`, `email` |
| create_order_draft / create_order | `order_reference`, `total` |
| create_payment_link | `payment_url` |
| get_order_status | `order_reference`, `status` |

## Agregar un proveedor (ej. Shopify)

1. Copia `providers/_template/` a `providers/shopify/` (sin guion bajo: el registro lo descubre).
2. Implementa la clase con la interfaz `CommerceProvider` y `capabilities()`.
3. Expone `SPEC = ProviderSpec(key="shopify", label=..., fields=(ConfigField(...), ...), factory=..., capabilities=...)`.
   La consola dibuja el formulario desde `fields` (`secret` se cifra y no se devuelve).
4. Agrega el proveedor a `PROVIDERS` en `tests/test_fase22_commerce.py` con su servidor simulado: debe pasar
   la misma **suite de contrato** que ClubHx y la API genérica.

## Flujo de compra en BD

El flujo estándar ("Flujo de compra", marcador `[flujo-compra]`) es un flujo del catálogo con nodos
`commerce.stage` (uno por etapa). Al publicarlo, la sincronización de disparadores lo guarda en
`commerce_workflows` y se invalida la cache. Por etapa: `enabled`, `tool`, `required_slots`, `message`
(`{respuesta}`), `channel_behavior` (orden: redirigir al checkout o link en el chat), `default_value`
(documento) y `guards.require_auth`. Etapas obligatorias no se pueden apagar; una etapa que requiere una
capacidad que la tienda no tiene se apaga sola. Cada turno deja su traza en `flow_executions`
(origin=commerce) y el editor la muestra en el historial; "Simular conversación" corre turnos reales.
