"""Etapa 4: tareas largas con plan aprobado, topes de pasos/presupuesto/plazo en el loop, una sola ejecucion y borrador."""

from __future__ import annotations

import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import pytest  # noqa: E402

from clasificacion_langchain.agents import risk  # noqa: E402
from clasificacion_langchain.agents.run_limits import RunLimits, current_limits, run_limits  # noqa: E402
from clasificacion_langchain.agents.tool_agent import AgentTool, LlmTurn, SqlitePendingActionStore, ToolAgent  # noqa: E402
from clasificacion_langchain.analytics.llm_usage import record_llm_result, turn_usage  # noqa: E402
from clasificacion_langchain.routines import RoutineService, RoutineStore  # noqa: E402
from clasificacion_langchain.tasks import TaskAgentTools, TaskError, TaskService, TaskStore  # noqa: E402


@dataclass
class Agent:
    agent_id: str = "jarvis"
    company_id: str = "jarvis-personal"
    org_id: str = "org-1"
    name: str = "Jarvis"


def tool(name: str, key: str, side_effect: str) -> AgentTool:
    return AgentTool(name=name, kind="action", label=name, description=name, side_effect=side_effect,
                     params=[{"name": "texto", "type": "string", "required": False}], key=key, action=key if side_effect == "write" else None)


TOOLS = [
    tool("buscar_correos", "gmail.search", "read"),
    tool("responder_correo", "gmail.reply", "write"),
    tool("cancelar_evento", "google.calendar.cancel_event", "write"),
]


class Toolkit:
    def resolve(self, agent: Any) -> list[AgentTool]:
        return list(TOOLS)

    def config(self, agent: Any) -> dict[str, Any]:
        return {}


def make_tool_agent(executed: list[str] | None = None) -> ToolAgent:
    def executor(agent: Any, t: AgentTool, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        if executed is not None:
            executed.append(t.name)
        return {"ok": True, "output": {"ok": True, "resultados": ["correo de ClubHx"]}, "execution_id": uuid.uuid4().hex}

    return ToolAgent(Toolkit(), SqlitePendingActionStore(Path(tempfile.mkdtemp()) / "pending.db"), executor=executor)


class LoopingClient:
    """Siempre quiere otra ronda de herramientas; cada llamada cuesta 0,03 USD (sonnet 5.5: 10k entrada + 1k salida)."""

    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, system: str, messages: list[dict[str, Any]], tools: Any, allow_tools: bool = True) -> LlmTurn:
        self.calls += 1
        record_llm_result(purpose="generation", provider="anthropic", requested_model=self.model,
                          result={"model": self.model, "usage": {"input_tokens": 10_000, "output_tokens": 1_000}}, started_at=time.perf_counter())
        if allow_tools:
            return LlmTurn(text="", tool_calls=[{"id": f"c{self.calls}", "name": "buscar_correos", "args": {}}])
        return LlmTurn(text="Borrador con lo encontrado")


def run_loop(limits: RunLimits | None) -> tuple[list[str], LoopingClient]:
    executed: list[str] = []
    ta = make_tool_agent(executed)
    client = LoopingClient()
    tools = ta.tools_for(Agent(), "task")
    with turn_usage():
        if limits is None:
            result = ta.run(agent=Agent(), client=client, system="s", messages=[{"role": "user", "content": "x"}], session_id="t", tools=tools)
        else:
            with run_limits(limits):
                result = ta.run(agent=Agent(), client=client, system="s", messages=[{"role": "user", "content": "x"}], session_id="t", tools=tools)
    assert result.answer == "Borrador con lo encontrado"
    return executed, client


# ------------------------------------------------------------------ topes en el loop


def test_chat_keeps_four_steps_and_a_task_gets_its_own_cap() -> None:
    executed, _ = run_loop(None)
    assert len(executed) == 4
    limits = RunLimits(max_steps=9)
    executed, _ = run_loop(limits)
    assert len(executed) == 9 and limits.stop_reason == "pasos" and limits.steps_used == 9
    assert current_limits() is None  # el tope no se escapa a otros turnos


def test_budget_stops_tool_rounds_with_real_token_cost() -> None:
    limits = RunLimits(max_steps=20, budget_usd=0.10)
    executed, client = run_loop(limits)
    # 0,03 por llamada: despues de 4 llamadas (0,12) ya no ofrece herramientas y responde con lo que tiene
    assert len(executed) == 4 and limits.stop_reason == "presupuesto" and client.calls == 5
    assert limits.spent_usd == pytest.approx(0.15)


def test_deadline_stops_tool_rounds() -> None:
    now = [1000.0]
    limits = RunLimits(max_steps=20, deadline=1001.0, clock=lambda: now[0])

    class SlowClient(LoopingClient):
        def complete(self, *args: Any, **kwargs: Any) -> LlmTurn:
            now[0] += 0.4
            return super().complete(*args, **kwargs)

    executed: list[str] = []
    ta = make_tool_agent(executed)
    with turn_usage(), run_limits(limits):
        ta.run(agent=Agent(), client=SlowClient(), system="s", messages=[{"role": "user", "content": "x"}], session_id="t",
               tools=ta.tools_for(Agent(), "task"))
    assert limits.stop_reason == "plazo" and len(executed) == 3


def test_task_channels_offer_reads_and_proposable_writes_only() -> None:
    ta = make_tool_agent()
    assert {t.name for t in ta.tools_for(Agent(), "task")} == {"buscar_correos", "responder_correo"}
    assert {t.name for t in ta.tools_for(Agent(), "task_read")} == {"buscar_correos"}
    assert not risk.allowed_in_routine(AgentTool(name="encargar_tarea", kind="tasks", label="", description="", side_effect="write",
                                                 params=[], key="tasks.create"))


# ------------------------------------------------------------------ servicio


@dataclass
class Answer:
    answer: str
    pending_action: dict[str, Any] | None = None


class PlanClient:
    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def complete(self, system: str, messages: list[dict[str, Any]], tools: Any, allow_tools: bool = True) -> LlmTurn:
        assert tools == [] and not allow_tools and "buscar_correos" in messages[0]["content"]
        record_llm_result(purpose="generation", provider="anthropic", requested_model=self.model,
                          result={"model": self.model, "usage": {"input_tokens": 1000, "output_tokens": 200}}, started_at=time.perf_counter())
        return LlmTurn(text="1. Buscar correos de Cuprum con buscar_correos.\n2. Resumir.\nEntrega: borrador de respuestas.")


@dataclass
class FakeAgentService:
    tool_agent: ToolAgent
    reply: str = "# Respuestas\n\nBorrador de respuestas a los tres correos de Cuprum de esta semana, con fuentes."
    propose: bool = False
    calls: list[dict[str, Any]] = field(default_factory=list)

    def tool_client_for(self, agent: Any, company_id: str, **kwargs: Any) -> PlanClient:
        return PlanClient()

    def chat(self, agent: Any, message: str, company_id: str, **kwargs: Any) -> Answer:
        limits = current_limits()
        self.calls.append({"message": message, "limits": limits, **kwargs})
        if self.propose and kwargs["channel"] == "task":
            action = self.tool_agent._create_pending(agent, kwargs["session_id"], TOOLS[1], {"texto": "hola"}, "call-1", [], [], 0, [])
            return Answer("Deje lista la respuesta", self.tool_agent.public_action(action))
        return Answer(self.reply)


class FakeLibrary:
    def __init__(self) -> None:
        self.submitted: list[dict[str, Any]] = []

        class Store:
            def settings(self, company_id: str, agent_id: str) -> dict[str, Any]:
                return {"enabled": True}

        self.store = Store()

    def submit(self, agent: Any, **kwargs: Any) -> dict[str, Any]:
        self.submitted.append(kwargs)
        return {"action": "por_revisar", "entry": {"entry_id": "ent_1"}}


def build(**kwargs: Any) -> tuple[TaskService, FakeAgentService, RoutineService, FakeLibrary, Agent]:
    agent = Agent()
    fake = FakeAgentService(make_tool_agent(), **kwargs)
    routines = RoutineService(RoutineStore(Path(tempfile.mkdtemp()) / "r.db"), fake, agent_loader=lambda agent_id: agent)
    library = FakeLibrary()
    service = TaskService(TaskStore(Path(tempfile.mkdtemp()) / "t.db"), fake, routines=routines, library=library,
                          agent_loader=lambda agent_id: agent)
    return service, fake, routines, library, agent


ENCARGO = "Prepara respuestas a los correos de Cuprum de esta semana"


def test_plan_needs_approval_then_runs_once_with_the_task_limits_and_ends_as_a_draft() -> None:
    service, fake, routines, library, agent = build()
    task = service.create(agent, {"request": ENCARGO, "budget_usd": 0.4, "max_steps": 8}, created_by="user-1")
    assert task["status"] == "esperando_aprobacion" and "Entrega:" in task["plan"] and task["plan_spent_usd"] > 0
    assert fake.calls == []  # sin aprobacion no ejecuta nada
    assert routines.notifications(agent)[0]["title"].startswith("Plan listo")

    approved = service.approve(agent, task["task_id"], decided_by="user-1", max_steps=10)
    assert approved["status"] == "terminada" and approved["max_steps"] == 10
    call = fake.calls[0]
    assert call["channel"] == "task" and call["limits"].max_steps == 10 and call["limits"].budget_usd == 0.4
    assert call["session_id"] == f"tarea-{task['task_id']}" and "Plan aprobado" in call["message"]
    assert approved["result"].startswith("# Respuestas") and approved["library_entry_id"] == "ent_1"
    assert library.submitted[0]["force_review"]  # el borrador nunca se publica solo
    assert routines.notifications(agent)[0]["title"].startswith("Tarea terminada")

    assert service.run(task["task_id"]) == {"status": "omitida"}  # reencolada: no corre dos veces
    assert len(fake.calls) == 1


def test_rejected_cancelled_and_expired_plans_never_run() -> None:
    service, fake, _, _, agent = build()
    rejected = service.create(agent, {"request": ENCARGO})
    assert service.reject(agent, rejected["task_id"])["status"] == "rechazada"
    with pytest.raises(TaskError):
        service.approve(agent, rejected["task_id"])
    cancelled = service.create(agent, {"request": ENCARGO})
    assert service.cancel(agent, cancelled["task_id"])["status"] == "cancelada"
    expired = service.create(agent, {"request": ENCARGO})
    service.clock = lambda: time.time() + 25 * 3600
    with pytest.raises(TaskError):
        service.approve(agent, expired["task_id"])
    assert service.store.by_id(expired["task_id"])["status"] == "vencida" and fake.calls == []


def test_write_becomes_an_inbox_proposal_and_breaker_forces_read_only() -> None:
    service, fake, routines, _, agent = build(propose=True)
    task = service.create(agent, {"request": ENCARGO})
    done = service.approve(agent, task["task_id"])
    assert done["status"] == "propuso" and done["action_id"]
    proposal = routines.overview(agent)["proposals"][0]
    assert proposal["origin"] == "tarea" and risk.TASK_PROPOSAL_REASON in proposal["risk"]
    assert proposal["expires_at"] - time.time() > 23 * 3600

    routines.store.set_breaker(agent.company_id, agent.agent_id, paused=True, reason="3 rechazos", consecutive=3)
    second = service.create(agent, {"request": ENCARGO})
    assert service.approve(agent, second["task_id"])["status"] == "terminada"
    assert fake.calls[-1]["channel"] == "task_read" and "quedara como propuesta" not in fake.calls[-1]["message"]
    assert "quedara como propuesta" in fake.calls[0]["message"]


def test_limits_and_caps_are_validated() -> None:
    service, _, _, _, agent = build()
    with pytest.raises(TaskError):
        service.create(agent, {"request": ENCARGO, "budget_usd": 999})
    with pytest.raises(TaskError):
        service.create(agent, {"request": ENCARGO, "max_steps": 99})
    with pytest.raises(TaskError):
        service.create(agent, {"request": "corto"})
    for _ in range(service.max_active):
        service.create(agent, {"request": ENCARGO})
    with pytest.raises(TaskError):
        service.create(agent, {"request": ENCARGO})


def test_hung_execution_is_marked_failed() -> None:
    service, _, _, _, agent = build()
    task = service.create(agent, {"request": ENCARGO})
    service.store.transition(task["task_id"], ("esperando_aprobacion",), "ejecutando", {"started_at": time.time() - 10_000})
    service.overview(agent)
    assert service.store.by_id(task["task_id"])["status"] == "fallida"


def test_agent_tools_only_in_owner_channels_and_opt_in() -> None:
    service, _, routines, _, agent = build()
    tools = TaskAgentTools(service)
    assert tools.tool_defs(agent, "voice") == []  # opt-in apagado
    routines.store.set_agent_tools(agent.company_id, agent.agent_id, True, "user-1")
    assert {item["name"] for item in tools.tool_defs(agent, "voice")} == {"encargar_tarea", "ver_tareas"}
    for channel in ("whatsapp", "widget", "api", "mcp", "schedule", "task", "task_read"):
        assert tools.tool_defs(agent, channel) == []
    result = tools.execute_tool(agent, "tasks.create", {"encargo": ENCARGO}, "s1")
    assert result["ok"] and service.store.list(agent.company_id, agent.agent_id)[0]["status"] == "esperando_aprobacion"
