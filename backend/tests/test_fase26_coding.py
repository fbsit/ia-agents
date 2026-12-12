"""Fase 26: tareas de codigo delegadas al runner local (cola, gating por canal, confirmacion y rutas)."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from clasificacion_langchain.agents.tool_agent import CONFIRM_WORDS, AgentToolkit, LlmTurn, SqlitePendingActionStore, ToolAgent  # noqa: E402
from clasificacion_langchain.coding import CodingService, CodingStore  # noqa: E402
from clasificacion_langchain.connectors.store import ConnectorStore  # noqa: E402

PROJECTS = [{"key": "clasificacion", "label": "Plataforma de agentes"}, {"key": "clubhx-backend", "label": "ClubHx backend"}]


def _tmp() -> Path:
    path = Path(tempfile.gettempdir()) / f"fase26_{uuid4().hex}"
    path.mkdir(parents=True)
    return path


def _agent(agent_id: str = "jarvis", company_id: str = "jarvis-personal") -> SimpleNamespace:
    return SimpleNamespace(agent_id=agent_id, company_id=company_id, org_id="org-j")


def _service(tmp: Path) -> CodingService:
    return CodingService(CodingStore(tmp / "db.sqlite"))


def test_tool_only_exists_when_enabled_with_runner_and_owner_channel() -> None:
    service = _service(_tmp())
    agent = _agent()
    assert service.tool_defs(agent, "voice") == []  # deshabilitado
    service.store.set_enabled(agent, True)
    assert service.tool_defs(agent, "voice") == []  # sin runner que ofrezca proyectos
    service.heartbeat(agent, "pc-felipe", "PC de Felipe", PROJECTS)
    names = [tool["name"] for tool in service.tool_defs(agent, "voice")]
    assert names == ["tarea_de_codigo", "consultar_codigo", "estado_tareas_de_codigo"]
    query = service.tool_defs(agent, "voice")[1]
    assert query["side_effect"] == "read" and "nunca digas que no tienes acceso" in query["description"]
    task = service.tool_defs(agent, "internal")[0]
    assert task["side_effect"] == "write" and task["params"][0]["enum"] == ["clasificacion", "clubhx-backend"]
    for channel in ("whatsapp", "widget_public", "web"):
        assert service.tool_defs(agent, channel) == [], channel  # nunca en canales de terceros
    assert service.tool_defs(_agent(company_id="otra"), "voice") == []  # otro tenant, otra configuracion


def test_queue_claim_events_and_finish() -> None:
    service = _service(_tmp())
    agent = _agent()
    service.store.set_enabled(agent, True)
    service.heartbeat(agent, "pc-1", "PC", [PROJECTS[0]])
    service.heartbeat(agent, "pc-2", "Laptop", [PROJECTS[1]])
    created = service.execute_tool(agent, "coding.task", {"proyecto": "clubhx-backend", "instruccion": "Agrega un test al checkout"}, "s1")
    assert created["ok"] and "ClubHx backend" in created["output"]["resumen"]
    job_id = created["execution_id"]
    assert service.claim(agent, "pc-1") is None  # pc-1 no atiende clubhx-backend
    claimed = service.claim(agent, "pc-2")
    assert claimed["job_id"] == job_id and claimed["status"] == "running" and claimed["mode"] == "implementar"
    assert service.claim(agent, "pc-2") is None  # no se toma dos veces
    assert service.store.add_event(agent, job_id, "Editando tests")
    done = service.store.finish(agent, job_id, status="done", summary="Agregue el test",
                                result={"branch": "jarvis/abc", "files_changed": 1, "validations": [{"name": "pytest", "ok": True}]})
    assert done["status"] == "done" and done["result"]["branch"] == "jarvis/abc"
    status = service.execute_tool(agent, "coding.status", {}, "s1")["output"]["tareas"][0]
    assert status["estado"] == "done" and status["validaciones"] == ["pytest: ok"]
    assert service.store.get_job(_agent(company_id="otra"), job_id) is None


def test_code_question_queues_read_only_job_without_confirmation() -> None:
    service = _service(_tmp())
    agent = _agent()
    service.store.set_enabled(agent, True)
    service.heartbeat(agent, "pc-1", "PC", PROJECTS)
    out = service.execute_tool(agent, "coding.query", {"proyecto": "clasificacion", "pregunta": "cuantos tests hay"}, "s1")
    assert out["ok"] and "revisando" in out["output"]["resumen"]
    job = service.claim(agent, "pc-1")
    assert job["mode"] == "consultar" and job["instruction"] == "cuantos tests hay"


def test_task_validation_and_stale_jobs() -> None:
    service = _service(_tmp())
    agent = _agent()
    service.store.set_enabled(agent, True)
    service.heartbeat(agent, "pc-1", "PC", PROJECTS)
    assert not service.execute_tool(agent, "coding.task", {"proyecto": "otro", "instruccion": "hacer algo largo"}, "s")["ok"]
    assert not service.execute_tool(agent, "coding.task", {"proyecto": "clasificacion", "instruccion": "corto"}, "s")["ok"]
    assert not service.execute_tool(agent, "coding.task", {"proyecto": "clasificacion", "instruccion": "algo valido", "modo": "borrar"}, "s")["ok"]
    job_id = service.execute_tool(agent, "coding.task", {"proyecto": "clasificacion", "instruccion": "Revisa el modulo de voz", "modo": "revisar"}, "s")["execution_id"]
    service.claim(agent, "pc-1")
    assert service.store.fail_stale_running(older_than_seconds=-1) == 1
    assert service.store.get_job(agent, job_id)["status"] == "failed"


def test_spoken_confirmations() -> None:
    for text in ("si", "Sí.", "sí, dale", "hazlo", "si por favor", "confirmo"):
        assert CONFIRM_WORDS.match(text), text
    for text in ("si pero en otra rama", "sigue", "no se"):
        assert not CONFIRM_WORDS.match(text), text


class ScriptedLLM:
    provider, model = "fake", "fake"

    def complete(self, system, messages, tools, allow_tools=True):
        if not any(m.get("role") == "tool" for m in messages):
            return LlmTurn(text="", tool_calls=[{"id": "c1", "name": "tarea_de_codigo",
                                                 "args": {"proyecto": "clasificacion", "instruccion": "Agrega un test para el canal de voz"}}])
        return LlmTurn(text="Listo, la tarea quedo encargada.")


def test_agent_asks_confirmation_then_queues_job() -> None:
    tmp = _tmp()
    service = _service(tmp)
    agent = _agent()
    service.store.set_enabled(agent, True)
    service.heartbeat(agent, "pc-1", "PC", PROJECTS)
    tool_agent = ToolAgent(AgentToolkit(ConnectorStore(tmp / "c.db"), connections=None), pending=SqlitePendingActionStore(tmp / "p.db"))
    tool_agent.coding = service
    assert [t.name for t in tool_agent.tools_for(agent, "whatsapp")] == []
    tools = tool_agent.tools_for(agent, "voice")
    first = tool_agent.run(agent=agent, client=ScriptedLLM(), system="s", messages=[{"role": "user", "content": "agrega un test"}],
                           session_id="s1", tools=tools)
    assert first.pending_action is not None and service.store.list_jobs(agent) == []  # nada se encola sin confirmar
    result = tool_agent.confirm(agent=agent, action_id=first.pending_action["action_id"], session_id="s1", client=ScriptedLLM())
    jobs = service.store.list_jobs(agent)
    assert len(jobs) == 1 and jobs[0]["status"] == "queued" and "canal de voz" in jobs[0]["instruction"]
    assert result.answer == "Listo, la tarea quedo encargada."


def test_routes_for_runner(monkeypatch) -> None:
    from clasificacion_langchain.api.routes import coding as coding_routes

    service = _service(_tmp())
    agent = _agent()
    monkeypatch.setattr(coding_routes, "_resolve_internal_agent", lambda runtime, company, org, agent_id: agent)
    app = FastAPI()
    app.state.runtime = SimpleNamespace(coding_service=service)
    app.dependency_overrides[coding_routes.internal_context] = lambda: ("jarvis-personal", "org-j", "u1", "r1")
    app.include_router(coding_routes.router, prefix="/api")
    http = TestClient(app)
    base = "/api/internal/ai/agents/jarvis/coding"

    assert http.put(f"{base}/settings", json={"enabled": True}).json() == {"enabled": True}
    beat = http.post(f"{base}/runner/heartbeat", json={"runner_id": "pc-1", "label": "PC", "projects": PROJECTS}).json()
    assert beat["enabled"] is True and len(beat["projects"]) == 2
    assert http.post(f"{base}/jobs/claim", json={"runner_id": "pc-1"}).json() == {"job": None}
    job_id = service.execute_tool(agent, "coding.task", {"proyecto": "clasificacion", "instruccion": "Agrega un test"}, "s1")["execution_id"]
    claimed = http.post(f"{base}/jobs/claim", json={"runner_id": "pc-1"}).json()["job"]
    assert claimed["job_id"] == job_id
    assert http.post(f"{base}/jobs/{job_id}/events", json={"message": "Corriendo pytest"}).json() == {"ok": True}
    assert http.post(f"{base}/jobs/{job_id}/complete", json={"status": "raro"}).status_code == 400
    finished = http.post(f"{base}/jobs/{job_id}/complete", json={"status": "done", "summary": "ok", "result": {"branch": "jarvis/x"}}).json()
    assert finished["status"] == "done"
    detail = http.get(f"{base}/jobs/{job_id}").json()
    assert [e["message"] for e in detail["events"]] == ["Corriendo pytest"]
    overview = http.get(base).json()
    assert overview["enabled"] and overview["runner_online"] and overview["jobs"][0]["job_id"] == job_id
    assert http.get(f"{base}/jobs/{'0' * 32}").status_code == 404
    json.dumps(overview)  # serializable
