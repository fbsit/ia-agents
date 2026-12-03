"""Fase 22: comercio por proveedor (contrato), conexiones de tienda por tenant, flujo de compra en BD y trazas."""

from __future__ import annotations

import base64
import io
import json
from types import SimpleNamespace

import httpx
import pytest

from test_fase18_agent_tools import _load_app15, _setup_agent, _tmp_db  # noqa: E402

from clasificacion_langchain.commerce.application import routing  # noqa: E402
from clasificacion_langchain.commerce.application.workflow_engine import GuardedProvider, postprocess, prefill_fields  # noqa: E402
from clasificacion_langchain.commerce.domain.capabilities import ProviderCapabilities  # noqa: E402
from clasificacion_langchain.commerce.domain.workflow import (  # noqa: E402
    default_graph, default_workflow, enforce_mandatory, stage_for_payload, workflow_from_graph,
)
from clasificacion_langchain.commerce.infrastructure.store_connections import StoreConnectionService, StoreConnectionStore  # noqa: E402
from clasificacion_langchain.commerce.infrastructure.tracing import CommerceTrace  # noqa: E402
from clasificacion_langchain.commerce.infrastructure.workflow_repository import SqliteWorkflowDefinitionRepository  # noqa: E402
from clasificacion_langchain.commerce.ports.provider import CommerceProvider  # noqa: E402
from clasificacion_langchain.commerce.providers import registry  # noqa: E402
from clasificacion_langchain.commerce.providers.base import ProviderSettings  # noqa: E402
from clasificacion_langchain.commerce.providers.clubhx import client as clubhx_client  # noqa: E402
from clasificacion_langchain.commerce.providers.generic_http.mapping import map_response, render_text, render_value  # noqa: E402

PRODUCTS = [{"id": "p1", "title": "Cafe de grano 1kg", "sku": "CAF-1", "price": 12990, "inventory": 8}]


# ----------------------------------------------------------- tiendas simuladas


class MockShop:
    """Tienda REST simulada para el proveedor generico."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/v1/products":
            query = request.url.params.get("q", "")
            items = [item for item in PRODUCTS if query.lower() in item["title"].lower()] or PRODUCTS
            return httpx.Response(200, json={"items": items[: int(request.url.params.get("limit", "5"))]})
        if request.url.path == "/v1/carts":
            return httpx.Response(201, json={"checkout_url": "https://shop.test/c/abc", "lines": json.loads(request.content)["items"]})
        if request.url.path.startswith("/v1/orders/"):
            return httpx.Response(200, json={"order": {"id": request.url.path.rsplit("/", 1)[-1], "state": "pagado"}})
        return httpx.Response(404, json={"error": "no existe"})


GENERIC_MAPPINGS = {
    "get_product_availability": {
        "method": "GET", "path": "/products?q={{arguments.query}}&limit={{arguments.limit}}",
        "response": {"ok": "=true", "data.items": {"from": "items", "map": {"name": "title", "sku": "sku", "product_id": "id", "price": "price"}}},
    },
    "get_order_status": {"method": "GET", "path": "/orders/{{arguments.order_reference}}",
                         "response": {"data.order_reference": "order.id", "data.status": "order.state"}},
    "create_checkout_link": {"method": "POST", "path": "/carts", "body": {"items": "{{arguments.items}}", "ref": "{{arguments.external_ref}}"},
                             "response": {"public_url": "checkout_url"}},
}


def _fake_clubhx_urlopen(calls: list):
    def urlopen(req, timeout=0):
        body = json.loads(req.data or b"{}")
        calls.append({"url": req.full_url, "headers": dict(req.header_items()), "body": body})
        if req.full_url.endswith("/ai/tools/execute-canonical"):
            if body["tool"] == "get_product_availability":
                payload = {"ok": True, "tool": "get_product_availability", "data": {"items": [{"name": "Cafe de grano 1kg", "sku": "CAF-1", "price": 12990}]}}
            elif body["tool"] == "get_order_status":
                payload = {"ok": True, "data": {"order_reference": body["arguments"].get("order_reference"), "status": "pagado"}}
            else:
                payload = {"ok": False, "error": "unknown_tool"}
        elif req.full_url.endswith("/shopping-lists"):
            payload = {"public_url": "https://store.test/lista/tok", "totals": {}}
        elif req.full_url.endswith("/ai/tools/contracts"):
            payload = {"tools": ["get_product_availability"]}
        else:
            payload = {}
        return io.BytesIO(json.dumps(payload).encode())

    return urlopen


def _clubhx(monkeypatch, calls):
    monkeypatch.setattr(clubhx_client.urllib_request, "urlopen", _fake_clubhx_urlopen(calls))
    return registry.build("clubhx", ProviderSettings(
        base_url="https://clubhx.test/api/v1", tenant_id="11111111-2222-3333-4444-555555555555",
        config={"tenant_id": "11111111-2222-3333-4444-555555555555", "shop_domain": "tienda.test"},
        secrets={"service_token": "svc-secret"}))


def _generic(monkeypatch, calls):
    shop = MockShop()
    calls.append(shop)
    return registry.build("generic_http", ProviderSettings(
        base_url="https://shop.test/v1", config={"auth_type": "bearer", "tool_mappings": GENERIC_MAPPINGS,
                                                 "capabilities": ["supports_shareable_cart", "supports_order_status"]},
        secrets={"auth_token": "tok-123"}, transport=shop.transport()))


def _shopify(monkeypatch, calls):
    from shopify_mock import MockShopify

    shop = MockShopify()
    shop.orders.append({**shop.orders[0], "name": "#A-77"})
    calls.append(shop)
    return registry.build("shopify", ProviderSettings(
        base_url="", config={"shop_domain": "mi-tienda.myshopify.com"}, secrets={"storefront_token": "sf-tok", "admin_token": "adm-tok"},
        transport=shop.transport(), sleep=lambda _s: None))


PROVIDERS = {"clubhx": _clubhx, "generic_http": _generic, "shopify": _shopify}


# ------------------------------------------------------- suite de contrato


@pytest.mark.parametrize("key", list(PROVIDERS))
def test_provider_contract(key, monkeypatch) -> None:
    calls: list = []
    provider = PROVIDERS[key](monkeypatch, calls)
    assert isinstance(provider, CommerceProvider) and provider.provider_key == key
    caps = provider.capabilities()
    assert isinstance(caps, ProviderCapabilities) and caps.supports_shareable_cart and caps.supports_order_status
    found = provider.execute_canonical(tenant_id="ignorado", tool="get_product_availability", channel="web", user_id=None,
                                       arguments={"query": "cafe", "limit": 3})
    assert found["ok"] is True and found["tool"] == "get_product_availability" and found["data"]["items"][0]["name"] == "Cafe de grano 1kg"
    status = provider.execute_canonical(tenant_id="x", tool="get_order_status", channel="web", user_id="u", arguments={"order_reference": "A-77", "email": "ana@cliente.test"})
    assert status["data"]["status"] == "pagado"
    unknown = provider.execute_canonical(tenant_id="x", tool="no_existe", channel="web", user_id=None, arguments={})
    assert unknown["ok"] is False
    link = provider.create_shopping_list(items=[{"code": "CAF-1", "quantity": 2}], source="agent_web_widget", external_ref="s1")
    assert link["public_url"].startswith("https://")
    assert registry.probe(provider)["ok"] is True and isinstance(provider.contracts(), dict)
    spec = registry.get_spec(key)
    public = spec.public()
    assert public["fields"][0]["name"] in {"base_url", "shop_domain"} and any(field["secret"] for field in public["fields"])
    assert spec.missing("", {}, set())  # sin datos: faltan campos obligatorios


def test_clubhx_provider_keeps_tenant_scoping_and_headers(monkeypatch) -> None:
    calls: list = []
    provider = _clubhx(monkeypatch, calls)
    provider.execute_canonical(tenant_id="company-de-plataforma", tool="get_product_availability", channel="web", user_id=None, arguments={})
    assert calls[0]["body"]["tenant_id"] == "11111111-2222-3333-4444-555555555555"
    headers = {k.lower(): v for k, v in calls[0]["headers"].items()}
    assert headers["x-club-service-token"] == "svc-secret" and headers["x-shop-domain"] == "tienda.test"


# -------------------------------------------------------- mapeo generico


def test_generic_mapping_templating_paths_and_auth() -> None:
    context = {"arguments": {"query": "cafe molido", "limit": 2, "items": [{"code": "A"}]}, "tenant_id": "t1"}
    assert render_text("/p?q={{arguments.query}}&l={{arguments.limit}}", context, url=True) == "/p?q=cafe%20molido&l=2"
    assert render_value({"items": "{{arguments.items}}", "t": "tienda {{tenant_id}}"}, context) == {"items": [{"code": "A"}], "t": "tienda t1"}
    data = {"rows": [{"t": "A", "v": {"p": [5]}}], "total": 1}
    assert map_response({"ok": "=true", "data.items": {"from": "rows", "map": {"name": "t", "price": "v.p[0]"}}, "data.total": "total"}, data) == \
        {"ok": True, "data": {"items": [{"name": "A", "price": 5}], "total": 1}}
    for auth, expected in (("bearer", ("authorization", "Bearer tok")), ("api_key", ("x-store-key", "tok")),
                           ("basic", ("authorization", "Basic " + base64.b64encode(b"ana:pw").decode()))):
        shop = MockShop()
        provider = registry.build("generic_http", ProviderSettings(
            base_url="https://shop.test/v1", config={"auth_type": auth, "api_key_header": "X-Store-Key", "username": "ana",
                                                     "tool_mappings": GENERIC_MAPPINGS},
            secrets={"auth_token": "tok", "password": "pw"}, transport=shop.transport()))
        provider.execute_canonical(tenant_id="", tool="get_product_availability", channel="web", user_id=None, arguments={"query": "x", "limit": 1})
        assert shop.requests[0].headers[expected[0]] == expected[1]
    no_caps = registry.get_spec("generic_http").capabilities(ProviderSettings(base_url="x", config={"capabilities": ["supports_otp_auth"],
                                                                                                    "tool_mappings": GENERIC_MAPPINGS}))
    assert no_caps.supports_otp_auth is False  # declarada pero sin las herramientas mapeadas


# -------------------------------------------------- flujo y capacidades


def test_capabilities_disable_stages_and_prefill() -> None:
    workflow = enforce_mandatory(default_workflow()).effective(ProviderCapabilities(supports_shareable_cart=True))
    assert not workflow.stages["auth"].enabled and not workflow.stages["document"].enabled and not workflow.stages["post_sale"].enabled
    # Fase 23: pago y despacho dependen de capacidades (Shopify los resuelve en su checkout).
    assert not workflow.stages["payment"].enabled and not workflow.stages["shipping"].enabled
    assert workflow.stages["review"].enabled and workflow.stages["order"].enabled  # obligatorias
    summary = SimpleNamespace(customer_authenticated=False, invoice_type="")
    assert prefill_fields(workflow, summary) == {"customer_authenticated": True, "invoice_type": "boleta"}
    full = enforce_mandatory(default_workflow()).effective(ProviderCapabilities(**{k: True for k in ProviderCapabilities().public()}))
    assert prefill_fields(full, summary) == {}
    no_link = default_workflow().effective(ProviderCapabilities())
    assert no_link.stages["order"].channel_behavior["web"] == "payment_link_in_chat"


def test_db_workflow_drives_skip_message_and_channel_behavior() -> None:
    graph = default_graph()
    for node in graph["nodes"]:
        if node["config"].get("stage") == "document":
            node["config"]["enabled"] = False
            node["config"]["default_value"] = "factura"
        if node["config"].get("stage") == "review":
            node["config"]["message"] = "Revisemos tu pedido. {respuesta}"
        if node["config"].get("stage") == "order":
            node["config"]["channel_behavior"] = {"web": "payment_link_in_chat", "whatsapp": "payment_link_in_chat"}
        if node["config"].get("stage") == "review":
            node["config"]["enabled"] = False  # obligatoria: se mantiene
    workflow = enforce_mandatory(workflow_from_graph(graph, "flow-compra", 3))
    assert workflow.stages["review"].enabled and workflow.source == "db" and workflow.stages["document"].node_id == "n_document"
    trace = CommerceTrace(workflow)
    out = postprocess({"answer": "¿Boleta o factura?", "checkout_stage": "document_type_pending"}, workflow, "widget_public", trace)
    assert out["checkout_stage"] == "order_summary_pending" and out["answer"].startswith("Revisemos tu pedido. Se emite factura.")
    assert trace.entries[0]["status"] == "skipped" and trace.entries[0]["node_id"] == "n_document"
    redirect = postprocess({"answer": "Listo.", "checkout_stage": "web_checkout_redirect", "redirect_to": "https://pago.test/x"}, workflow, "web", trace)
    assert redirect["redirect_to"] is None and "https://pago.test/x" in redirect["answer"]
    assert stage_for_payload({"checkout_stage": "otp_pending"}) == "auth"


def test_guarded_provider_blocks_disabled_stage_and_unconfirmed_writes(monkeypatch) -> None:
    calls: list = []
    inner = _clubhx(monkeypatch, calls)
    graph = default_graph()
    for node in graph["nodes"]:
        if node["config"].get("stage") == "post_sale":
            node["config"]["enabled"] = False
    workflow = workflow_from_graph(graph, "f", 1)
    trace = CommerceTrace(workflow)
    guarded = GuardedProvider(inner, workflow, trace, simulate=True)
    blocked = guarded.execute_canonical(tenant_id="t", tool="get_order_status", channel="web", user_id="u", arguments={"order_reference": "1"})
    assert blocked["error"] == "stage_disabled" and calls == []
    write = guarded.execute_canonical(tenant_id="t", tool="create_payment_link", channel="web", user_id="u", arguments={})
    assert write["error"] == "write_not_confirmed" and calls == []
    ok = guarded.execute_canonical(tenant_id="t", tool="get_product_availability", channel="web", user_id="u", arguments={"query": "cafe"})
    assert ok["ok"] and len(calls) == 1 and [e["status"] for e in trace.entries] == ["blocked", "blocked", "ok"]
    assert guarded.storefront_url is None and guarded.tenant_id == inner.tenant_id  # atributos del proveedor pasan


def test_workflow_cache_invalidated_on_publish() -> None:
    repo = SqliteWorkflowDefinitionRepository(_tmp_db())
    graph = default_graph()
    repo.save_published(flow_id="f1", company_id="c", org_id="o", version=1, graph=graph, flow_name="Flujo de compra")
    assert repo.get(company_id="c", org_id="o", flow_id="f1").version == 1
    assert repo.get(company_id="c", org_id="o", flow_id="f1").version == 1 and repo.loads == 1
    graph["nodes"][5]["config"]["message"] = "nuevo"
    repo.save_published(flow_id="f1", company_id="c", org_id="o", version=2, graph=graph, flow_name="Flujo de compra")
    again = repo.get(company_id="c", org_id="o", flow_id="f1")
    assert again.version == 2 and repo.loads == 2
    assert repo.get(company_id="otro", org_id="o", flow_id="f1") is None


# ------------------------------------------------ API: tiendas, flujo, trazas


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    client = _load_app15(monkeypatch, _tmp_db())
    headers, internal, agent_id, org_id = _setup_agent(client)
    runtime = client.app.state.runtime
    for name in ("CLUBHX_API_BASE_URL", "CLUBHX_SERVICE_TOKEN", "CLUBHX_TENANT_ID", "CLUBHX_SHOP_DOMAIN", "SHOP_DOMAIN", "CLUBHX_TENANT_MAP"):
        monkeypatch.delenv(name, raising=False)
    service = runtime.agent_service.commerce()
    shop = MockShop()
    service.stores.transport = shop.transport()
    return {"client": client, "internal": internal, "agent_id": agent_id, "org_id": org_id, "runtime": runtime, "service": service, "shop": shop}


def _create_generic(env, headers=None):
    resp = env["client"].post("/internal/ai/connections/stores", headers=headers or env["internal"], json={
        "provider_key": "generic_http", "label": "Tienda REST", "base_url": "https://shop.test/v1",
        "config": {"auth_type": "bearer", "tool_mappings": GENERIC_MAPPINGS, "capabilities": ["supports_shareable_cart"]},
        "secrets": {"auth_token": "secreto-muy-largo-123"}})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_store_connection_secrets_test_and_tenant_isolation(env) -> None:
    created = _create_generic(env)
    assert created["status"] == "active" and created["secret_hints"] == {"auth_token": "...-123"}
    assert "secreto-muy-largo-123" not in json.dumps(created)
    cid = created["connection_id"]
    tested = env["client"].post(f"/internal/ai/connections/stores/{cid}/test", headers=env["internal"]).json()
    assert tested["ok"] is True and "1 producto" in tested["detail"]
    assert env["shop"].requests[-1].headers["authorization"] == "Bearer secreto-muy-largo-123"
    write = env["client"].post(f"/internal/ai/connections/stores/{cid}/test-tool", headers=env["internal"],
                               json={"tool": "create_checkout_link", "arguments": {"items": []}})
    assert write.status_code == 409
    updated = env["client"].put(f"/internal/ai/connections/stores/{cid}", headers=env["internal"], json={"label": "Tienda 2", "secrets": {"auth_token": ""}}).json()
    assert updated["secret_hints"] == {"auth_token": "...-123"} and updated["label"] == "Tienda 2"  # secreto vacio = se conserva
    foreign = {**env["internal"], "X-Company-Id": "otra-empresa"}
    assert env["client"].get(f"/internal/ai/connections/stores/{cid}", headers=foreign).status_code == 404
    assert env["client"].get("/internal/ai/connections/stores", headers=foreign).json()["items"] == []
    bind = env["client"].put(f"/internal/ai/agents/{env['agent_id']}/commerce", headers=env["internal"], json={"connection_id": "store_ajena"})
    assert bind.status_code == 404
    bad = env["client"].post("/internal/ai/connections/stores", headers=env["internal"], json={
        "provider_key": "generic_http", "base_url": "https://x", "config": {"tool_mappings": {"get_product_availability": {"method": "TRACE"}}}})
    assert bad.status_code == 400 and "Mapeo invalido" in bad.json()["detail"]


def test_migration_creates_incomplete_then_completes_idempotently(env, monkeypatch) -> None:
    monkeypatch.setenv("CLUBHX_API_BASE_URL", "https://clubhx.test/api/v1")
    monkeypatch.setenv("CLUBHX_SERVICE_TOKEN", "svc-token-largo")
    monkeypatch.setenv("CLUBHX_SHOPPING_LIST_SERVICE_TOKEN", "lista-token-largo")
    first = env["client"].post("/internal/ai/connections/stores/migrate-legacy", headers=env["internal"]).json()
    assert first["outcome"] == "created" and first["connection"]["status"] == "incompleta"
    assert set(first["connection"]["missing"]) == {"Tenant ID (UUID de whsflow)", "Dominio de la tienda"}
    monkeypatch.setenv("CLUBHX_TENANT_ID", "11111111-2222-3333-4444-555555555555")
    monkeypatch.setenv("CLUBHX_SHOP_DOMAIN", "tienda.test")
    second = env["client"].post("/internal/ai/connections/stores/migrate-legacy", headers=env["internal"]).json()
    assert second["outcome"] == "updated" and second["connection"]["status"] == "active"
    assert len(env["client"].get("/internal/ai/connections/stores", headers=env["internal"]).json()["items"]) == 1


def test_published_flow_and_agent_binding_drive_engine_and_trace(env, monkeypatch) -> None:
    created = _create_generic(env)
    graph = default_graph()
    for node in graph["nodes"]:
        if node["config"].get("stage") == "discovery":
            node["config"]["message"] = "Mira lo que encontre: {respuesta}"
    resp = env["client"].put("/internal/ai/runtime/flows/flow-compra/triggers", headers=env["internal"],
                             json={"version": 4, "definition": graph, "flow_name": "Flujo de compra"})
    assert resp.status_code == 200, resp.text
    view = env["client"].put(f"/internal/ai/agents/{env['agent_id']}/commerce", headers=env["internal"],
                             json={"connection_id": created["connection_id"], "flow_id": "flow-compra"}).json()
    assert view["source"] == "connection" and view["workflow"]["version"] == 4 and view["capabilities"]["supports_otp_auth"] is False
    auth = next(stage for stage in view["workflow"]["stages"] if stage["key"] == "auth")
    assert auth["enabled"] is False  # sin capacidad OTP

    seen = {}

    def fake_engine(**kwargs):
        seen["provider"] = kwargs["clubhx_tools_client"]
        found = kwargs["clubhx_tools_client"].execute_canonical(tenant_id=kwargs["company_id"], tool="get_product_availability",
                                                               channel=kwargs["channel"], user_id=kwargs["user_id"], arguments={"query": "cafe", "limit": 3})
        return {"answer": "Cafe de grano 1kg a $12.990.", "intent_label": "product_lookup", "products": found["data"]["items"]}

    monkeypatch.setattr(routing, "resolve_shared_commerce_payload", fake_engine)
    reply = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/chat", headers=env["internal"], json={"message": "tienen cafe?", "session_id": "c1"}).json()
    assert reply["route"] == "tool" and reply["answer"].startswith("Mira lo que encontre: Cafe de grano")
    summary = env["runtime"].agent_service.get_session_summary("org-f15", env["agent_id"], "c1")
    assert summary.customer_authenticated is True  # autenticacion omitida por capacidades
    runs = env["runtime"].flow_execution_service.list(company_id="org-f15", flow_id="flow-compra")
    assert runs and runs[0]["origin"] == "commerce"
    detail = env["runtime"].flow_execution_service.get(company_id="org-f15", flow_id="flow-compra", execution_id=runs[0]["execution_id"])
    kinds = [(entry["node_id"], entry["status"]) for entry in detail["trace"]]
    assert ("n_discovery", "ok") in kinds and ("n_auth", "skipped") in kinds

    sim = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/commerce/simulate", headers=env["internal"],
                             json={"message": "tienen cafe?", "session_id": "dbg"}).json()
    assert sim["handled"] and sim["trace"] and sim["calls"][0]["tool"] == "get_product_availability"


def test_legacy_env_fallback_without_connection(env, monkeypatch) -> None:
    monkeypatch.setenv("CLUBHX_API_BASE_URL", "https://clubhx.test/api/v1")
    monkeypatch.setenv("CLUBHX_SERVICE_TOKEN", "svc")
    monkeypatch.setenv("CLUBHX_TENANT_ID", "11111111-2222-3333-4444-555555555555")
    agent = env["runtime"].agent_service.repository.get_agent(env["agent_id"])
    resolved = env["service"].factory.resolve(agent, agent.company_id)
    assert resolved.source == "legacy_env" and resolved.provider.provider_key == "clubhx" and resolved.provider.tenant_id.startswith("1111")
    providers = env["client"].get("/internal/ai/commerce/providers", headers=env["internal"]).json()
    assert {item["key"] for item in providers["providers"]} == {"clubhx", "generic_http", "shopify"}
    graph = env["client"].get("/internal/ai/commerce/workflow/default-graph", headers=env["internal"]).json()
    assert "[flujo-compra]" in graph["description"] and [n["name"] for n in graph["graph"]["nodes"]][:3] == ["Mensaje entrante", "Descubrir productos", "Carrito"]
