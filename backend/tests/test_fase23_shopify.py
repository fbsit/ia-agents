"""Fase 23: proveedor Shopify (Storefront + Admin GraphQL simulados), flujo de compra propio del proveedor y libro de uso."""

from __future__ import annotations

import json

import pytest

from shopify_mock import MockShopify
from test_fase18_agent_tools import _load_app15, _setup_agent, _tmp_db  # noqa: E402

from clasificacion_langchain.api.routes.commerce import _workflow_package  # noqa: E402
from clasificacion_langchain.commerce.application.workflow_engine import GuardedProvider, postprocess  # noqa: E402
from clasificacion_langchain.commerce.domain.workflow import default_graph, enforce_mandatory, workflow_from_graph  # noqa: E402
from clasificacion_langchain.commerce.infrastructure.store_connections import ProviderCartStore  # noqa: E402
from clasificacion_langchain.commerce.infrastructure.tracing import CommerceTrace  # noqa: E402
from clasificacion_langchain.commerce.infrastructure.workflow_repository import SqliteWorkflowDefinitionRepository  # noqa: E402
from clasificacion_langchain.commerce.providers import registry  # noqa: E402
from clasificacion_langchain.commerce.providers.base import ProviderSettings  # noqa: E402
from clasificacion_langchain.usage import UsageLedger, configure as configure_usage, get_ledger  # noqa: E402

V_CAFE, V_TAZA = "gid://shopify/ProductVariant/11", "gid://shopify/ProductVariant/21"


def _provider(shop: MockShopify, *, admin: bool = True, carts=None, config=None, sleeps=None):
    secrets = {"storefront_token": "sf-token-privado"}
    if admin:
        secrets["admin_token"] = "shpat-admin"
    return registry.build("shopify", ProviderSettings(
        base_url="", config={"shop_domain": shop.domain, **(config or {})}, secrets=secrets, transport=shop.transport(),
        cart_refs=carts, company_id="empresa-1", sleep=(sleeps.append if sleeps is not None else (lambda _s: None))))


def _ops(shop: MockShopify) -> list[str]:
    names = ("cartCreate", "cartLinesAdd", "cartLinesUpdate", "cartLinesRemove", "draftOrderCreate", "cart(id")
    return [next((name for name in names if name in item["query"]), "otro") for item in shop.requests]


# ----------------------------------------------------------------- proveedor


def test_search_maps_variants_and_headers() -> None:
    shop = MockShopify()
    provider = _provider(shop, config={"country": "cl", "language": "es"})
    found = provider.execute_canonical(tenant_id="", tool="get_product_availability", channel="web", user_id=None, arguments={"query": "taza", "limit": 5})
    items = found["data"]["items"]
    assert found["ok"] and [item["name"] for item in items] == ["Taza de ceramica - Blanca", "Taza de ceramica - Negra"]
    assert items[0]["id"] == items[0]["code"] == V_TAZA and items[0]["price"] == "5990" and items[0]["available_units"] == 3
    assert items[1]["available"] is False
    request = shop.requests[0]
    assert request["path"] == "/api/2026-10/graphql.json" and request["headers"]["shopify-storefront-private-token"] == "sf-token-privado"
    assert "@inContext(country: CL, language: ES)" in request["query"]
    public = _provider(MockShopify(), config={"token_type": "public"})
    public.execute_canonical(tenant_id="", tool="get_product_availability", channel="web", user_id=None, arguments={"query": "cafe"})
    assert "x-shopify-storefront-access-token" in public.client.transport.handler.__self__.requests[0]["headers"]


def test_inventory_permission_missing_falls_back_to_available_for_sale() -> None:
    shop = MockShopify(deny_inventory=True)
    found = _provider(shop).execute_canonical(tenant_id="", tool="get_product_availability", channel="web", user_id=None, arguments={"query": "cafe"})
    assert found["ok"] and found["data"]["items"][0]["available_units"] == "disponible" and len(shop.requests) == 2


def test_cart_lifecycle_keeps_one_cart_per_session() -> None:
    shop = MockShopify()
    carts = ProviderCartStore(_tmp_db())
    provider = _provider(shop, carts=carts)
    first = provider.create_shopping_list(items=[{"code": V_CAFE, "quantity": 2}, {"code": V_TAZA, "quantity": 1}], external_ref="sesion-1",
                                          attributes={"canal": "web"}, note="Regalo")
    cart_id = first["cart_id"]
    assert first["public_url"].startswith("https://mi-tienda.myshopify.com/cart/c/") and first["total"] == "31970"
    assert carts.get(company_id="empresa-1", provider_key="shopify", session_ref="sesion-1") == cart_id
    assert shop.carts[cart_id]["attributes"] == [{"key": "canal", "value": "web"}] and shop.carts[cart_id]["note"] == "Regalo"
    # Cambia cantidad del cafe, quita la taza y agrega la taza negra: update + remove + add sobre el MISMO carrito.
    second = provider.create_shopping_list(items=[{"code": V_CAFE, "quantity": 3}, {"code": "gid://shopify/ProductVariant/22", "quantity": 1}],
                                           external_ref="sesion-1")
    assert second["cart_id"] == cart_id and len(shop.carts) == 1
    assert {line["merchandise"]: line["quantity"] for line in shop.carts[cart_id]["lines"]} == {V_CAFE: 3, "gid://shopify/ProductVariant/22": 1}
    assert _ops(shop)[1:] == ["cart(id", "cartLinesRemove", "cartLinesUpdate", "cartLinesAdd"]
    # Sin variante explicita se busca el producto por nombre / codigo.
    other = provider.create_shopping_list(items=[{"code": "CAF-1", "quantity": 1}, {"name": "no existe nada", "quantity": 1}], external_ref="sesion-2")
    assert other["cart_id"] != cart_id and other["totals"]["unmatched_count"] == 1
    link = provider.execute_canonical(tenant_id="", tool="create_payment_link", channel="web", user_id=None, arguments={"session_id": "sesion-1"})
    assert link["ok"] and link["data"]["payment_url"] == second["public_url"] and link["data"]["cart_id"] == cart_id
    empty = provider.execute_canonical(tenant_id="", tool="create_payment_link", channel="web", user_id=None, arguments={"session_id": "nueva"})
    assert empty["ok"] is False and empty["error"] == "empty_cart"


def test_draft_order_invoice_with_admin_and_checkout_without() -> None:
    shop = MockShopify()
    with_admin = _provider(shop).execute_canonical(tenant_id="", tool="create_order_draft", channel="whatsapp", user_id="u", arguments={
        "items": [{"product_id": V_CAFE, "variant_id": V_CAFE, "quantity": 2}], "session_id": "s", "email": "ana@cliente.test"})
    data = with_admin["data"]
    assert with_admin["ok"] and data["invoice_url"] == data["payment_url"] == "https://mi-tienda.myshopify.com/1/invoices/inv1"
    assert data["order_reference"] == "#D1" and data["total"] == "25980" and data["mode"] == "draft_order"
    assert shop.drafts[0]["input"] == {"lineItems": [{"variantId": V_CAFE, "quantity": 2}], "email": "ana@cliente.test"}
    assert shop.requests[-1]["admin"] and shop.requests[-1]["headers"]["x-shopify-access-token"] == "shpat-admin"
    shop2 = MockShopify()
    without = _provider(shop2, admin=False, carts=ProviderCartStore(_tmp_db())).execute_canonical(
        tenant_id="", tool="create_order_draft", channel="web", user_id="u", arguments={"items": [{"product_id": V_TAZA, "quantity": 1}], "session_id": "s"})
    assert without["ok"] and without["data"]["mode"] == "checkout" and "/cart/c/" in without["data"]["payment_url"] and not shop2.drafts


def test_order_status_requires_admin_and_matching_email() -> None:
    provider = _provider(MockShopify())
    ok = provider.execute_canonical(tenant_id="", tool="get_order_status", channel="web", user_id=None,
                                    arguments={"order_reference": "#1001", "email": "ANA@cliente.test"})
    assert ok["ok"] and ok["data"]["status"] == "pagado" and ok["data"]["fulfillment_status"] == "pendiente de despacho"
    wrong = provider.execute_canonical(tenant_id="", tool="get_order_status", channel="web", user_id=None,
                                       arguments={"order_reference": "1001", "email": "otro@x.test"})
    missing = provider.execute_canonical(tenant_id="", tool="get_order_status", channel="web", user_id=None,
                                         arguments={"order_reference": "9999", "email": "ana@cliente.test"})
    assert wrong["error"] == missing["error"] == "not_found" and wrong["message"] == missing["message"]  # no revela si existe
    assert provider.execute_canonical(tenant_id="", tool="get_order_status", channel="web", user_id=None,
                                      arguments={"order_reference": "1001"})["error"] == "email_required"
    no_admin = _provider(MockShopify(), admin=False)
    assert no_admin.capabilities().supports_order_status is False
    assert no_admin.execute_canonical(tenant_id="", tool="get_order_status", channel="web", user_id=None,
                                      arguments={"order_reference": "1001", "email": "ana@cliente.test"})["error"] == "admin_required"


def test_throttling_retry_auth_errors_and_unsupported_tools() -> None:
    sleeps: list[float] = []
    shop = MockShopify(throttle_first=2)
    found = _provider(shop, sleeps=sleeps).execute_canonical(tenant_id="", tool="get_product_availability", channel="web", user_id=None,
                                                             arguments={"query": "cafe"})
    assert found["ok"] and len(sleeps) == 2 and all(0 < wait <= 5 for wait in sleeps) and len(shop.requests) == 3
    exhausted = _provider(MockShopify(throttle_first=5)).execute_canonical(tenant_id="", tool="get_product_availability", channel="web",
                                                                          user_id=None, arguments={"query": "cafe"})
    assert exhausted["ok"] is False and exhausted["error"] == "throttled" and "THROTTLED" in exhausted["message"]
    denied = _provider(MockShopify(status_code=401)).execute_canonical(tenant_id="", tool="get_product_availability", channel="web",
                                                                       user_id=None, arguments={"query": "cafe"})
    assert denied["error"] == "auth" and "rechazó el token" in denied["message"]
    provider = _provider(MockShopify())
    for tool in ("get_payment_options", "send_verification_code", "verify_verification_code", "create_order"):
        result = provider.execute_canonical(tenant_id="", tool=tool, channel="web", user_id=None, arguments={})
        assert result["ok"] is False and result["error"] == "not_supported" and "Shopify" in result["message"]
    shipping = provider.execute_canonical(tenant_id="", tool="get_shipping_options", channel="web", user_id=None, arguments={})
    assert shipping["ok"] and "checkout de Shopify" in shipping["data"]["message"]


def test_shipping_quote_with_flag_address_and_cart() -> None:
    shop = MockShopify()
    provider = _provider(shop, carts=ProviderCartStore(_tmp_db()), config={"shipping_quote": "si"})
    assert provider.capabilities().supports_shipping_quote is True
    provider.create_shopping_list(items=[{"code": V_CAFE, "quantity": 1}], external_ref="s1")
    quote = provider.execute_canonical(tenant_id="", tool="get_shipping_options", channel="web", user_id=None,
                                       arguments={"session_id": "s1", "address": {"address1": "Av. Uno 123", "city": "Santiago", "country": "CL"}})
    assert [option["label"] for option in quote["data"]["options"]] == ["Envio estandar", "Envio express"]


# ------------------------------------------------------ flujo del proveedor


def test_provider_workflow_graph_marker_and_capability_skipping() -> None:
    package = _workflow_package("shopify")
    assert package["marker"] == "[flujo-compra:shopify]" and package["name"] == "Flujo de compra · Shopify"
    assert package["marker"] in package["description"]
    names = {node["config"].get("stage"): node["name"] for node in package["graph"]["nodes"]}
    assert names["auth"].endswith("gestionado por Shopify") and names["payment"].endswith("gestionado por Shopify")
    assert names["document"].endswith("gestionado por Shopify") and names["order"] == "Checkout Shopify (link)"
    assert "gestionado" not in names["shipping"] and "gestionado" not in names["post_sale"]
    assert package["graph"]["nodes"][0]["config"]["commerce_provider"] == "shopify"
    assert _workflow_package(None)["marker"] == "[flujo-compra]" and _workflow_package("clubhx")["marker"] == "[flujo-compra:clubhx]"
    workflow = enforce_mandatory(workflow_from_graph(package["graph"], "f-shop", 1))
    effective = workflow.effective(_provider(MockShopify(), admin=False).capabilities())
    assert [key for key, stage in effective.stages.items() if not stage.enabled] == ["auth", "shipping", "payment", "document", "post_sale"]
    trace = CommerceTrace(effective)
    out = postprocess({"answer": "¿Como quieres recibirlo?", "checkout_stage": "shipping_method_pending"}, effective, "widget_public", trace)
    assert out["checkout_stage"] == "order_summary_pending" and out["answer"].startswith("El despacho se calcula en el checkout de Shopify.")
    assert trace.entries[0]["status"] == "skipped" and trace.entries[0]["node_id"] == "n_shipping"


def test_repository_auto_binds_provider_workflow() -> None:
    repo = SqliteWorkflowDefinitionRepository(_tmp_db())
    repo.save_published(flow_id="generico", company_id="c", org_id="o", version=1, graph=default_graph(), flow_name="Flujo de compra")
    repo.save_published(flow_id="shop", company_id="c", org_id="o", version=2, graph=_workflow_package("shopify")["graph"], flow_name="Flujo · Shopify")
    assert repo.get(company_id="c", org_id="o", flow_id=None, provider_key="shopify").flow_id == "shop"
    assert repo.get(company_id="c", org_id="o", flow_id=None, provider_key="clubhx").flow_id == "generico"
    assert repo.get(company_id="c", org_id="o", flow_id=None).flow_id == "generico"
    assert repo.get(company_id="c", org_id="o", flow_id="generico", provider_key="shopify").flow_id == "generico"  # explicito gana
    assert {row["flow_id"]: row["provider_key"] for row in repo.list(company_id="c", org_id="o")} == {"generico": "", "shop": "shopify"}
    assert repo.get(company_id="otra", org_id="o", flow_id=None, provider_key="shopify") is None


# ------------------------------------------------------------- libro de uso


def test_usage_ledger_idempotency_aggregation_and_isolation() -> None:
    ledger = UsageLedger(_tmp_db())
    assert ledger.record(company_id="c1", org_id="o1", agent_id="a1", event_type="chat_turn", idempotency_key="k1", meta={"prompt_tokens": 10})
    assert not ledger.record(company_id="c1", org_id="o1", agent_id="a1", event_type="chat_turn", idempotency_key="k1")  # duplicado
    ledger.record(company_id="c1", org_id="o1", agent_id="a1", event_type="tool_write", quantity=2)
    ledger.record(company_id="c2", org_id="o2", agent_id="a9", event_type="chat_turn")
    with pytest.raises(ValueError):
        ledger.record(company_id="c1", event_type="precio_inventado")
    day = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat()
    summary = ledger.summary(company_id="c1", org_id="o1", from_day=day, to_day=day)
    assert summary["totals"]["chat_turn"] == 1 and summary["totals"]["tool_write"] == 2 and summary["tokens"]["prompt"] == 10
    assert summary["agents"] == [{"agent_id": "a1", "chat_turn": 1, "tool_write": 2}] or {a["agent_id"] for a in summary["agents"]} == {"a1"}
    assert ledger.summary(company_id="c2", org_id="o1", from_day=day, to_day=day)["totals"]["chat_turn"] == 0


def test_guarded_provider_records_commerce_usage_once() -> None:
    previous = get_ledger()
    ledger = UsageLedger(_tmp_db())
    configure_usage(ledger)
    try:
        provider = _provider(MockShopify(), carts=ProviderCartStore(_tmp_db()))
        workflow = enforce_mandatory(workflow_from_graph(_workflow_package("shopify")["graph"], "f", 1)).effective(provider.capabilities())
        guarded = GuardedProvider(provider, workflow, CommerceTrace(workflow),
                                  usage_context={"company_id": "c1", "org_id": "o1", "agent_id": "a1", "session_id": "s1"})
        guarded.create_shopping_list(items=[{"code": V_CAFE, "quantity": 1}], external_ref="s1")
        guarded.create_shopping_list(items=[{"code": V_CAFE, "quantity": 1}], external_ref="s1")  # mismo carrito y link
        guarded.execute_canonical(tenant_id="", tool="create_order_draft", channel="whatsapp", user_id="u",
                                  arguments={"items": [{"product_id": V_TAZA, "quantity": 1}], "session_id": "s1"})
        day = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat()
        totals = ledger.summary(company_id="c1", org_id="o1", from_day=day, to_day=day)["totals"]
        assert totals["commerce_cart"] == 1 and totals["commerce_checkout_link"] == 2 and totals["commerce_draft_order"] == 1
    finally:
        configure_usage(previous)


# ------------------------------------------------------------------- API


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    client = _load_app15(monkeypatch, _tmp_db())
    headers, internal, agent_id, org_id = _setup_agent(client)
    runtime = client.app.state.runtime
    service = runtime.agent_service.commerce()
    shop = MockShopify()
    service.stores.transport = shop.transport()
    service.stores.sleep = lambda _s: None
    return {"client": client, "internal": internal, "agent_id": agent_id, "runtime": runtime, "service": service, "shop": shop}


def test_api_shopify_store_provider_workflow_bindings_and_usage(env) -> None:
    client, internal = env["client"], env["internal"]
    bad = client.post("/internal/ai/connections/stores", headers=internal, json={"provider_key": "shopify", "config": {"shop_domain": "tienda.cl"}})
    assert bad.status_code == 400 and "myshopify.com" in bad.json()["detail"]
    incomplete = client.post("/internal/ai/connections/stores", headers=internal, json={
        "provider_key": "shopify", "label": "Shopify", "config": {"shop_domain": "https://Mi-Tienda.myshopify.com/"}}).json()
    assert incomplete["status"] == "incompleta" and incomplete["config"]["shop_domain"] == "mi-tienda.myshopify.com"
    assert client.get("/internal/ai/commerce/workflow/provider-graphs", headers=internal).json()["items"] == []  # incompleta: nada
    store = client.put(f"/internal/ai/connections/stores/{incomplete['connection_id']}", headers=internal,
                       json={"secrets": {"storefront_token": "sf-token-secreto-largo"}}).json()
    assert store["status"] == "active" and "sf-token-secreto-largo" not in json.dumps(store)
    assert store["capabilities"]["supports_otp_auth"] is False and store["capabilities"]["supports_payment_link"] is True
    tested = client.post(f"/internal/ai/connections/stores/{store['connection_id']}/test", headers=internal).json()
    assert tested["ok"] and tested["detail"].startswith('Tienda "Mi Tienda Demo"') and "producto(s) de prueba" in tested["detail"]
    providers = client.get("/internal/ai/commerce/providers", headers=internal).json()["providers"]
    shopify = next(item for item in providers if item["key"] == "shopify")
    assert shopify["has_workflow"] and any("unauthenticated_write_checkouts" in step for step in shopify["setup_guide"])
    graphs = client.get("/internal/ai/commerce/workflow/provider-graphs", headers=internal).json()["items"]
    assert [item["marker"] for item in graphs] == ["[flujo-compra:shopify]"]
    # Spring publica el flujo (sincronizacion de disparadores) -> el agente con esa tienda y sin flujo lo usa solo.
    resp = client.put("/internal/ai/runtime/flows/flow-shop/triggers", headers=internal,
                      json={"version": 1, "definition": graphs[0]["graph"], "flow_name": graphs[0]["name"]})
    assert resp.status_code == 200, resp.text
    view = client.put(f"/internal/ai/agents/{env['agent_id']}/commerce", headers=internal, json={"connection_id": store["connection_id"]}).json()
    assert view["workflow"]["flow_id"] == "flow-shop" and view["workflow_binding"] == "automatico"
    listed = client.get("/internal/ai/commerce/workflows", headers=internal).json()["items"]
    assert listed[0]["provider_key"] == "shopify" and listed[0]["agents"][0]["agent_id"] == env["agent_id"]
    assert listed[0]["connections"][0]["connection_id"] == store["connection_id"]
    foreign = {**internal, "X-Company-Id": "otra-empresa"}
    assert client.get("/internal/ai/commerce/workflows", headers=foreign).json()["items"] == []
    usage = client.get("/internal/ai/usage", headers=internal).json()
    assert set(usage["totals"]) >= {"chat_turn", "tool_read", "flow_execution", "commerce_cart", "memory_extraction"}
    assert client.get("/internal/ai/usage?from=2026-13-01", headers=internal).status_code == 400
    assert client.get("/internal/ai/usage", headers=foreign).json()["totals"]["chat_turn"] == 0
