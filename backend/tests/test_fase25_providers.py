"""Fase 25: un flujo de compra por proveedor, identidad visual del registro y migracion de flujos genericos heredados."""

from __future__ import annotations

from test_fase18_agent_tools import _load_app15, _setup_agent, _tmp_db  # noqa: E402
from test_fase22_commerce import GENERIC_MAPPINGS, MockShop  # noqa: E402

from clasificacion_langchain.api.routes.commerce import _workflow_package  # noqa: E402
from clasificacion_langchain.commerce.domain.workflow import default_graph, workflow_from_graph  # noqa: E402
from clasificacion_langchain.commerce.infrastructure.workflow_repository import SqliteWorkflowDefinitionRepository  # noqa: E402

import pytest  # noqa: E402


def test_every_provider_declares_its_own_workflow_and_brand() -> None:
    from clasificacion_langchain.commerce.providers import registry

    for spec in registry.all_specs():
        package = _workflow_package(spec.key)
        assert package["marker"] == f"[flujo-compra:{spec.key}]" and package["name"].startswith("Flujo de compra · ")
        assert package["brand"]["color"].startswith("#") and package["brand"]["icon"].startswith("pi-") and package["brand"]["label"] == spec.label
        assert package["graph"]["nodes"][0]["config"]["commerce_provider"] == spec.key
    clubhx = _workflow_package("clubhx")
    assert clubhx["name"] == "Flujo de compra · ClubHx"
    # Mismas etapas que el generico: nada queda apagado en el grafo (las capacidades se aplican en ejecucion).
    assert all(node["config"].get("enabled", True) for node in clubhx["graph"]["nodes"][1:])
    generic = _workflow_package("generic_http")
    assert generic["name"] == "Flujo de compra · API genérica" and all(node["config"].get("enabled", True) for node in generic["graph"]["nodes"][1:])
    assert workflow_from_graph(generic["graph"]).public()["stages"] == workflow_from_graph(default_graph()).public()["stages"]


def test_republish_keeps_migrated_provider() -> None:
    repo = SqliteWorkflowDefinitionRepository(_tmp_db())
    repo.save_published(flow_id="f", company_id="c", org_id="o", version=1, graph=default_graph(), flow_name="Flujo de compra")
    repo.set_provider(flow_id="f", company_id="c", provider_key="clubhx", flow_name="Flujo de compra · ClubHx")
    repo.save_published(flow_id="f", company_id="c", org_id="o", version=2, graph=default_graph(), flow_name="Flujo de compra · ClubHx")
    assert repo.list(company_id="c", org_id="o")[0]["provider_key"] == "clubhx"
    assert repo.get(company_id="c", org_id="o", flow_id=None, provider_key="clubhx").version == 2


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    client = _load_app15(monkeypatch, _tmp_db())
    headers, internal, agent_id, org_id = _setup_agent(client)
    runtime = client.app.state.runtime
    service = runtime.agent_service.commerce()
    service.stores.transport = MockShop().transport()
    return {"client": client, "internal": internal, "agent_id": agent_id, "service": service}


def _publish_generic(env, flow_id: str) -> None:
    resp = env["client"].put(f"/internal/ai/runtime/flows/{flow_id}/triggers", headers=env["internal"],
                             json={"version": 1, "definition": default_graph(), "flow_name": "Flujo de compra"})
    assert resp.status_code == 200, resp.text


def _store(env, provider: str = "generic_http") -> dict:
    resp = env["client"].post("/internal/ai/connections/stores", headers=env["internal"], json={
        "provider_key": provider, "label": "Tienda", "base_url": "https://shop.test/v1",
        "config": {"auth_type": "bearer", "tool_mappings": GENERIC_MAPPINGS}, "secrets": {"auth_token": "secreto-largo-123"}})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _migrate(env) -> list[dict]:
    resp = env["client"].post("/internal/ai/commerce/workflows/migrate-legacy", headers=env["internal"])
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


def test_migration_unbound_without_store_stays_without_provider_then_single_store_assigns(env) -> None:
    _publish_generic(env, "legacy")
    # Agente vinculado al flujo pero sin tienda (caso del PC del usuario): queda "Sin proveedor".
    env["client"].put(f"/internal/ai/agents/{env['agent_id']}/commerce", headers=env["internal"], json={"flow_id": "legacy"})
    first = _migrate(env)
    assert first == [{"flow_id": "legacy", "provider_key": None, "provider_label": None, "name": "Flujo de compra · Sin proveedor",
                      "marker": "[flujo-compra]"}]
    assert _migrate(env) == first  # idempotente
    _store(env)  # una sola tienda en el tenant -> se asigna a ese proveedor
    second = _migrate(env)
    assert second[0]["provider_key"] == "generic_http" and second[0]["marker"] == "[flujo-compra:generic_http]"
    assert second[0]["name"] == "Flujo de compra · API genérica"
    assert _migrate(env) == []  # ya no es generico
    listed = env["client"].get("/internal/ai/commerce/workflows", headers=env["internal"]).json()
    assert listed["items"][0]["provider_key"] == "generic_http" and listed["brands"]["generic_http"]["color"].startswith("#")
    assert listed["brands"][""]["label"] == "Sin proveedor"


def test_migration_bound_store_wins_and_existing_provider_flow_is_not_duplicated(env) -> None:
    store = _store(env)
    _store(env)  # dos tiendas: la regla de "unica tienda" no aplica
    _publish_generic(env, "legacy")
    env["client"].put(f"/internal/ai/agents/{env['agent_id']}/commerce", headers=env["internal"],
                      json={"flow_id": "legacy", "connection_id": store["connection_id"]})
    assert _migrate(env)[0]["provider_key"] == "generic_http"
    _publish_generic(env, "otro-legacy")  # otro generico: el proveedor ya tiene flujo -> queda sin proveedor
    assert _migrate(env) == [{"flow_id": "otro-legacy", "provider_key": None, "provider_label": None,
                              "name": "Flujo de compra · Sin proveedor", "marker": "[flujo-compra]"}]
    foreign = {**env["internal"], "X-Company-Id": "otra-empresa"}
    assert env["client"].post("/internal/ai/commerce/workflows/migrate-legacy", headers=foreign).json()["items"] == []


def test_brands_endpoint_and_provider_public(env) -> None:
    brands = env["client"].get("/internal/ai/commerce/providers/brands", headers=env["internal"]).json()["brands"]
    assert set(brands) == {"", "clubhx", "generic_http", "shopify"} and brands["shopify"]["monogram"] == "S"
    providers = env["client"].get("/internal/ai/commerce/providers", headers=env["internal"]).json()["providers"]
    assert all(item["has_workflow"] and item["brand"]["color"].startswith("#") for item in providers)
