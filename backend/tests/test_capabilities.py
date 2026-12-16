"""Mapa de capacidades, segunda pasada cuando el agente se rinde, agenda en el Chrome del PC y rutinas que leen con
autorizacion por boton."""

from __future__ import annotations

import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
CLIENT = ROOT.parent / "clients" / "jarvis_local"
for path in (SRC, CLIENT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import browser_guard  # noqa: E402
import local_tools as pc  # noqa: E402  (lo que corre en el PC)
from clasificacion_langchain.agents import capabilities  # noqa: E402
from clasificacion_langchain.agents.tool_agent import AgentTool, LlmTurn, ToolAgent, intent_tool  # noqa: E402
from clasificacion_langchain.local_tools import LocalToolService, LocalToolStore  # noqa: E402
from clasificacion_langchain.local_tools.service import routine_browser_read  # noqa: E402
from clasificacion_langchain.routines import RoutineAgentTools, RoutineService, RoutineStore  # noqa: E402


@dataclass
class Agent:
    agent_id: str = "jarvis"
    company_id: str = "jarvis-personal"
    name: str = "Jarvis"


def tool(name: str, kind: str = "local", key: str = "", side_effect: str = "read", params: list | None = None) -> AgentTool:
    return AgentTool(name=name, kind=kind, label=name, description="d", side_effect=side_effect, params=params or [], key=key or name)


def local_service() -> LocalToolService:
    svc = LocalToolService(LocalToolStore(Path(tempfile.mkdtemp()) / "local.db"))
    svc.heartbeat(Agent(), "pc", "PC", {"web": True, "browser_sites": ["calendar.google.com", "mail.google.com", "outlook.office.com"],
                                        "browser_read_only": ["calendar.google.com", "mail.google.com", "outlook.office.com"]})
    return svc


# ------------------------------------------------------------------ mapa de capacidades


def test_map_groups_tools_by_capability_and_names_the_missing_ones() -> None:
    tools = [tool("revisar_correo", key="local.mail_read"), tool("buscar_en_web", key="local.web_search"),
             tool("usar_navegador", key="local.browser_task", params=[{"name": "sitio", "enum": ["outlook.office.com"]}]),
             tool("programar_rutina", kind="routines", side_effect="write")]
    text = capabilities.capability_prompt(tools)
    assert "Leer correo: revisar_correo (Chrome del PC, solo lectura)" in text
    assert "Ver agenda / calendario: sin via directa" in text  # dice que falta y como conectarlo
    assert "usar_navegador (Claude Code con el Chrome del PC: outlook.office.com)" in text
    assert "NO la ejecutes todavia" in text
    # Un bot sin herramientas del dueno (vendedor, widget) no recibe el mapa.
    assert capabilities.capability_prompt([tool("buscar_producto", kind="flow")]) == ""


def test_gave_up_and_proposal_detection() -> None:
    assert capabilities.gave_up("Lo siento, no tengo acceso a tu agenda.")
    assert capabilities.gave_up("No puedo revisar tu calendario desde aquí")
    assert not capabilities.gave_up("Tienes 3 reuniones hoy.")
    assert capabilities.proposes_route("Tu agenda no está conectada, pero puedo leerla en tu Chrome. ¿Lo hago?")
    assert not capabilities.proposes_route("No tengo acceso. Lo siento.")
    assert not capabilities.proposes_route("No tengo acceso directo a tu agenda. Sin embargo, puedo guiarte sobre cómo hacerlo tú "
                                           "mismo. Si quieres, puedo darte instrucciones para configurar un recordatorio. ¿Te gustaría eso?")
    assert capabilities.proposes_route("No hay conector de calendario, pero puedo armarte una rutina que lo revise en tu Chrome. ¿La creo?")


@dataclass
class ScriptedClient:
    turns: list[LlmTurn]
    systems: list[str] = field(default_factory=list)

    def complete(self, system: str, messages: list[dict[str, Any]], tools: Any, allow_tools: bool = True, **_: Any) -> LlmTurn:
        self.systems.append(system)
        return self.turns.pop(0)


def agent_runner() -> ToolAgent:
    return ToolAgent(toolkit=SimpleNamespace(), pending=SimpleNamespace())  # type: ignore[arg-type]


def test_second_pass_proposes_another_route_instead_of_giving_up() -> None:
    tools = [tool("usar_navegador", key="local.browser_task", params=[{"name": "sitio", "enum": ["outlook.office.com"]}]),
             tool("programar_rutina", kind="routines", side_effect="write")]
    client = ScriptedClient([LlmTurn(text="No tengo acceso a tu agenda.", tool_calls=[]),
                             LlmTurn(text="Tu agenda no está conectada directo, pero puedo leer tu calendario de Outlook en tu Chrome. ¿Lo hago?",
                                     tool_calls=[])])
    result = agent_runner().run(agent=Agent(), client=client, system="sys", messages=[{"role": "user", "content": "que tengo hoy?"}],
                                session_id="s1", tools=tools)
    assert result.answer.endswith("¿Lo hago?")
    assert result.tool_calls == [{"name": capabilities.PROPOSED_ROUTE, "label": "Propuso otra via", "side_effect": "read",
                                  "status": "proposed", "duration_ms": 0}]
    assert capabilities.REROUTE_NOTE in client.systems[1] and capabilities.REROUTE_NOTE not in client.systems[0]


def test_second_pass_runs_once_and_keeps_an_honest_refusal() -> None:
    tools = [tool("programar_rutina", kind="routines", side_effect="write")]
    client = ScriptedClient([LlmTurn(text="No tengo acceso a tu cuenta del banco.", tool_calls=[]),
                             LlmTurn(text="No tengo acceso a tu cuenta del banco; no hay forma de conectarla.", tool_calls=[])])
    result = agent_runner().run(agent=Agent(), client=client, system="sys", messages=[{"role": "user", "content": "saldo?"}],
                                session_id="s1", tools=tools)
    assert len(client.systems) == 2 and result.tool_calls == []  # sin botones de "otra via"
    # Sin herramientas del dueno no hay segunda pasada (un bot de ventas no gasta otra llamada).
    client = ScriptedClient([LlmTurn(text="No puedo ver eso.", tool_calls=[])])
    agent_runner().run(agent=Agent(), client=client, system="sys", messages=[{"role": "user", "content": "x"}], session_id="s1",
                       tools=[tool("buscar_producto", kind="flow")])
    assert len(client.systems) == 1


def test_agenda_is_forced_but_scheduling_a_routine_is_not_reading_now() -> None:
    tools = {name: object() for name in ("revisar_correo", "revisar_agenda")}
    user = lambda text: [{"role": "user", "content": text}]  # noqa: E731
    assert intent_tool(user("que tengo hoy en mi agenda?"), tools) == "revisar_agenda"
    assert intent_tool(user("revisa mi calendario de outlook"), tools) == "revisar_agenda"
    assert intent_tool(user("revisa mi correo de outlook"), tools) == "revisar_correo"
    # Lo que se repite o es para despues: sin programar_rutina no se fuerza nada; con ella, se fuerza (pide confirmacion).
    assert intent_tool(user("ármame una rutina que todos los días revise mi correo"), tools) is None
    assert intent_tool(user("cada mañana resume mi agenda"), tools) is None
    assert intent_tool(user("recuérdame revisar el correo"), tools) is None
    with_routines = {**tools, "programar_rutina": object()}
    assert intent_tool(user("todos los días a las 9 revísame la agenda y avísame qué tengo"), with_routines) == "programar_rutina"
    assert intent_tool(user("créame una rutina para revisar mi correo cada mañana"), with_routines) == "programar_rutina"
    assert intent_tool(user("recuérdame mañana llamar al banco"), with_routines) == "programar_rutina"
    assert intent_tool(user("encárgate de investigar proveedores todos los días"), with_routines) is None
    assert intent_tool(user("¿qué rutinas tengo?"), with_routines) is None
    assert intent_tool(user("qué tenía que hacer todos los días a las 9"), with_routines) is None
    assert intent_tool(user("¿me recordaste algo para las 9 todos los días?"), with_routines) is None
    assert intent_tool(user("qué tengo hoy en mi agenda"), with_routines) == "revisar_agenda"


def test_files_and_screenshot_requests_force_the_tool() -> None:
    tools = {name: object() for name in ("listar_archivos", "captura_de_pantalla", "programar_rutina")}
    user = lambda text: [{"role": "user", "content": text}]  # noqa: E731
    assert intent_tool(user("¿qué proyectos tengo en el escritorio?"), tools) == "listar_archivos"
    assert intent_tool(user("muéstrame los archivos de descargas"), tools) == "listar_archivos"
    assert intent_tool(user("mándame un pantallazo"), tools) == "captura_de_pantalla"
    assert intent_tool(user("manda una captura de mi pantalla"), tools) == "captura_de_pantalla"
    # Enviar algo a terceros o programarlo no se fuerza; sin la herramienta tampoco.
    assert intent_tool(user("envíale el archivo a Juan"), tools) is None
    assert intent_tool(user("todos los días mándame un pantallazo"), tools) == "programar_rutina"
    assert intent_tool(user("mándame un pantallazo"), {"listar_archivos": object()}) is None


# ------------------------------------------------------------------ agenda en el Chrome del PC


def test_check_calendar_is_a_read_only_browser_job_with_the_agenda_view() -> None:
    svc, agent = local_service(), Agent()
    defs = {item["name"]: item for item in svc.tool_defs(agent, "mobile")}
    assert defs["revisar_agenda"]["params"][0]["enum"] == ["google", "outlook_trabajo"]
    assert defs["revisar_agenda"]["side_effect"] == "read"
    claims: list[Any] = []

    def runner() -> None:
        import time
        for _ in range(50):
            job = svc.claim(agent, "pc")
            if job:
                claims.append(job)
                svc.complete(agent, job["job_id"], "pc", True, {"resultado": "2 reuniones"}, None)
                return
            time.sleep(0.05)

    thread = threading.Thread(target=runner)
    thread.start()
    result = svc.execute_tool(agent, "local.calendar_read", {"calendario": "google", "pedido": "reuniones de hoy"}, "s1")
    thread.join()
    assert result["ok"] and claims[0]["tool"] == "local.browser_task"
    assert claims[0]["args"] == {"sitio": "calendar.google.com", "instruccion": "Revisa mi agenda: reuniones de hoy", "vista": "agenda"}


def test_routines_read_mail_and_calendar_only_when_authorized() -> None:
    svc, agent = local_service(), Agent()
    names = lambda channel: {item["name"] for item in svc.tool_defs(agent, channel)}  # noqa: E731
    assert not {"revisar_correo", "revisar_agenda"} & names("schedule")
    with routine_browser_read(True):
        assert {"revisar_correo", "revisar_agenda"} <= names("schedule")
        assert "usar_navegador" not in names("schedule")  # nunca clics desde una rutina
        assert not {"revisar_correo", "revisar_agenda"} & names("whatsapp")
    assert not {"revisar_correo", "revisar_agenda"} & names("schedule")


def test_pc_reads_the_calendar_from_the_agenda_view_and_the_guard_blocks_new_events() -> None:
    prompts: list[str] = []
    config = {"sitios_navegador": ["calendar.google.com"], "sitios_solo_lectura": ["calendar.google.com"]}
    result = pc.browser_task(config, "Revisa mi agenda: hoy", "calendar.google.com", view="agenda",
                             runner=lambda prompt, allowed, read_only=False: prompts.append(prompt) or "Nada hoy")
    assert result["inicio"] == "https://calendar.google.com/calendar/u/0/r/agenda" and "Hoy es" in prompts[0]
    assert "hora de inicio" in prompts[0]
    allowed = ["calendar.google.com:leer", "outlook.office.com:leer"]
    url = lambda value: {"tool_input": {"url": value}}  # noqa: E731
    assert browser_guard.decide(url("https://calendar.google.com/calendar/u/0/r/week/2026/12/15"), allowed) is None
    assert browser_guard.decide(url("https://outlook.office.com/calendar/view/week"), allowed) is None
    for bad in ("https://calendar.google.com/calendar/u/0/r/eventedit", "https://outlook.office.com/calendar/deeplink/compose",
                "https://outlook.office.com/calendar/action/compose"):
        assert browser_guard.decide(url(bad), allowed) is not None


# ------------------------------------------------------------------ rutinas: autorizacion por boton


@dataclass
class FakeChat:
    browser_seen: list[bool] = field(default_factory=list)

    def chat(self, agent: Any, message: str, company_id: str, **kwargs: Any) -> Any:
        svc = local_service()
        self.browser_seen.append("revisar_agenda" in {item["name"] for item in svc.tool_defs(agent, kwargs["channel"])})
        return SimpleNamespace(answer="Hoy tienes 2 reuniones.")


def build() -> tuple[RoutineService, FakeChat, Agent]:
    chat, agent = FakeChat(), Agent()
    store = RoutineStore(Path(tempfile.mkdtemp()) / "routines.db")
    return RoutineService(store, chat, agent_loader=lambda _: agent), chat, agent


def test_a_routine_asks_once_with_buttons_and_reads_after_approval() -> None:
    service, chat, agent = build()
    routine = service.create(agent, {"name": "Mañana", "prompt": "Resume mi agenda de hoy",
                                     "schedule": {"kind": "daily", "time": "08:00"}})
    service.run(routine["routine_id"], "manual")
    assert chat.browser_seen == [False]  # sin el ajuste del agente: ni pregunta ni lee
    service.set_browser_read(agent, True)
    service.run(routine["routine_id"], "manual")
    service.run(routine["routine_id"], "manual")
    assert chat.browser_seen == [False, False, False]
    asks = [item for item in service.notifications(agent) if "¿La autorizo?" in item["body"]]
    assert len(asks) == 1  # pregunta una sola vez
    assert service.store.get(agent.company_id, agent.agent_id, routine["routine_id"])["browser_access"] == "pedido"
    assert "Leerá" not in service.decide_browser(agent, routine["routine_id"], allow=True)
    service.run(routine["routine_id"], "manual")
    assert chat.browser_seen[-1] is True
    service.decide_browser(agent, routine["routine_id"], allow=False)
    service.run(routine["routine_id"], "manual")
    assert chat.browser_seen[-1] is False


def test_a_routine_the_owner_confirmed_in_chat_is_already_authorized() -> None:
    service, _, agent = build()
    tools = RoutineAgentTools(service)
    service.set_browser_read(agent, True)
    out = tools.execute_tool(agent, "routines.create", {"nombre": "Correo", "instruccion": "Resume mis correos no leidos", "hora": "08:00"}, "s")
    assert out["ok"] and "Chrome" in out["output"]["resumen"]
    assert service.store.list(agent.company_id, agent.agent_id)[0]["browser_access"] == "si"
    service.set_browser_read(agent, False)
    out = tools.execute_tool(agent, "routines.create", {"nombre": "Agenda", "instruccion": "Resume mi agenda", "hora": "09:00"}, "s")
    assert "actívalo en Agente → Rutinas" in out["output"]["resumen"]
    again = tools.execute_tool(agent, "routines.create", {"nombre": "agenda ", "instruccion": "Resume mi agenda", "hora": "09:00"}, "s")
    assert again["output"]["action"] == "routines.exists"
    assert len(service.store.list(agent.company_id, agent.agent_id)) == 2


def test_owner_buttons_authorize_a_routine_and_answer_a_route_proposal() -> None:
    from clasificacion_langchain.channels import whatsapp_owner

    service, _, agent = build()
    routine = service.create(agent, {"name": "Mañana", "prompt": "Resume mi agenda", "schedule": {"kind": "daily", "time": "08:00"}})
    runtime = SimpleNamespace(routine_service=service)
    reply = whatsapp_owner.decide_button(runtime, agent, SimpleNamespace(text=f"rba:{routine['routine_id']}", from_number="569"))
    assert "puede leer" in reply
    assert service.store.get(agent.company_id, agent.agent_id, routine["routine_id"])["browser_access"] == "si"
    assert whatsapp_owner.ROUTE_REPLIES["sug:aceptar"].startswith("Sí")
    assert whatsapp_owner.proposes_route(SimpleNamespace(tool_calls=[{"name": capabilities.PROPOSED_ROUTE}]))
    assert not whatsapp_owner.proposes_route(SimpleNamespace(tool_calls=[]))
