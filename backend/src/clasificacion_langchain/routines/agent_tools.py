"""
Herramientas de rutinas para el propio agente (Jarvis), solo en canales del dueno (voice/internal):

- ``programar_rutina`` (escritura: pasa por la confirmacion del ToolAgent).
- ``ver_rutinas`` y ``ver_avisos`` (lectura).

Opt-in por agente (ajuste de la consola). Nunca en whatsapp, widget, api, mcp ni dentro de una rutina (canal schedule):
una rutina no puede crear otras.
"""

from __future__ import annotations

from typing import Any

from .service import DAY_PRESETS, RoutineError, RoutineNotFound, RoutineService

TOOL_KEY_CREATE = "routines.create"
TOOL_KEY_LIST = "routines.list"
TOOL_KEY_NOTICES = "routines.notices"
OWNER_CHANNELS = {None, "voice", "internal", "mobile"}


class RoutineAgentTools:
    def __init__(self, service: RoutineService) -> None:
        self.service = service

    def tool_defs(self, agent: Any, channel: str | None) -> list[dict[str, Any]]:
        if channel not in OWNER_CHANNELS or not self.service.store.agent_tools(agent.company_id, agent.agent_id):
            return []
        return [
            {
                "name": "programar_rutina", "key": TOOL_KEY_CREATE, "label": "Programar rutina", "side_effect": "write",
                "description": (
                    "Programa una rutina que corre sola en un horario y le deja un aviso al usuario: por ejemplo 'todos los dias "
                    "a las 8:30 resume mi correo y mi agenda' o 'cada 2 horas revisa si llego algo de ClubHx'. Las rutinas solo "
                    "LEEN (correo, agenda, memoria, biblioteca) y avisan; nunca envian ni modifican nada. Usa 'hora' para una "
                    "hora fija o 'cada_horas' para un intervalo. En 'instruccion' escribe que debe revisar y que avisar."
                ),
                "params": [
                    {"name": "nombre", "type": "string", "required": True, "description": "Nombre corto de la rutina"},
                    {"name": "instruccion", "type": "string", "required": True, "multiline": True,
                     "description": "Que revisar y que avisar"},
                    {"name": "hora", "type": "string", "required": False, "description": "Hora fija HH:MM (24 h)"},
                    {"name": "dias", "type": "enum", "required": False, "enum": list(DAY_PRESETS),
                     "description": "Dias de la hora fija (todos por defecto)"},
                    {"name": "cada_horas", "type": "number", "required": False, "description": "Intervalo en horas (1 a 24)"},
                ],
            },
            {
                "name": "ver_rutinas", "key": TOOL_KEY_LIST, "label": "Ver rutinas", "side_effect": "read",
                "description": "Lista las rutinas programadas del usuario con su horario, si estan activas y su ultima corrida.",
                "params": [],
            },
            {
                "name": "ver_avisos", "key": TOOL_KEY_NOTICES, "label": "Ver avisos", "side_effect": "read",
                "description": "Lee los ultimos avisos que dejaron las rutinas (resumenes, alertas).",
                "params": [{"name": "cantidad", "type": "number", "required": False, "description": "Cuantos (5 por defecto)"}],
            },
        ]

    def _existing(self, agent: Any, name: str, schedule: dict[str, Any]) -> dict[str, Any] | None:
        """Una rutina con el mismo nombre y el mismo horario ya guardada."""
        wanted = " ".join(name.lower().split())
        for item in self.service.store.list(agent.company_id, agent.agent_id):
            current = item.get("schedule") or {}
            if (wanted and " ".join(str(item.get("name") or "").lower().split()) == wanted
                    and current.get("kind") == schedule.get("kind")
                    and str(current.get("time") or current.get("hours") or "") == str(schedule.get("time") or schedule.get("hours") or "")):
                return item
        return None

    def execute_tool(self, agent: Any, key: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        try:
            if key == TOOL_KEY_CREATE:
                if args.get("cada_horas"):
                    schedule: dict[str, Any] = {"kind": "interval", "hours": args["cada_horas"]}
                else:
                    schedule = {"kind": "daily", "time": str(args.get("hora") or ""), "days": args.get("dias") or "todos"}
                prompt = str(args.get("instruccion") or "")
                same = self._existing(agent, str(args.get("nombre") or ""), schedule)
                if same is not None:
                    # Ya existe (el modelo la volvio a proponer al leer el historial): no se duplica.
                    view = self.service.view(same)
                    return {"ok": True, "output": {"ok": True, "action": "routines.exists",
                                                   "resumen": f"La rutina «{same['name']}» ya estaba programada: {view['schedule_label']}. No la dupliqué.",
                                                   "rutina": same["name"]}}
                # El dueno confirmo esta rutina en su canal: si lee correo o agenda y la lectura en el navegador esta
                # activada, queda autorizada (no se le vuelve a preguntar con boton).
                browser = self.service.store.settings(agent.company_id, agent.agent_id)["browser_read"] and self.service.needs_browser(prompt)
                routine = self.service.create(agent, {"name": args.get("nombre"), "prompt": prompt, "schedule": schedule,
                                                      "browser_access": "si" if browser else ""},
                                              created_by=f"{agent.name} (conversación)")
                lectura = (" Leerá tu correo y agenda en tu Chrome, solo lectura." if browser else
                           " Ojo: las rutinas aún no pueden leer tu correo ni tu agenda; actívalo en Agente → Rutinas ('leer en el navegador')."
                           if self.service.needs_browser(prompt) else "")
                return {"ok": True, "execution_id": routine["routine_id"],
                        "output": {"ok": True, "action": "routines.create",
                                   "resumen": f"Rutina «{routine['name']}» programada: {routine['schedule_label']}.{lectura}",
                                   "rutina": routine["name"]}}
            if key == TOOL_KEY_LIST:
                routines = self.service.store.list(agent.company_id, agent.agent_id)
                return {"ok": True, "output": {"rutinas": [
                    {"nombre": item["name"], "horario": self.service.view(item)["schedule_label"], "activa": item["enabled"],
                     "ultima": item["last_status"] or "sin corridas"} for item in routines]}}
            if key == TOOL_KEY_NOTICES:
                limit = max(1, min(int(args.get("cantidad") or 5), 20))
                return {"ok": True, "output": {"avisos": [
                    {"titulo": item["title"], "texto": item["body"][:1200], "estado": item["status"]}
                    for item in self.service.notifications(agent, limit=limit)]}}
        except (RoutineError, RoutineNotFound) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": f"Herramienta desconocida: {key}"}
