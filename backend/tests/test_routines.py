"""Rutinas programadas: horarios, disparo unico, NO_REPLY, topes, avisos y solo lectura impuesta en el canal schedule."""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import pytest  # noqa: E402

from clasificacion_langchain.routines import (  # noqa: E402
    RoutineAgentTools, RoutineError, RoutineService, RoutineStore, describe, next_run, normalize_schedule,
)

TZ = ZoneInfo("America/Santiago")


def ts(*args: int) -> float:
    return datetime(*args, tzinfo=TZ).timestamp()


@dataclass
class Agent:
    agent_id: str = "jarvis"
    company_id: str = "jarvis-personal"
    name: str = "Jarvis"


@dataclass
class Answer:
    answer: str


@dataclass
class FakeChat:
    replies: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def chat(self, agent: Any, message: str, company_id: str, **kwargs: Any) -> Answer:
        self.calls.append({"message": message, **kwargs})
        return Answer(self.replies.pop(0) if self.replies else "NO_REPLY")


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def build(now: float) -> tuple[RoutineService, FakeChat, Clock, Agent]:
    clock = Clock(now)
    chat = FakeChat()
    agent = Agent()
    store = RoutineStore(Path(tempfile.mkdtemp()) / "routines.db", clock=clock)
    service = RoutineService(store, chat, agent_loader=lambda agent_id: agent if agent_id == agent.agent_id else None, clock=clock)
    return service, chat, clock, agent


def test_schedules_validate_and_compute_next_run_in_the_routine_timezone() -> None:
    assert normalize_schedule({"kind": "daily", "time": "8:30", "days": "lunes_a_viernes"}) == {
        "kind": "daily", "time": "08:30", "days": [0, 1, 2, 3, 4]}
    for bad in ({"kind": "daily", "time": "25:00"}, {"kind": "interval", "hours": 0}, {"kind": "cron"}, {"kind": "daily", "time": "08:00", "days": [7]}):
        with pytest.raises(RoutineError):
            normalize_schedule(bad)

    weekdays = normalize_schedule({"kind": "daily", "time": "08:30", "days": "lunes_a_viernes"})
    friday_night = ts(2026, 12, 11, 22, 0)  # viernes
    assert datetime.fromtimestamp(next_run(weekdays, "America/Santiago", friday_night), TZ) == datetime(2026, 12, 14, 8, 30, tzinfo=TZ)
    before = ts(2026, 12, 14, 8, 0)
    assert next_run(weekdays, "America/Santiago", before) == ts(2026, 12, 14, 8, 30)
    assert next_run(weekdays, "America/Santiago", ts(2026, 12, 14, 8, 30)) == ts(2026, 12, 15, 8, 30)  # estrictamente despues

    every_two = normalize_schedule({"kind": "interval", "hours": 2})
    assert next_run(every_two, "America/Santiago", ts(2026, 12, 14, 9, 40)) == ts(2026, 12, 14, 11, 0)
    # Con ventana 09:00-18:00 el siguiente despues de las 17:10 salta a la manana.
    assert next_run(every_two, "America/Santiago", ts(2026, 12, 14, 17, 10), "09:00", "18:00") == ts(2026, 12, 15, 9, 0)
    assert describe(weekdays) == "de lunes a viernes a las 08:30" and describe(every_two) == "cada 2 horas"


def test_sweep_fires_once_notifies_and_reschedules() -> None:
    service, chat, clock, agent = build(ts(2026, 12, 14, 8, 0))
    routine = service.create(agent, {"name": "Resumen de la manana", "prompt": "Resume mi correo y mi agenda de hoy",
                                     "schedule": {"kind": "daily", "time": "08:30"}})
    assert routine["next_run_at"] == ts(2026, 12, 14, 8, 30) and routine["schedule_label"] == "todos los dias a las 08:30"
    assert service.sweep() == []

    clock.now = ts(2026, 12, 14, 8, 31)
    chat.replies.append("Tienes 3 correos importantes y una reunion a las 11.")
    assert service.sweep() == [routine["routine_id"]]
    assert service.sweep() == []  # ya reclamada: no se repite
    call = chat.calls[0]
    assert call["channel"] == "schedule" and call["origin"] == "routine" and "NO_REPLY" in call["message"]
    assert call["subject"] is None  # sin creador ni dueno no se usa la memoria de nadie
    saved = service.store.get(agent.company_id, agent.agent_id, routine["routine_id"])
    assert saved["next_run_at"] == ts(2026, 12, 15, 8, 30) and saved["last_status"] == "avisada"

    notices = service.notifications(agent)
    assert notices[0]["title"] == "Resumen de la manana" and "reunion" in notices[0]["body"]
    claimed = service.claim_desktop(agent)
    assert [n["notification_id"] for n in claimed] == [notices[0]["notification_id"]] and service.claim_desktop(agent) == []
    service.mark_read(agent, notices[0]["notification_id"])
    assert service.notifications(agent)[0]["status"] == "leida"


def test_no_reply_creates_no_notice_and_paused_or_outside_window_is_skipped() -> None:
    service, chat, clock, agent = build(ts(2026, 12, 14, 8, 0))
    routine = service.create(agent, {"name": "Algo de ClubHx", "prompt": "Avisame si llego correo de ClubHx",
                                     "schedule": {"kind": "interval", "hours": 1}, "active_from": "09:00", "active_to": "18:00"})
    chat.replies.append("NO_REPLY")
    assert service.run(routine["routine_id"], "manual")["status"] == "sin_novedad"
    assert service.notifications(agent) == []

    clock.now = ts(2026, 12, 14, 20, 0)
    assert service.run(routine["routine_id"], "horario")["status"] == "omitida"  # fuera de la ventana
    service.update(agent, routine["routine_id"], {"enabled": False})
    assert service.run(routine["routine_id"], "horario")["detail"] == "Rutina pausada"
    assert service.store.get(agent.company_id, agent.agent_id, routine["routine_id"])["next_run_at"] is None


def test_limits_and_validation() -> None:
    service, chat, clock, agent = build(ts(2026, 12, 14, 10, 0))
    service.max_runs_per_day = 2
    routine = service.create(agent, {"name": "Prueba", "prompt": "Revisa la agenda de hoy", "schedule": {"kind": "interval", "hours": 1}})
    chat.replies += ["uno", "dos", "tres"]
    assert service.run(routine["routine_id"], "manual")["status"] == "avisada"
    assert service.run(routine["routine_id"], "manual")["status"] == "avisada"
    assert "Tope" in service.run(routine["routine_id"], "manual")["detail"]
    for bad in ({"name": "x", "prompt": "Revisa la agenda", "schedule": {"kind": "interval", "hours": 1}},
                {"name": "Corta", "prompt": "hola", "schedule": {"kind": "interval", "hours": 1}},
                {"name": "Zona", "prompt": "Revisa la agenda", "schedule": {"kind": "interval", "hours": 1}, "timezone": "Marte/Base"},
                {"name": "Ventana", "prompt": "Revisa la agenda", "schedule": {"kind": "interval", "hours": 1}, "active_from": "09:00"}):
        with pytest.raises(RoutineError):
            service.create(agent, bad)
    service.max_routines = 1
    with pytest.raises(RoutineError):
        service.create(agent, {"name": "Otra", "prompt": "Revisa la agenda", "schedule": {"kind": "interval", "hours": 1}})


def test_jobs_queue_receives_the_run_and_errors_are_recorded() -> None:
    service, chat, clock, agent = build(ts(2026, 12, 14, 8, 0))

    class Jobs:
        def __init__(self) -> None:
            self.handlers: dict[str, Any] = {}
            self.submitted: list[dict[str, Any]] = []

        def register(self, kind: str, handler: Any) -> None:
            self.handlers[kind] = handler

        def submit(self, kind: str, **kwargs: Any) -> None:
            self.submitted.append({"kind": kind, **kwargs})

    jobs = Jobs()
    service.use_jobs(jobs)
    routine = service.create(agent, {"name": "Cola", "prompt": "Revisa la agenda de hoy", "schedule": {"kind": "daily", "time": "08:15"}})
    clock.now = ts(2026, 12, 14, 8, 20)
    service.sweep()
    assert jobs.submitted[0]["kind"] == "routine_run" and jobs.submitted[0]["payload"]["routine_id"] == routine["routine_id"]
    assert chat.calls == []  # corre el worker, no el barrido

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("sin LLM")

    chat.chat = broken  # type: ignore[method-assign]
    jobs.handlers["routine_run"](jobs.submitted[0]["payload"])
    assert service.store.get(agent.company_id, agent.agent_id, routine["routine_id"])["last_status"] == "error"


def test_schedule_channel_only_gets_read_tools_and_routine_tools_only_for_the_owner() -> None:
    from clasificacion_langchain.agents.tool_agent import AgentTool, ToolAgent

    service, chat, clock, agent = build(ts(2026, 12, 14, 8, 0))

    class Toolkit:
        def resolve(self, agent_: Any) -> list[AgentTool]:
            return [AgentTool(name="leer_correos", kind="action", label="Leer", description="Gmail", side_effect="read", params=[], key="gmail.search"),
                    AgentTool(name="enviar_correo", kind="action", label="Enviar", description="Gmail", side_effect="write", params=[], key="gmail.send")]

        def config(self, agent_: Any) -> dict[str, Any]:
            return {}

    tool_agent = ToolAgent(Toolkit(), pending=None)  # type: ignore[arg-type]
    tool_agent.routines = RoutineAgentTools(service)
    names = lambda channel: {tool.name for tool in tool_agent.tools_for(agent, channel)}  # noqa: E731
    assert names("voice") == {"leer_correos", "enviar_correo"}  # opt-in: sin el ajuste no hay herramientas de rutinas
    service.set_agent_tools(agent, True)
    assert service.overview(agent)["agent_tools"] is True
    assert names("schedule") == {"leer_correos"}  # sin escrituras ni rutinas dentro de una rutina
    assert {"enviar_correo", "programar_rutina", "ver_rutinas", "ver_avisos"} <= names("voice")
    assert "programar_rutina" not in names("whatsapp") and "programar_rutina" not in names("mcp")

    service.set_agent_tools(agent, True, owner_user_id="user-felipe")
    tools = RoutineAgentTools(service)
    created = tools.execute_tool(agent, "routines.create", {"nombre": "Agenda", "instruccion": "Resume mi agenda de hoy",
                                                            "hora": "07:45", "dias": "lunes_a_viernes"}, "s1")
    assert created["ok"] and "lunes a viernes a las 07:45" in created["output"]["resumen"]
    interval = tools.execute_tool(agent, "routines.create", {"nombre": "ClubHx", "instruccion": "Avisame si llega algo de ClubHx",
                                                             "cada_horas": 2}, "s1")
    assert interval["ok"] and "cada 2 horas" in interval["output"]["resumen"]
    listed = tools.execute_tool(agent, "routines.list", {}, "s1")["output"]["rutinas"]
    assert {item["nombre"] for item in listed} == {"Agenda", "ClubHx"}
    bad = tools.execute_tool(agent, "routines.create", {"nombre": "Mala", "instruccion": "Revisa la agenda", "hora": "29:00"}, "s1")
    assert bad["ok"] is False and "Hora invalida" in bad["error"]
    # La rutina creada por conversacion corre con la memoria de quien activo las rutinas.
    chat.replies.append("Hoy tienes la reunion con Cuprum a las 11.")
    service.run(created["execution_id"], "manual")
    assert chat.calls[-1]["subject"].subject_id == "user-felipe" and chat.calls[-1]["subject"].kind == "console"
    console = service.create(agent, {"name": "Consola", "prompt": "Resume mi agenda de hoy", "schedule": {"kind": "interval", "hours": 3}},
                             created_by="user-otro")
    service.run(console["routine_id"], "manual")
    assert chat.calls[-1]["subject"].subject_id == "user-otro"
