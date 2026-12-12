"""Fase 19: consultas sueltas / acciones via flujos, limites por herramienta y tarjetas."""

from __future__ import annotations

import json

import pytest

from test_fase16_connectors import _gmail_message  # noqa: E402
from test_fase18_agent_tools import _bind_standard, _chat, _connect_google, _enable, _llm, _publish_tool_flow, env  # noqa: E402,F401

from clasificacion_langchain.agents.tool_policies import ToolUsageStore, normalize_display, render_template  # noqa: E402
from clasificacion_langchain.flows import FlowEngine, FlowServices, parse_graph  # noqa: E402
from clasificacion_langchain.flows.standard_actions import STANDARD_ACTIONS, standard_flow  # noqa: E402
from clasificacion_langchain.flows.tool_registry import WRITE_TYPES  # noqa: E402


def _put_tools(ctx, **payload):
    return ctx["client"].put(f"/internal/ai/agents/{ctx['agent_id']}/tools", headers=ctx["internal"], json=payload)


# ---------------------------------------------------------- acciones / enlace


def test_every_write_action_has_a_standard_flow_with_the_same_shape() -> None:
    assert set(STANDARD_ACTIONS) == set(WRITE_TYPES)
    for action in WRITE_TYPES:
        flow = standard_flow(action, "conn_x")
        graph = parse_graph(flow["graph"])
        assert [node.type for node in graph.nodes] == ["trigger.agent_tool", "logic.policy", action, "logic.end"]
        assert flow["graph"]["nodes"][0]["config"]["action"] == action and flow["graph"]["nodes"][2]["config"]["connection_id"] == "conn_x"
        assert standard_flow(action, "conn_x") == flow  # determinista (idempotencia del aprovisionamiento)
        assert flow["marker"] in flow["description"] and flow["name"].startswith("Accion · ")


def test_save_rejects_unbound_writes_and_incompatible_bindings(env) -> None:
    conn = _connect_google(env)
    raw = _put_tools(env, connector_tools=["gmail.send"], connections={"gmail": conn})
    assert raw.status_code == 400 and "no se habilitan sueltas" in raw.json()["detail"]
    _publish_tool_flow(env)  # consultar_pedido: lectura, sin etiqueta de accion
    bad = _put_tools(env, bindings={"gmail.send": "flow-pedidos"}, connections={"gmail": conn})
    assert bad.status_code == 400 and "no es compatible" in bad.json()["detail"]
    ok = _put_tools(env, bindings=_bind_standard(env, "gmail.send", conn), connector_tools=["gmail.search"], connections={"gmail": conn})
    assert ok.status_code == 200, ok.text
    assert ok.json()["config"]["bindings"] == {"gmail.send": "std-gmail-send"}
    # Configuracion antigua con escrituras sueltas: queda marcada y no se ofrece al LLM.
    agent = env["runtime"].agent_service.repository.get_agent(env["agent_id"])
    env["runtime"].connection_service.store.save_agent_tools(
        agent_id=agent.agent_id, company_id=agent.company_id, org_id=agent.org_id,
        config={"connector_tools": ["gmail.search", "google.calendar.create_event"], "connections": {"gmail": conn}}, user_id="legacy")
    view = env["client"].get(f"/internal/ai/agents/{env['agent_id']}/tools", headers=env["internal"]).json()
    assert view["config"]["unbound_writes"] == ["google.calendar.create_event"] and view["active_tools"] == ["gmail_search"]


def test_standard_graphs_endpoint_is_tenant_scoped(env) -> None:
    mine = _connect_google(env)
    foreign = _connect_google(env, nonce="nf", company="otra", org="otra-org")
    bad = env["client"].post("/internal/ai/standard-actions/graphs", headers=env["internal"], json={"connections": {"gmail": foreign}})
    assert bad.status_code == 400 and "no valida para este tenant" in bad.json()["detail"]
    ok = env["client"].post("/internal/ai/standard-actions/graphs", headers=env["internal"], json={"connections": {"gmail": mine}}).json()
    assert {item["action"] for item in ok["items"]} == {a for a in WRITE_TYPES if not a.startswith("slack.")}
    assert {item["action"] for item in ok["skipped"]} == {"slack.post_message", "slack.reply_thread"}
    assert all(item["graph"]["nodes"][2]["config"]["connection_id"] == mine for item in ok["items"])


def test_policy_node_blocks_disallowed_recipients() -> None:
    graph = standard_flow("gmail.send", "c1")["graph"]
    graph["nodes"][1]["config"]["allowed_recipients"] = ["@miempresa.cl"]
    result = FlowEngine(FlowServices(company_id="c", org_id="o", user_id="u"), sleep=lambda _: None).run(
        graph, {"to": "x@otro.cl", "subject": "s", "body": "b"})
    assert result["status"] == "blocked" and "no permitidos" in result["error"]
    assert result["trace"][2]["status"] == "skipped"  # la accion nunca corre


# --------------------------------------------------------------- limites


def test_limits_per_conversation_per_day_and_persistence(env, monkeypatch) -> None:
    conn = _connect_google(env)
    env["apis"].messages = {"m1": _gmail_message("m1")}
    _enable(env, connector_tools=["gmail.search"], connections={"gmail": conn},
            limits={"gmail.search": {"per_conversation": 1, "per_day": 2, "max_results": 3}})
    call = ("gmail_search", {"query": "is:unread", "max_results": 40})
    llm = _llm(env, monkeypatch, [{"calls": [call]}, {"text": "uno"}, {"calls": [call]}, {"text": "dos"}, {"calls": [call]}, {"text": "tres"},
                                  {"calls": [call]}, {"text": "cuatro"}])
    first = _chat(env, "busca", session="c1")
    assert first["tool_calls"][0]["status"] == "ok"
    list_call = [r for r in env["apis"].calls if r.url.path.endswith("/messages") and r.method == "GET"][0]
    assert list_call.url.params["maxResults"] == "3"  # tope del argumento
    second = _chat(env, "otra vez", session="c1")
    assert second["tool_calls"][0]["status"] == "limited" and "Limite por conversacion alcanzado para gmail_search (1/1)" in second["tool_calls"][0]["error"]
    assert "Rechazado por limite" in [m for m in llm.requests[3]["messages"] if m["role"] == "tool"][0]["content"]
    assert _chat(env, "busca", session="c2")["tool_calls"][0]["status"] == "ok"
    fourth = _chat(env, "busca", session="c3")
    assert "Limite diario alcanzado para gmail_search (2/2)" in fourth["tool_calls"][0]["error"]
    reopened = ToolUsageStore(env["runtime"].connection_service.store.db_path)
    assert reopened.today(env["agent_id"]) == {"gmail.search": 2}
    view = env["client"].get(f"/internal/ai/agents/{env['agent_id']}/tools", headers=env["internal"]).json()
    assert view["usage_today"] == {"gmail.search": 2}


def test_recipient_allowlist_blocks_before_confirmation(env, monkeypatch) -> None:
    conn = _connect_google(env)
    _enable(env, bindings=_bind_standard(env, "gmail.send", conn), connections={"gmail": conn},
            limits={"gmail.send": {"allowed_recipients": ["@miempresa.cl"], "max_recipients": 2}})
    _llm(env, monkeypatch, [{"calls": [("enviar_correo", {"to": "fuera@otro.cl", "subject": "Hola", "body": "x"})]}, {"text": "No puedo enviar a ese destinatario."},
                            {"calls": [("enviar_correo", {"to": "ana@miempresa.cl", "subject": "Hola", "body": "x"})]}])
    blocked = _chat(env, "envia a fuera@otro.cl")
    assert blocked["pending_action"] is None and "destinatarios no permitidos" in blocked["tool_calls"][0]["error"]
    allowed = _chat(env, "envia a ana")
    assert allowed["pending_action"]["tool"] == "enviar_correo" and env["apis"].sent == []


def test_slack_allowed_channels_and_counters_after_confirm(env, monkeypatch) -> None:
    service = env["runtime"].connection_service
    monkeypatch.setenv("SLACK_CLIENT_ID", "sid")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "ssecret")
    service.authorization_url(provider="slack", org_id=env["org_id"], company_id="org-f15", user_id="u", state="s", nonce="ns2", redirect_uri="http://x/cb")
    slack = service.exchange(provider="slack", code="c", nonce="ns2", org_id=env["org_id"], company_id="org-f15", user_id="u", redirect_uri="http://x/cb")["connection_id"]
    _enable(env, bindings=_bind_standard(env, "slack.post_message", slack), connections={"slack": slack},
            limits={"slack.post_message": {"allowed_channels": ["C0SOPORTE1"], "per_day": 1}})
    _llm(env, monkeypatch, [{"calls": [("publicar_en_slack", {"channel": "C0GENERAL", "text": "hola"})]}, {"text": "Ese canal no esta permitido."},
                            {"calls": [("publicar_en_slack", {"channel": "C0SOPORTE1", "text": "hola"})]}, {"text": "Publicado."},
                            {"calls": [("publicar_en_slack", {"channel": "C0SOPORTE1", "text": "otra"})]}])
    assert "no esta permitido" in _chat(env, "publica en general")["tool_calls"][0]["error"]
    action = _chat(env, "publica en soporte")["pending_action"]
    done = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/actions/{action['action_id']}/confirm", headers=env["internal"], json={"session_id": "s1"}).json()
    assert done["answer"] == "Publicado." and env["apis"].slack_posts[0]["channel"] == "C0SOPORTE1"
    assert done["display_blocks"][0]["type"] == "action_result" and done["display_blocks"][0]["ok"] is True
    third = _chat(env, "publica de nuevo")
    assert third["pending_action"] is None and "Limite diario alcanzado para publicar_en_slack (1/1)" in third["tool_calls"][0]["error"]


# ---------------------------------------------------------------- tarjetas


def test_cards_and_template_modes_in_chat(env, monkeypatch) -> None:
    conn = _connect_google(env)
    env["apis"].messages = {"m1": _gmail_message("m1", subject="Factura pendiente")}
    _enable(env, connector_tools=["gmail.search"], connections={"gmail": conn})
    llm = _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread"})]}, {"text": "Tienes un correo pendiente de respuesta."}])
    reply = _chat(env, "que correos tengo?")
    block = reply["display_blocks"][0]
    assert block["type"] == "email_list" and block["items"][0]["subject"] == "Factura pendiente" and block["items"][0]["from_name"] == "Cliente"
    assert block["items"][0]["message_id"] == "m1" and block["items"][0]["date_relative"]
    tool_msg = json.loads([m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]["content"])
    assert "Se mostraron 1 tarjeta" in tool_msg["mostrado_al_usuario"] and "sin listas" in tool_msg["instruccion"]
    _enable(env, connector_tools=["gmail.search"], connections={"gmail": conn},
            output={"gmail.search": {"mode": "template", "template": "* {from_name}: {subject}", "max_items": 3}})
    llm = _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread"})]}, {"text": "* Cliente: Factura pendiente"}])
    reply = _chat(env, "otra vez", session="s2")
    assert reply["display_blocks"] is None
    tool_msg = json.loads([m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]["content"])
    assert tool_msg["texto_sugerido"] == "* Cliente: Factura pendiente"


SAMPLES = {
    "gmail.search": ({"count": 1, "messages": [{"id": "m", "threadId": "t", "from": "Ana <a@x.cl>", "subject": "Hola", "date": "Mon, 20 Nov 2026 10:00:00 -0300",
                                                 "snippet": "s", "labels": ["UNREAD"]}]}, "email_list"),
    "gmail.get": ({"message_id": "m", "from": "a@x.cl", "subject": "Hola", "body_text": "cuerpo", "labels": []}, "email"),
    "google.calendar.list_events": ({"count": 1, "events": [{"event_id": "e", "title": "Demo", "start": "2026-11-25T10:00:00-03:00", "end": "2026-11-25T11:00:00-03:00"}]}, "event_list"),
    "google.calendar.find_free_slots": ({"count": 1, "slots": [{"start": "2026-11-25T09:00:00-03:00", "end": "2026-11-25T10:00:00-03:00"}]}, "slot_list"),
    "google.drive.search_files": ({"count": 1, "files": [{"file_id": "f", "name": "Contrato", "web_link": "https://d/f", "modified_time": "2026-11-20T10:00:00Z"}]}, "file_list"),
    "google.drive.get_file_text": ({"file_id": "f", "name": "Contrato", "text": "texto", "web_link": "https://d/f"}, "file_text"),
    "google.sheets.read_range": ({"range": "A1:B2", "rows": [["nombre", "correo"], ["Ana", "a@x.cl"]], "row_count": 2}, "rows"),
    "google.sheets.find_rows": ({"count": 1, "header": ["nombre", "correo"], "rows": [{"row_number": 2, "nombre": "Ana", "correo": "a@x.cl"}]}, "rows"),
    "slack.list_channels": ({"count": 1, "channels": [{"id": "C1", "name": "soporte", "is_member": True}]}, "channel_list"),
    "slack.get_user": ({"id": "U1", "name": "ana", "real_name": "Ana"}, "user"),
}


@pytest.mark.parametrize("tool_key", list(SAMPLES))
def test_display_normalization_for_every_read_tool(tool_key) -> None:
    output, expected = SAMPLES[tool_key]
    block = normalize_display(tool_key, output)
    assert block["type"] == expected
    if "items" in block:
        assert len(block["items"]) == 1
    text = render_template(block, None, 5)
    assert text and "{" not in text


def test_action_result_and_template_rendering() -> None:
    block = normalize_display("gmail.send", {"ok": True, "action": "gmail.send", "resumen": "Correo enviado", "message_id": "m9", "link": "https://x"})
    assert block == {"type": "action_result", "ok": True, "action": "gmail.send", "summary": "Correo enviado", "ids": {"message_id": "m9"}, "links": {"link": "https://x"}}
    rows = {"type": "email_list", "items": [{"from_name": f"P{i}", "subject": "S", "tags": ["a", "b"]} for i in range(4)]}
    assert render_template(rows, "{from_name}/{subject}/{tags}/{missing}", 2) == "P0/S/a, b/\nP1/S/a, b/\n(y 2 mas)"
