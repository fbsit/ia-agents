"""Historial de versiones de la configuracion del agente: registro al guardar, diff, comparar, restaurar y aislamiento."""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_fase18_agent_tools import _load_app15, _setup_agent, _tmp_db  # noqa: E402

from clasificacion_langchain.agents.versions import AgentVersionService, AgentVersionStore, diff_snapshots  # noqa: E402


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    client = _load_app15(monkeypatch, _tmp_db())
    _, internal, agent_id, _ = _setup_agent(client)
    base = f"/internal/ai/agents/{agent_id}"
    return {"client": client, "internal": internal, "base": base}


def _versions(env) -> dict:
    resp = env["client"].get(env["base"] + "/versions", headers=env["internal"])
    assert resp.status_code == 200, resp.text
    return resp.json()


def _patch(env, **fields) -> None:
    resp = env["client"].patch(env["base"], headers=env["internal"], json=fields)
    assert resp.status_code == 200, resp.text


def test_saving_the_agent_records_baseline_and_new_version_with_diff(env) -> None:
    _patch(env, objective="Atender consultas de clientes con precision")
    data = _versions(env)
    numbers = [item["number"] for item in data["versions"]]
    assert numbers == [2, 1]
    assert data["versions"][0]["source"] == "agent" and data["versions"][0]["changed_sections"] == ["Agente"]
    assert data["versions"][1]["source"] == "baseline"
    assert data["current_matches_latest"] is True

    detail = env["client"].get(env["base"] + "/versions/2", headers=env["internal"]).json()
    change = next(c for c in detail["changes"] if c["field"] == "objective")
    assert change["after"] == "Atender consultas de clientes con precision" and change["before"] != change["after"]
    assert detail["restore_changes"] == []  # es la version vigente


def test_saving_the_same_config_does_not_add_a_version(env) -> None:
    _patch(env, tone="cercano y claro")
    _patch(env, tone="cercano y claro")
    assert [item["number"] for item in _versions(env)["versions"]] == [2, 1]


def test_each_section_is_versioned(env) -> None:
    client, internal, base = env["client"], env["internal"], env["base"]
    assert client.put(base + "/budget", headers=internal, json={"enabled": True, "monthly_limit_usd": 12}).status_code == 200
    config = client.get(base + "/memory/config", headers=internal).json()["config"]
    config["mode"] = "off" if config.get("mode") != "off" else "session"
    assert client.put(base + "/memory/config", headers=internal, json={"config": config}).status_code == 200
    versions = _versions(env)["versions"]
    assert [v["changed_sections"] for v in versions[:2]] == [["Memoria"], ["Tope de gasto"]]
    detail = client.get(base + f"/versions/{versions[1]['number']}", headers=internal).json()
    assert {(c["field"], c["after"]) for c in detail["changes"]} >= {("enabled", True), ("monthly_limit_usd", 12.0)}


def test_restore_applies_old_config_and_creates_a_new_version(env) -> None:
    client, internal, base = env["client"], env["internal"], env["base"]
    _patch(env, objective="Objetivo uno para la prueba", tone="formal")
    client.put(base + "/budget", headers=internal, json={"enabled": True, "monthly_limit_usd": 5})
    _patch(env, objective="Objetivo dos para la prueba", tone="relajado")
    before = client.get(base + "/versions/2", headers=internal).json()
    assert {c["field"] for c in before["restore_changes"]} >= {"objective", "tone", "enabled", "monthly_limit_usd"}

    result = client.post(base + "/versions/2/restore", headers=internal).json()
    assert result["restored_from"] == 2 and result["failed"] == [] and result["new_number"] == 5
    agent = client.get(base + "/versions/5", headers=internal).json()["snapshot"]["agent"]
    assert (agent["objective"], agent["tone"]) == ("Objetivo uno para la prueba", "formal")
    runtime_agent = client.app.state.runtime.agent_service.repository.get_agent(base.rsplit("/", 1)[1])
    assert runtime_agent.objective == "Objetivo uno para la prueba"
    budget = client.get(base + "/budget", headers=internal).json()["settings"]
    assert budget["enabled"] is False
    latest = _versions(env)["versions"][0]
    assert latest["source"] == "restore" and latest["note"] == "Restaurada desde v2"

    compare = client.get(base + "/versions/compare", headers=internal, params={"from_v": 2, "to_v": 5}).json()
    assert compare["changes"] == []


def test_versions_are_isolated_by_tenant_and_unknown_numbers_404(env) -> None:
    client, internal, base = env["client"], env["internal"], env["base"]
    _patch(env, tone="neutral")
    foreign = {**internal, "X-Company-Id": "otra-empresa"}
    assert client.get(base + "/versions", headers=foreign).status_code in {403, 404}
    assert client.post(base + "/versions/1/restore", headers=foreign).status_code in {403, 404}
    assert client.get(base + "/versions/99", headers=internal).status_code == 404


def test_a_failing_section_does_not_block_the_others() -> None:
    db = Path(tempfile.gettempdir()) / f"versions_{uuid4().hex}.sqlite"
    service = AgentVersionService(AgentVersionStore(db))
    state = {"a": {"x": 1}, "b": {"y": 1}}

    def broken(_agent, _data, _user):
        raise ValueError("flujo ya no publicado")

    service.register("agent", lambda _a: dict(state["a"]), lambda _a, data, _u: state.__setitem__("a", dict(data)))
    service.register("tools", lambda _a: dict(state["b"]), broken)
    agent = SimpleNamespace(agent_id="ag", company_id="acme", org_id="o")
    service.track(agent, "agent", "u", lambda: state.__setitem__("a", {"x": 2}))
    service.track(agent, "tools", "u", lambda: state.__setitem__("b", {"y": 2}))
    result = service.restore(agent, 1, "u")
    assert state["a"] == {"x": 1}
    assert result["applied"] == ["Agente"] and result["failed"][0]["section_label"] == "Herramientas"
    assert "flujo ya no publicado" in result["failed"][0]["error"]


def test_diff_ignores_volatile_fields_and_lists_changes_by_section() -> None:
    before = {"agent": {"tone": "a"}, "tools": {"flows": []}}
    after = {"agent": {"tone": "b"}, "tools": {"flows": ["f1"]}}
    changes = diff_snapshots(before, after)
    assert [(c["section_label"], c["field"]) for c in changes] == [("Agente", "tone"), ("Herramientas", "flows")]
