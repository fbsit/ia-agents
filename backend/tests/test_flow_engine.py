from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from clasificacion_langchain.flows import (  # noqa: E402
    FlowEngine,
    FlowServices,
    FlowValidationError,
    RunOptions,
    execute_single_skill,
    parse_graph,
)
from clasificacion_langchain.flows.runtime import normalize_skills  # noqa: E402
from clasificacion_langchain.flows.templating import TemplateScope, render_string, render_value  # noqa: E402


def _services(**kwargs) -> FlowServices:
    base = {"company_id": "c1", "org_id": "o1", "user_id": "u1"}
    base.update(kwargs)
    return FlowServices(**base)


def _engine(services: FlowServices | None = None) -> FlowEngine:
    return FlowEngine(services or _services(), sleep=lambda _: None)


def _node(node_id, node_type, name=None, x=0, **config):
    return {"id": node_id, "type": node_type, "name": name or node_id, "position": {"x": x, "y": 0}, "config": config}


def _edge(source, target, handle=None):
    edge = {"id": f"{source}-{target}", "source": source, "target": target}
    if handle:
        edge["sourceHandle"] = handle
    return edge


def _by_id(result):
    return {item["node_id"]: item for item in result["trace"]}


def _agent_runner(calls):
    def runner(agent_id, message, channel, session_id):
        calls.append({"agent_id": agent_id, "message": message, "channel": channel, "session_id": session_id})
        return {"answer": f"respuesta a {message}", "sources": ["faq.md"] if "envio" in message else [], "agent_id": agent_id}

    return runner


SUPPORT_GRAPH = {
    "nodes": [
        _node("t", "trigger.chat", "Chat", x=0),
        _node("a", "agent.rag", "Agente", x=200, agent_id="ag1", message="{{ $input.message }}"),
        _node("g", "logic.guardrail", "Guardrail", x=400, text="{{ $node['Agente'].output.answer }}", max_length=500),
        _node("i", "logic.if", "Tiene fuentes", x=600, left="{{ $node['Agente'].output.sources }}", op="exists"),
        _node("e", "logic.end", "Fin", x=800, response={"answer": "{{ $node['Agente'].output.answer }}"}),
        _node("h", "logic.handoff", "Humano", x=800, reason="Sin fuentes para: {{ $node['Chat'].output.message }}"),
    ],
    "edges": [
        _edge("t", "a"),
        _edge("a", "g"),
        _edge("g", "i"),
        _edge("i", "e", "true"),
        _edge("i", "h", "false"),
    ],
}


# ------------------------------------------------------------------ templating
def test_templating_resolves_node_input_and_types():
    scope = TemplateScope(
        nodes_by_key={"Webhook": {"output": {"customer_id": "cus_1", "items": [{"sku": "A"}], "n": 3}}},
        current_input={"message": "hola"},
        execution={"id": "fx_1", "input": {"x": 1}},
    )
    assert render_string("{{ $node['Webhook'].output.customer_id }}", scope) == "cus_1"
    assert render_string('{{ $node["Webhook"].output.items[0].sku }}', scope) == "A"
    assert render_string("{{ $node['Webhook'].output.n }}", scope) == 3
    assert render_string("Cliente {{ $node['Webhook'].output.customer_id }} dice {{ $input.message }}", scope) == "Cliente cus_1 dice hola"
    assert render_string("{{ $node['Webhook'].output.items.length }}", scope) == 1
    assert render_string("{{ $input.nope }}", scope) is None
    assert render_value({"a": ["{{ $execution.input.x }}"]}, scope) == {"a": [1]}


def test_templating_unknown_node_is_reported_by_validation():
    graph = {"nodes": [_node("t", "trigger.webhook", "Webhook"), _node("i", "logic.if", left="{{ $node['Otro'].output.x }}", op="exists")], "edges": [_edge("t", "i")]}
    with pytest.raises(FlowValidationError) as exc:
        parse_graph(graph)
    assert "Otro" in str(exc.value)


# ------------------------------------------------------------------ validation
def test_cycle_is_rejected():
    graph = {
        "nodes": [_node("t", "trigger.webhook"), _node("a", "logic.guardrail"), _node("b", "logic.guardrail")],
        "edges": [_edge("t", "a"), _edge("a", "b"), _edge("b", "a")],
    }
    with pytest.raises(FlowValidationError) as exc:
        parse_graph(graph)
    assert "ciclo" in str(exc.value)


def test_if_edges_require_handles_and_unknown_types_rejected():
    with pytest.raises(FlowValidationError):
        parse_graph({"nodes": [_node("i", "logic.if", left=1, op="exists"), _node("e", "logic.end")], "edges": [_edge("i", "e")]})
    with pytest.raises(FlowValidationError):
        parse_graph({"nodes": [_node("x", "logic.magic")], "edges": []})


# ------------------------------------------------------------------ branching
def test_if_branching_true_path_skips_false_branch():
    calls = []
    result = _engine(_services(agent_runner=_agent_runner(calls))).run(SUPPORT_GRAPH, {"message": "costo de envio"})
    trace = _by_id(result)
    assert result["status"] == "completed"
    assert [trace[n]["status"] for n in "tagie"] == ["ok"] * 5
    assert trace["h"]["status"] == "skipped"
    assert trace["i"]["output"]["branch"] == "true"
    assert result["output"] == {"answer": "respuesta a costo de envio"}
    assert calls[0]["message"] == "costo de envio"
    assert calls[0]["agent_id"] == "ag1"


def test_if_false_branch_hands_off():
    result = _engine(_services(agent_runner=_agent_runner([]))).run(SUPPORT_GRAPH, {"message": "hola"})
    trace = _by_id(result)
    assert result["status"] == "handoff"
    assert trace["e"]["status"] == "skipped"
    assert trace["h"]["status"] == "ok"
    assert result["output"]["handoff"] is True
    assert result["output"]["reason"] == "Sin fuentes para: hola"


def test_guardrail_blocks_branch():
    graph = json.loads(json.dumps(SUPPORT_GRAPH))
    graph["nodes"][2]["config"]["forbidden_terms"] = ["respuesta"]
    result = _engine(_services(agent_runner=_agent_runner([]))).run(graph, {"message": "envio"})
    trace = _by_id(result)
    assert result["status"] == "blocked"
    assert trace["g"]["status"] == "blocked"
    assert trace["g"]["output"]["passed"] is False
    assert all(trace[n]["status"] == "skipped" for n in "ieh")


def test_error_skips_downstream_and_fails():
    def broken(**_):
        raise RuntimeError("indice no disponible")

    result = _engine(_services(agent_runner=broken)).run(SUPPORT_GRAPH, {"message": "x"})
    trace = _by_id(result)
    assert result["status"] == "failed"
    assert "indice no disponible" in trace["a"]["error"]
    assert all(trace[n]["status"] == "skipped" for n in "gieh")
    assert result["error"].startswith("Agente:")


# ------------------------------------------------------------ timeout / retry
def test_timeout_and_retries_with_backoff():
    sleeps = []
    attempts = []

    def slow(**_):
        attempts.append(1)
        time.sleep(0.5)
        return {"answer": "tarde"}

    graph = {
        "nodes": [_node("t", "trigger.chat", "Chat"), _node("a", "agent.rag", "Agente", agent_id="ag", message="{{ $input.message }}", timeout_ms=100, retries=2, retry_backoff_ms=50)],
        "edges": [_edge("t", "a")],
    }
    engine = FlowEngine(_services(agent_runner=slow), sleep=sleeps.append)
    result = engine.run(graph, {"message": "hola"})
    entry = _by_id(result)["a"]
    assert result["status"] == "failed"
    assert entry["attempts"] == 3
    assert "Tiempo de espera agotado (100 ms)" in entry["error"]
    assert "tras 3 intentos" in entry["error"]
    assert sleeps == [0.05, 0.1]


def test_retry_succeeds_on_second_attempt():
    state = {"n": 0}

    def flaky(**_):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("fallo transitorio")
        return {"answer": "ok", "sources": []}

    graph = {
        "nodes": [_node("t", "trigger.chat", "Chat"), _node("a", "agent.rag", "Agente", agent_id="ag", message="{{ $input.message }}", retries=1)],
        "edges": [_edge("t", "a")],
    }
    result = _engine(_services(agent_runner=flaky)).run(graph, {"message": "hola"})
    entry = _by_id(result)["a"]
    assert result["status"] == "completed"
    assert entry["attempts"] == 2
    assert entry["attempt_errors"] == ["RuntimeError: fallo transitorio"]


# ------------------------------------------------------------- pause / pinned
def test_pause_and_continue_with_pinned_outputs():
    calls = []
    engine = _engine(_services(agent_runner=_agent_runner(calls)))
    step1 = engine.run(SUPPORT_GRAPH, {"message": "envio"}, RunOptions(stop_after_node_id="t"))
    assert step1["status"] == "paused"
    assert [item["node_id"] for item in step1["trace"]] == ["t"]
    assert step1["pending_node_ids"] == ["a", "g", "i", "e", "h"]

    pinned = {item["node_id"]: item["output"] for item in step1["trace"]}
    step2 = engine.run(SUPPORT_GRAPH, {"message": "envio"}, RunOptions(stop_after_node_id="a", pinned_outputs=pinned))
    assert step2["status"] == "paused"
    assert _by_id(step2)["t"].get("pinned") is True
    assert len(calls) == 1

    pinned = {item["node_id"]: item["output"] for item in step2["trace"]}
    step3 = engine.run(SUPPORT_GRAPH, {"message": "envio"}, RunOptions(stop_after_node_id="g", pinned_outputs=pinned))
    assert _by_id(step3)["a"]["pinned"] is True
    assert len(calls) == 1  # el agente no se vuelve a llamar
    assert step3["status"] == "paused"

    pinned = {item["node_id"]: item["output"] for item in step3["trace"]}
    final = engine.run(SUPPORT_GRAPH, {"message": "envio"}, RunOptions(pinned_outputs=pinned))
    assert final["status"] == "completed"
    assert len(calls) == 1


def test_pause_on_skipped_target_advances_to_next_executed_node():
    pinned = {"t": {"message": "hola", "channel": "flow"}, "a": {"answer": "x", "sources": []}, "g": {"passed": True, "violations": [], "text": "x", "text_length": 1}, "i": {"result": False, "branch": "false"}}
    result = _engine().run(SUPPORT_GRAPH, {"message": "hola"}, RunOptions(stop_after_node_id="e", pinned_outputs=pinned))
    trace = _by_id(result)
    assert trace["e"]["status"] == "skipped"
    assert trace["h"]["status"] == "ok"
    assert result["status"] == "handoff"


# ------------------------------------------------------------------ skill.http
def _skill_services(handler):
    skills = normalize_skills(
        {
            "sk1": {
                "name": "consultar-stock",
                "version": 2,
                "definition": json.dumps(
                    {
                        "type": "http",
                        "method": "GET",
                        "url": "https://api.test/v1/inventario/{sku}",
                        "headers": {"X-Sku": "{{sku}}"},
                        "input_schema": {"type": "object", "properties": {"sku": {"type": "string"}, "bodega": {"type": "string"}}, "required": ["sku"]},
                    }
                ),
            },
            "sk2": {"name": "crear", "version": 1, "definition": {"type": "http", "method": "POST", "url": "https://api.test/v1/tickets", "input_schema": {"required": ["asunto"]}}},
        }
    )
    return _services(skills=skills, http_transport=httpx.MockTransport(handler))


def test_skill_http_maps_variables_path_query_and_headers():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["header"] = request.headers.get("X-Sku")
        return httpx.Response(200, json={"sku": "A 1", "stock": 7})

    graph = {
        "nodes": [
            _node("w", "trigger.webhook", "Webhook"),
            _node("s", "skill.http", "Stock", skill_id="sk1", mapping={"sku": "{{ $node['Webhook'].output.sku }}", "bodega": "{{ $input.bodega }}"}),
        ],
        "edges": [_edge("w", "s")],
    }
    result = _engine(_skill_services(handler)).run(graph, {"sku": "A 1", "bodega": "centro"})
    entry = _by_id(result)["s"]
    assert result["status"] == "completed"
    assert seen["url"] == "https://api.test/v1/inventario/A%201?bodega=centro"
    assert seen["header"] == "A 1"
    assert entry["output"]["status_code"] == 200
    assert entry["output"]["json"] == {"sku": "A 1", "stock": 7}


def test_skill_http_error_status_and_connection_retry():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    graph = {
        "nodes": [_node("w", "trigger.webhook", "Webhook"), _node("s", "skill.http", "Ticket", skill_id="sk2", mapping={"asunto": "{{ $input.asunto }}"}, retries=2)],
        "edges": [_edge("w", "s")],
    }
    result = _engine(_skill_services(handler)).run(graph, {"asunto": "demora"})
    entry = _by_id(result)["s"]
    assert result["status"] == "failed"
    assert entry["attempts"] == 3
    assert "No se pudo conectar" in entry["error"]

    def not_found(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "no existe"})

    result = _engine(_skill_services(not_found)).run(graph, {"asunto": "demora"})
    entry = _by_id(result)["s"]
    assert entry["attempts"] == 1  # 4xx no se reintenta
    assert entry["output"]["status_code"] == 404
    assert "HTTP 404" in entry["error"]


def test_skill_missing_required_param_and_unpublished_skill():
    graph = {
        "nodes": [_node("w", "trigger.webhook", "Webhook"), _node("s", "skill.http", "Ticket", skill_id="sk2", mapping={})],
        "edges": [_edge("w", "s")],
    }
    result = _engine(_skill_services(lambda r: httpx.Response(200))).run(graph, {})
    assert "asunto" in _by_id(result)["s"]["error"]
    graph["nodes"][1]["config"]["skill_id"] = "no-publicada"
    result = _engine(_skill_services(lambda r: httpx.Response(200))).run(graph, {})
    assert "no esta publicada" in _by_id(result)["s"]["error"]


def test_execute_single_skill_uses_input_as_parameters():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json=json.loads(request.content))

    result = execute_single_skill(_skill_services(handler), "sk2", {"asunto": "hola"})
    assert result["status"] == "completed"
    assert result["output"]["status_code"] == 201
    assert result["output"]["json"] == {"asunto": "hola"}


def test_skill_prompt_uses_llm_runner():
    services = _services(
        skills=normalize_skills({"p1": {"name": "resumen", "version": 1, "definition": {"type": "prompt", "template": "Resume: {{message}}"}}}),
        llm_runner=lambda prompt: {"text": prompt.upper()},
    )
    graph = {"nodes": [_node("w", "trigger.webhook", "Webhook"), _node("p", "skill.prompt", "Resumen", skill_id="p1", mapping={"message": "{{ $input.m }}"})], "edges": [_edge("w", "p")]}
    result = _engine(services).run(graph, {"m": "abc"})
    assert _by_id(result)["p"]["output"]["text"] == "RESUME: ABC"
