"""
Herramientas de tareas largas para el propio agente (Jarvis), solo en canales del dueno (voice/internal):

- ``encargar_tarea`` (escritura: pasa por la confirmacion del ToolAgent). Solo crea el encargo y pide el plan; la
  ejecucion empieza cuando el dueno aprueba el plan con el boton de la consola.
- ``ver_tareas`` (lectura).

Se habilitan con el mismo ajuste que las rutinas por conversacion (``agent_routine_settings.agent_tools``). Nunca en
whatsapp, widget, api, mcp ni dentro de una rutina o de otra tarea.
"""

from __future__ import annotations

from typing import Any

from .service import TaskError, TaskNotFound, TaskService

TOOL_KEY_CREATE = "tasks.create"
TOOL_KEY_LIST = "tasks.list"
OWNER_CHANNELS = {None, "voice", "internal", "mobile"}


class TaskAgentTools:
    def __init__(self, service: TaskService) -> None:
        self.service = service

    def _enabled(self, agent: Any) -> bool:
        routines = self.service.routines
        return routines is not None and routines.store.agent_tools(agent.company_id, agent.agent_id)

    def tool_defs(self, agent: Any, channel: str | None) -> list[dict[str, Any]]:
        if channel not in OWNER_CHANNELS or not self._enabled(agent):
            return []
        return [
            {
                "name": "encargar_tarea", "key": TOOL_KEY_CREATE, "label": "Encargar tarea", "side_effect": "write",
                "description": (
                    "Encarga una tarea larga que hare en segundo plano, por ejemplo 'investiga tres proveedores de backups y "
                    "dejame una comparacion' o 'prepara respuestas a los correos de Cuprum de esta semana'. Primero preparo un "
                    "plan que el usuario aprueba en la consola (Agente -> Tareas); despues investigo solo con lecturas y dejo un "
                    "BORRADOR para revisar. Nunca envia ni modifica nada por su cuenta. Usala para trabajos de varios pasos; "
                    "para una pregunta rapida responde directo."
                ),
                "params": [
                    {"name": "encargo", "type": "string", "required": True, "multiline": True,
                     "description": "Que hay que hacer y que entregar, con el detalle que dio el usuario"},
                    {"name": "titulo", "type": "string", "required": False, "description": "Titulo corto"},
                    {"name": "presupuesto_usd", "type": "number", "required": False,
                     "description": f"Tope de gasto en USD ({self.service.default_budget:.2f} por defecto)"},
                ],
            },
            {
                "name": "ver_tareas", "key": TOOL_KEY_LIST, "label": "Ver tareas", "side_effect": "read",
                "description": "Lista las tareas encargadas con su estado (esperando aprobacion, ejecutando, terminada...) y el inicio del borrador.",
                "params": [{"name": "cantidad", "type": "number", "required": False, "description": "Cuantas (5 por defecto)"}],
            },
        ]

    def execute_tool(self, agent: Any, key: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        try:
            if key == TOOL_KEY_CREATE:
                task = self.service.create(agent, {"request": args.get("encargo"), "title": args.get("titulo"),
                                                   "budget_usd": args.get("presupuesto_usd")},
                                           created_by=f"{agent.name} (conversación)")
                return {"ok": True, "execution_id": task["task_id"],
                        "output": {"ok": True, "action": "tasks.create", "tarea": task["title"],
                                   "resumen": (f"Encargo «{task['title']}» recibido. Preparo el plan y te aviso; empiezo cuando lo "
                                               "apruebes en la consola (Agente → Tareas).")}}
            if key == TOOL_KEY_LIST:
                limit = max(1, min(int(args.get("cantidad") or 5), 20))
                tasks = self.service.overview(agent)["tasks"][:limit]
                return {"ok": True, "output": {"tareas": [
                    {"titulo": item["title"], "estado": item["status"].replace("_", " "),
                     "costo_usd": item["total_spent_usd"], "borrador": (item.get("result") or "")[:600]} for item in tasks]}}
        except (TaskError, TaskNotFound) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": f"Herramienta desconocida: {key}"}
