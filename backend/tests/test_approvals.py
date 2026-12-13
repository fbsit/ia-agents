"""Etapa 2: niveles de riesgo, lista dura, propuestas de rutinas en la bandeja, una sola ejecucion y disyuntor."""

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
from clasificacion_langchain.agents.tool_agent import ActionError, AgentTool, SqlitePendingActionStore, ToolAgent  # noqa: E402
from clasificacion_langchain.routines import RoutineError, RoutineService, RoutineStore  # noqa: E402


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
    tool("sobrescribir_rango", "google.sheets.update_range", "write"),
]


class Toolkit:
    def resolve(self, agent: Any) -> list[AgentTool]:
        return list(TOOLS)

    def config(self, agent: Any) -> dict[str, Any]:
        return {}


def tool_agent(executed: list[str] | None = None) -> ToolAgent:
    def executor(agent: Any, t: AgentTool, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        if executed is not None:
            executed.append(t.name)
        return {"ok": True, "output": {"ok": True, "action": t.key, "resumen": "hecho"}, "execution_id": uuid.uuid4().hex}

    return ToolAgent(Toolkit(), SqlitePendingActionStore(Path(tempfile.mkdtemp()) / "pending.db"), executor=executor)


def pending_for(agent_: ToolAgent, agent: Agent, t: AgentTool, session_id: str = "s1") -> dict[str, Any]:
    return agent_._create_pending(agent, session_id, t, {"texto": "hola"}, f"call-{uuid.uuid4().hex[:6]}", [], [], 0, [])


def test_tiers_are_decided_in_code() -> None:
    assert [risk.tier(t) for t in TOOLS] == [risk.PROCEDER, risk.CONFIRMAR, risk.BOTON, risk.BOTON]
    assert not risk.allowed_in_routine(TOOLS[2]) and risk.allowed_in_routine(TOOLS[1])


def test_button_only_actions_need_the_button_and_reach_the_inbox() -> None:
    agent = Agent()
    inbox: list[dict[str, Any]] = []
    ta = tool_agent()
    ta.on_pending = inbox.append
    sensitive = pending_for(ta, agent, TOOLS[2])
    normal = pending_for(ta, agent, TOOLS[1], "s2")
    assert risk.BUTTON_REASON in sensitive["risk"] and sensitive["risk_tier"] == risk.BOTON
    assert normal["risk"] == [] and normal["risk_tier"] == risk.CONFIRMAR
    assert [item["action_id"] for item in inbox] == [sensitive["action_id"]]  # solo lo que exige boton va a la bandeja
    assert ta.public_action(sensitive)["risk"]  # el chat rechaza un "si" escrito cuando hay motivos de riesgo


def test_never_list_is_not_offered_and_cannot_be_confirmed_by_button_or_api(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = Agent()
    executed: list[str] = []
    ta = tool_agent(executed)
    action = pending_for(ta, agent, TOOLS[1])  # existia antes de prohibirla
    monkeypatch.setenv("AGENT_TOOLS_DENY", "gmail.reply")
    assert "responder_correo" not in {t.name for t in ta.tools_for(agent, "voice")}
    with pytest.raises(ActionError) as error:
        ta.confirm(agent=agent, action_id=action["action_id"], session_id="s1", client=None)
    assert error.value.status_code in {403, 409} and executed == []
    assert ta.pending.get(action["action_id"])["status"] != "done"


def test_confirmation_executes_exactly_once_and_expired_never_runs() -> None:
    agent = Agent()
    executed: list[str] = []
    ta = tool_agent(executed)
    action = pending_for(ta, agent, TOOLS[1])
    ta.confirm(agent=agent, action_id=action["action_id"], session_id="s1", client=None)
    again = ta.confirm(agent=agent, action_id=action["action_id"], session_id="s1", client=None)  # repetido: devuelve lo mismo
    assert executed == ["responder_correo"] and again is not None
    old = pending_for(ta, agent, TOOLS[1], "s3")
    ta.pending.transition(old["action_id"], "pending", "pending", {"expires_at": time.time() - 1})
    with pytest.raises(ActionError) as error:
        ta.confirm(agent=agent, action_id=old["action_id"], session_id="s3", client=None)
    assert error.value.status_code == 410 and executed == ["responder_correo"]


def test_propose_channel_offers_reads_and_safe_writes_only() -> None:
    agent = Agent()
    ta = tool_agent()
    assert {t.name for t in ta.tools_for(agent, "schedule")} == {"buscar_correos"}
    assert {t.name for t in ta.tools_for(agent, "schedule_propose")} == {"buscar_correos", "responder_correo"}


# ------------------------------------------------------------------ bandeja y disyuntor


@dataclass
class Answer:
    answer: str
    pending_action: dict[str, Any] | None = None


@dataclass
class FakeAgentService:
    tool_agent: ToolAgent
    agent: Agent
    channels: list[str] = field(default_factory=list)

    def chat(self, agent: Any, message: str, company_id: str, **kwargs: Any) -> Answer:
        self.channels.append(kwargs["channel"])
        if kwargs["channel"] != "schedule_propose":
            return Answer("Tienes un correo de ClubHx sin responder.")
        action = pending_for(self.tool_agent, agent, TOOLS[1], kwargs["session_id"])
        return Answer("Antes de ejecutar necesito tu confirmacion", self.tool_agent.public_action(action))

    def resolve_action_turn(self, *, agent: Any, action_id: str, session_id: str, decision: str, channel: str) -> Answer:
        if decision == "confirm":
            result = self.tool_agent.confirm(agent=agent, action_id=action_id, session_id=session_id, client=None)
        else:
            result = self.tool_agent.cancel(agent=agent, action_id=action_id, session_id=session_id, client=None)
        return Answer(result.answer)


def build() -> tuple[RoutineService, FakeAgentService, list[str], Agent]:
    agent = Agent()
    executed: list[str] = []
    fake = FakeAgentService(tool_agent(executed), agent)
    service = RoutineService(RoutineStore(Path(tempfile.mkdtemp()) / "r.db"), fake, agent_loader=lambda agent_id: agent)
    fake.tool_agent.on_pending = service.record_pending
    return service, fake, executed, agent


def routine(service: RoutineService, agent: Agent) -> dict[str, Any]:
    return service.create(agent, {"name": "Correos de ClubHx", "prompt": "Si llego correo de ClubHx propone un borrador de respuesta",
                                  "schedule": {"kind": "interval", "hours": 2}, "can_propose": True})


def test_routine_proposal_waits_in_the_inbox_and_runs_once_when_approved() -> None:
    service, fake, executed, agent = build()
    item = routine(service, agent)
    result = service.run(item["routine_id"], "manual")
    assert result["status"] == "propuso" and executed == [] and fake.channels == ["schedule_propose"]

    proposal = service.overview(agent)["proposals"][0]
    assert proposal["status"] == "pendiente" and proposal["origin"] == "rutina" and risk.PROPOSAL_REASON in proposal["risk"]
    assert proposal["expires_at"] - time.time() > 23 * 3600  # espera hasta 24 h, no los 10 min del chat
    action = fake.tool_agent.pending.get(proposal["action_id"])
    assert action["status"] == "pending" and risk.PROPOSAL_REASON in action["risk"]
    assert "Propone:" in service.notifications(agent)[0]["body"]

    assert service.decide(agent, proposal["action_id"], "approve", "user-1")["status"] == "aprobada"
    with pytest.raises(RoutineError):
        service.decide(agent, proposal["action_id"], "approve", "user-1")  # segunda aprobacion: no ejecuta de nuevo
    assert executed == ["responder_correo"]


def test_expired_proposal_cannot_be_approved() -> None:
    service, fake, executed, agent = build()
    item = routine(service, agent)
    service.run(item["routine_id"], "manual")
    proposal = service.overview(agent)["proposals"][0]
    service.clock = lambda: time.time() + 25 * 3600
    with pytest.raises(RoutineError):
        service.decide(agent, proposal["action_id"], "approve")
    assert executed == [] and service.store.proposal(agent.company_id, agent.agent_id, proposal["action_id"])["status"] == "vencida"


def test_three_rejections_pause_proposals_until_resumed() -> None:
    service, fake, executed, agent = build()
    item = routine(service, agent)
    for _ in range(3):
        service.run(item["routine_id"], "manual")
        proposal = next(p for p in service.overview(agent)["proposals"] if p["status"] == "pendiente")
        assert service.decide(agent, proposal["action_id"], "reject")["status"] == "rechazada"
    breaker = service.breaker(agent)
    assert breaker["paused"] and "3 propuestas" in breaker["reason"]
    assert any(n["title"] == "Propuestas pausadas" for n in service.notifications(agent))

    service.run(item["routine_id"], "manual")  # pausadas: la rutina sigue corriendo pero solo lee y avisa
    assert fake.channels[-1] == "schedule" and service.store.get(agent.company_id, agent.agent_id, item["routine_id"])["last_status"] == "avisada"
    assert service.resume_proposals(agent)["paused"] is False
    service.run(item["routine_id"], "manual")
    assert fake.channels[-1] == "schedule_propose" and executed == []


def test_approval_resets_the_consecutive_counter() -> None:
    service, fake, executed, agent = build()
    item = routine(service, agent)
    for decision in ("reject", "reject", "approve", "reject"):
        service.run(item["routine_id"], "manual")
        proposal = next(p for p in service.overview(agent)["proposals"] if p["status"] == "pendiente")
        service.decide(agent, proposal["action_id"], decision)
    assert service.breaker(agent)["paused"] is False and service.breaker(agent)["consecutive_rejections"] == 1
