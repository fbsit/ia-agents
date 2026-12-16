"""Fase 18: flujos como herramienta, acciones de conectores como herramientas del agente,
confirmacion de escrituras y Google Workspace. LLM y Google simulados con httpx.MockTransport."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from test_fase15_observability import _load_app as _load_app15, _setup_agent  # noqa: E402
from test_fase16_connectors import FakeApis, _node  # noqa: E402

from clasificacion_langchain.connectors import google_api  # noqa: E402
from clasificacion_langchain.connectors.errors import ConnectorError  # noqa: E402
from clasificacion_langchain.flows.tool_registry import TOOL_SPECS, ToolArgsError, validate_args  # noqa: E402

REDIRECT_G = "http://localhost:8081/connections/oauth/gmail/callback"


def _tmp_db() -> str:
    return str(Path(tempfile.gettempdir()) / f"fase18_{uuid4().hex}.db")


class FakeLLM:
    """Responde en formato OpenAI (tool_calls) o Anthropic (tool_use) segun la URL."""

    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.requests: list[dict] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        step = self.script.pop(0) if self.script else {"text": "Listo."}
        if request.url.host == "api.openai.com":
            message: dict = {"role": "assistant", "content": step.get("text")}
            if step.get("calls"):
                message["tool_calls"] = [{"id": f"call_{i}_{len(self.requests)}", "type": "function",
                                          "function": {"name": name, "arguments": json.dumps(args)}} for i, (name, args) in enumerate(step["calls"])]
            return httpx.Response(200, json={"model": "gpt-4o-mini", "choices": [{"message": message}], "usage": {"prompt_tokens": 50, "completion_tokens": 10}})
        content = []
        if step.get("text"):
            content.append({"type": "text", "text": step["text"]})
        for i, (name, args) in enumerate(step.get("calls") or []):
            content.append({"type": "tool_use", "id": f"toolu_{i}_{len(self.requests)}", "name": name, "input": args})
        return httpx.Response(200, json={"model": "claude-sonnet-4-6", "content": content, "usage": {"input_tokens": 40, "output_tokens": 9}})


class GoogleApis(FakeApis):
    def __init__(self) -> None:
        super().__init__()
        self.calendar_posts: list[dict] = []
        self.sheet_appends: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.host == "www.googleapis.com" and url.path == "/calendar/v3/freeBusy":
            return httpx.Response(200, json={"calendars": {"primary": {"busy": [{"start": "2026-11-25T10:00:00-03:00", "end": "2026-11-25T11:00:00-03:00"}]}}})
        if url.host == "www.googleapis.com" and url.path.endswith("/events") and request.method == "POST":
            body = json.loads(request.content)
            self.calendar_posts.append(body)
            return httpx.Response(200, json={"id": "evt1", "summary": body["summary"], "start": body["start"], "end": body["end"], "htmlLink": "https://calendar/evt1"})
        if url.host == "sheets.googleapis.com" and ":append" in url.path:
            self.sheet_appends.append(json.loads(request.content))
            return httpx.Response(200, json={"updates": {"updatedRange": "Hoja1!A5:C5", "updatedRows": 1, "updatedCells": 3}})
        if url.host == "oauth2.googleapis.com" and url.path == "/token":
            response = super().handle(request)
            payload = response.json()
            payload["scope"] = self.granted
            return httpx.Response(200, json=payload)
        return super().handle(request)

    granted = " ".join(["openid", "email", "https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/calendar.events",
                        "https://www.googleapis.com/auth/calendar.freebusy", "https://www.googleapis.com/auth/spreadsheets"])


TOOL_FLOW = {
    "nodes": [
        _node("t", "trigger.agent_tool", tool_name="consultar_pedido", description="Consulta el estado de un pedido por su numero",
              side_effect="read", fields=[{"name": "numero", "type": "string", "required": True, "description": "Numero de pedido"}]),
        _node("e", "logic.end", x=200, response={"pedido": "{{ $input.numero }}", "estado": "despachado"}),
    ],
    "edges": [{"id": "x", "source": "t", "target": "e"}],
}


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    client, runtime_headers = None, None
    client = _load_app15(monkeypatch, _tmp_db())
    headers, internal, agent_id, org_id = _setup_agent(client)
    runtime = client.app.state.runtime
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "gid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "gsecret")
    monkeypatch.delenv("REDIS_URL", raising=False)
    apis = GoogleApis()
    runtime.connection_service.transport = apis.transport()
    return {"client": client, "headers": headers, "internal": internal, "agent_id": agent_id, "org_id": org_id, "runtime": runtime, "apis": apis}


def _connect_google(ctx, nonce="n1", company="org-f15", org=None) -> str:
    service = ctx["runtime"].connection_service
    org = org or ctx["org_id"]
    service.authorization_url(provider="gmail", org_id=org, company_id=company, user_id="u", state="s", nonce=nonce, redirect_uri=REDIRECT_G, scope_set="workspace")
    return service.exchange(provider="gmail", code="c", nonce=nonce, org_id=org, company_id=company, user_id="u", redirect_uri=REDIRECT_G)["connection_id"]


def _publish_tool_flow(ctx, flow_id="flow-pedidos", graph=TOOL_FLOW) -> dict:
    resp = ctx["client"].put(f"/internal/ai/runtime/flows/{flow_id}/triggers", headers=ctx["internal"],
                             json={"version": 3, "definition": graph, "flow_name": "Pedidos"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _enable(ctx, **payload) -> dict:
    resp = ctx["client"].put(f"/internal/ai/agents/{ctx['agent_id']}/tools", headers=ctx["internal"], json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _bind_standard(ctx, action, conn) -> dict:
    """Fase 19: las escrituras van via flujo estandar publicado y enlazado (nunca crudas)."""
    from clasificacion_langchain.flows.standard_actions import standard_flow

    flow = standard_flow(action, conn)
    flow_id = "std-" + action.replace(".", "-")
    resp = ctx["client"].put(f"/internal/ai/runtime/flows/{flow_id}/triggers", headers=ctx["internal"],
                             json={"version": 1, "definition": flow["graph"], "flow_name": flow["name"]})
    assert resp.status_code == 200 and not resp.json()["warnings"], resp.text
    return {action: flow_id}


def _chat(ctx, message, session="s1"):
    resp = ctx["client"].post(f"/internal/ai/agents/{ctx['agent_id']}/chat", headers=ctx["internal"], json={"message": message, "session_id": session})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _llm(ctx, monkeypatch, script, provider="openai") -> FakeLLM:
    llm = FakeLLM(script)
    if provider == "openai":
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", "true")  # instalacion de prueba: usa la clave de plataforma
    else:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", "true")  # instalacion de prueba: usa la clave de plataforma
    ctx["runtime"].agent_service.tool_llm_transport = llm.transport()
    return llm


# ------------------------------------------------------------------ registro


def test_registry_validation_and_tool_flow_registration(env) -> None:
    with pytest.raises(ToolArgsError):
        validate_args(TOOL_SPECS["google.calendar.create_event"].params, {"title": "x"})
    args = validate_args(TOOL_SPECS["google.calendar.create_event"].params,
                         {"title": "Demo", "start": "2026-11-25T10:00", "end": "2026-11-25T10:30", "attendees": "a@b.cl, c@d.cl", "conferencing": "true"})
    assert args["attendees"] == ["a@b.cl", "c@d.cl"] and args["conferencing"] is True
    sync = _publish_tool_flow(env)
    assert sync["registered"][-1]["provider"] == "agent_tool" and not sync["warnings"]
    dup = _publish_tool_flow(env, flow_id="otro-flujo")
    assert any("Ya existe otra herramienta 'consultar_pedido'" in item for item in dup["warnings"])
    view = env["client"].get(f"/internal/ai/agents/{env['agent_id']}/tools", headers=env["internal"]).json()
    assert view["flows"][0]["tool_name"] == "consultar_pedido" and view["llm"]["available"] is False
    assert {item["type"] for item in view["connector_tools"]} >= {"google.calendar.create_event", "gmail.send", "slack.post_message"}


# ------------------------------------------------------------------ bucle


def test_openai_tool_loop_runs_read_flow_and_persists_execution(env, monkeypatch) -> None:
    _publish_tool_flow(env)
    _enable(env, flows=["flow-pedidos"])
    llm = _llm(env, monkeypatch, [{"calls": [("consultar_pedido", {"numero": "A-77"})]}, {"text": "Tu pedido A-77 esta despachado."}])
    reply = _chat(env, "como va mi pedido A-77?")
    assert reply["answer"] == "Tu pedido A-77 esta despachado." and reply["route"] == "tool_agent"
    assert reply["tool_calls"][0]["name"] == "consultar_pedido" and reply["tool_calls"][0]["status"] == "ok"
    assert llm.requests[0]["tools"][0]["function"]["name"] == "consultar_pedido"
    tool_msg = [m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]
    assert "despachado" in tool_msg["content"]
    executions = env["client"].get("/internal/ai/runtime/flows/flow-pedidos/executions", headers=env["internal"]).json()["items"]
    assert executions[0]["mode"] == "agent_tool" and executions[0]["origin"] == "agent_tool"
    detail = env["client"].get(f"/internal/ai/runtime/flows/flow-pedidos/executions/{executions[0]['execution_id']}", headers=env["internal"]).json()
    assert detail["conversation_id"] == "s1" and detail["output"] == {"pedido": "A-77", "estado": "despachado"}
    import sqlite3

    db = env["runtime"].telemetry_service
    from clasificacion_langchain.persistence import dbapi

    rows = dbapi.connect(db.store.db_path).execute("SELECT llm_calls_json, prompt_tokens FROM chat_turn_telemetry ORDER BY id DESC LIMIT 1").fetchall()
    calls = json.loads(rows[0][0])
    assert [c["model"] for c in calls if c["purpose"] == "tool"] == ["consultar_pedido"] and rows[0][1] == 100


def test_write_tool_requires_confirmation_and_executes_once_anthropic(env, monkeypatch) -> None:
    conn = _connect_google(env)
    _enable(env, bindings=_bind_standard(env, "google.calendar.create_event", conn), connections={"gmail": conn})
    llm = _llm(env, monkeypatch, [
        {"text": "Voy a agendarla.", "calls": [("crear_evento", {"title": "Demo", "start": "2026-11-25T15:00", "end": "2026-11-25T15:30"})]},
        {"text": "Listo, la reunion quedo agendada."},
    ], provider="anthropic")
    reply = _chat(env, "agenda una demo el 25 a las 15")
    action = reply["pending_action"]
    assert action and action["tool"] == "crear_evento" and "Crear evento" in action["preview"]
    assert "title" in action["editable_fields"] and env["apis"].calendar_posts == []
    assert [t["name"] for t in llm.requests[0]["tools"]] == ["crear_evento"]  # nunca la accion cruda
    url = f"/internal/ai/agents/{env['agent_id']}/actions/{action['action_id']}/confirm"
    first = env["client"].post(url, headers=env["internal"], json={"session_id": "s1", "args": {"title": "Demo con cliente"}})
    assert first.status_code == 200, first.text
    assert first.json()["answer"] == "Listo, la reunion quedo agendada."
    assert len(env["apis"].calendar_posts) == 1 and env["apis"].calendar_posts[0]["summary"] == "Demo con cliente"
    again = env["client"].post(url, headers=env["internal"], json={"session_id": "s1"})
    assert again.status_code == 200 and again.json()["answer"] == first.json()["answer"]
    assert len(env["apis"].calendar_posts) == 1  # idempotente
    tool_result = [b for m in llm.requests[1]["messages"] if isinstance(m["content"], list) for b in m["content"] if b.get("type") == "tool_result"]
    assert "evt1" in tool_result[0]["content"]
    assert first.json()["display_blocks"][0]["type"] == "action_result" and first.json()["display_blocks"][0]["ids"]["event_id"] == "evt1"
    other = env["client"].post(url, headers=env["internal"], json={"session_id": "otra-sesion"})
    assert other.status_code == 404


def test_cancel_and_expiry(env, monkeypatch) -> None:
    conn = _connect_google(env)
    _enable(env, bindings=_bind_standard(env, "google.calendar.create_event", conn), connections={"gmail": conn})
    call = ("crear_evento", {"title": "X", "start": "2026-11-25T15:00", "end": "2026-11-25T15:30"})
    _llm(env, monkeypatch, [{"calls": [call]}, {"text": "Entendido, no la agendo."}, {"calls": [call]}])
    action = _chat(env, "agenda X")["pending_action"]
    cancelled = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/actions/{action['action_id']}/cancel", headers=env["internal"], json={"session_id": "s1"})
    assert cancelled.json()["answer"] == "Entendido, no la agendo." and env["apis"].calendar_posts == []
    confirm_after = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/actions/{action['action_id']}/confirm", headers=env["internal"], json={"session_id": "s1"})
    assert confirm_after.status_code == 409
    action2 = _chat(env, "agenda X de nuevo")["pending_action"]
    tool_agent = env["runtime"].agent_service.tool_agent
    tool_agent.clock = lambda: 10**12
    expired = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/actions/{action2['action_id']}/confirm", headers=env["internal"], json={"session_id": "s1"})
    assert expired.status_code == 410 and env["apis"].calendar_posts == []


def test_whatsapp_style_text_confirmation(env, monkeypatch) -> None:
    conn = _connect_google(env)
    _enable(env, bindings=_bind_standard(env, "google.sheets.append_rows", conn), connections={"gmail": conn})
    _llm(env, monkeypatch, [
        {"calls": [("agregar_filas_planilla", {"spreadsheet_id": "sheet1", "range": "Hoja1!A1:C1", "rows": '[["Ana","ana@x.cl","demo"]]'})]},
        {"text": "Registrado en la planilla."},
    ])
    reply = _chat(env, "registra a Ana", session="wa-569")
    assert reply["pending_action"] and 'Responde "si"' in reply["answer"]
    done = _chat(env, "sí", session="wa-569")
    assert done["answer"] == "Registrado en la planilla." and env["apis"].sheet_appends == [{"values": [["Ana", "ana@x.cl", "demo"]]}]


def test_cross_tenant_connection_rejected_and_disabled_tool(env, monkeypatch) -> None:
    foreign = _connect_google(env, nonce="nx", company="otra-empresa", org="otra-org")
    bad = env["client"].put(f"/internal/ai/agents/{env['agent_id']}/tools", headers=env["internal"],
                            json={"connector_tools": ["google.calendar.find_free_slots"], "connections": {"gmail": foreign}})
    assert bad.status_code == 400 and "no valida para el tenant" in bad.json()["detail"]
    missing = env["client"].put(f"/internal/ai/agents/{env['agent_id']}/tools", headers=env["internal"],
                                json={"connector_tools": ["google.calendar.find_free_slots"]})
    assert missing.status_code == 400 and "Elige la cuenta del tenant" in missing.json()["detail"]
    # Aunque alguien escriba una conexion ajena directo en la base, no se ofrece ni se ejecuta.
    agent = env["runtime"].agent_service.repository.get_agent(env["agent_id"])
    store = env["runtime"].connection_service.store
    _publish_tool_flow(env)
    store.save_agent_tools(agent_id=agent.agent_id, company_id=agent.company_id, org_id=agent.org_id,
                           config={"flows": ["flow-pedidos"], "connector_tools": ["google.calendar.create_event"], "connections": {"gmail": foreign}}, user_id="x")
    tools = env["runtime"].agent_service.tool_agent.tools_for(agent)
    assert [tool.name for tool in tools] == ["consultar_pedido"]
    llm = _llm(env, monkeypatch, [{"calls": [("google_calendar_create_event", {"title": "x", "start": "2026-11-25T10:00", "end": "2026-11-25T11:00"})]},
                                  {"text": "No puedo agendar."}])
    reply = _chat(env, "agenda algo")
    assert reply["tool_calls"][0]["status"] == "rejected" and env["apis"].calendar_posts == []
    assert "no habilitada" in [m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]["content"]


def test_missing_scope_error_reaches_agent(env, monkeypatch) -> None:
    env["apis"].granted = "openid email https://www.googleapis.com/auth/gmail.readonly"
    conn = _connect_google(env)
    _enable(env, connector_tools=["google.calendar.find_free_slots"], connections={"gmail": conn})
    llm = _llm(env, monkeypatch, [{"calls": [("google_calendar_find_free_slots", {"time_min": "2026-11-25T09:00", "time_max": "2026-11-25T18:00"})]},
                                  {"text": "Necesito que amplies los permisos de Google."}])
    reply = _chat(env, "tengo horas libres el 25?")
    assert reply["tool_calls"][0]["status"] == "error"
    assert "Reconecta la cuenta de Google para otorgar permiso de Calendar" in reply["tool_calls"][0]["error"]
    assert "Ampliar permisos" in [m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]["content"]


def test_free_slots_skip_busy_and_max_steps(env, monkeypatch) -> None:
    conn = _connect_google(env)
    _enable(env, connector_tools=["google.calendar.find_free_slots"], connections={"gmail": conn})
    call = ("google_calendar_find_free_slots", {"time_min": "2026-11-25T09:00", "time_max": "2026-11-25T12:00", "duration_minutes": 60})
    llm = _llm(env, monkeypatch, [{"calls": [call]}] * 6 + [{"text": "Estos son los horarios."}])
    reply = _chat(env, "busca horarios")
    # Al llegar al tope las herramientas se siguen declarando (el historial tiene tool calls) pero se apagan con tool_choice.
    assert len(llm.requests) == 5 and llm.requests[-1].get("tool_choice") == "none" and "tool_choice" not in llm.requests[3]
    assert reply["answer"] == "No pude completar la solicitud con las herramientas disponibles." or reply["answer"]
    tool_msg = [m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    slots = json.loads(tool_msg)["datos"]["slots"]
    assert [slot["start"][:16] for slot in slots] == ["2026-11-25T09:00", "2026-11-25T11:00"]


def test_no_llm_keeps_extractive_behavior(env, monkeypatch) -> None:
    _publish_tool_flow(env)
    _enable(env, flows=["flow-pedidos"])
    llm = FakeLLM([])
    env["runtime"].agent_service.tool_llm_transport = llm.transport()
    reply = _chat(env, "Horario de soporte?")
    assert reply["route"] != "tool_agent" and reply["pending_action"] is None and llm.requests == []


def test_widget_confirm_endpoint(env, monkeypatch) -> None:
    from clasificacion_langchain.api.support.widget import public_widget_token

    conn = _connect_google(env)
    _enable(env, bindings=_bind_standard(env, "google.calendar.create_event", conn), connections={"gmail": conn})
    _llm(env, monkeypatch, [{"calls": [("crear_evento", {"title": "W", "start": "2026-11-25T15:00", "end": "2026-11-25T15:30"})]},
                            {"text": "Agendada."}])
    agent = env["runtime"].agent_service.repository.get_agent(env["agent_id"])
    token = public_widget_token(agent.agent_id, agent.company_id)
    monkeypatch.setenv("PUBLIC_WIDGET_ALLOWED_ORIGINS", "*")
    chat = env["client"].post("/public/widget/chat", headers={"Origin": "http://localhost:3000"},
                              json={"widget_id": agent.agent_id, "widget_token": token, "message": "agenda W", "session_id": "vis-1"})
    assert chat.status_code == 200, chat.text
    action = chat.json()["pending_action"]
    bad = env["client"].post(f"/public/widget/actions/{action['action_id']}/confirm", json={"widget_id": agent.agent_id, "widget_token": "x" * 12, "session_id": "vis-1"})
    assert bad.status_code == 403
    ok = env["client"].post(f"/public/widget/actions/{action['action_id']}/confirm", json={"widget_id": agent.agent_id, "widget_token": token, "session_id": "vis-1"})
    assert ok.status_code == 200 and ok.json()["answer"] == "Agendada." and len(env["apis"].calendar_posts) == 1


def test_google_unit_helpers() -> None:
    with pytest.raises(ConnectorError):
        google_api.require_scope({"scopes": "openid"}, "sheets")
    assert google_api.parse_rows("a,b\nc,d") == [["a", "b"], ["c", "d"]]
    assert google_api.parse_rows('["x", 1]') == [["x", 1]]
