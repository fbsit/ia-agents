"""CodingService (fase 26): el agente delega tareas de codigo a un runner LOCAL (Jarvis en el PC del dueno).

El codigo vive en el PC y Claude Code corre ahi con la cuenta del usuario (sin API key): el motor solo
encola. Flujo: el agente llama `tarea_de_codigo` (escritura -> confirmacion del usuario) -> la tarea queda
en cola -> el runner local la toma, trabaja en una rama aislada (git worktree), corre las validaciones del
proyecto y reporta. Mismo contrato que MemoryService/SkillService para el ToolAgent.

Seguridad: la herramienta solo existe en agentes habilitados (coding_settings) y en canales del dueno
(voice / internal / consola), nunca en WhatsApp ni en el widget publico.
"""

from __future__ import annotations

import time
from typing import Any

from .store import CodingStore

TOOL_KEY_TASK = "coding.task"
TOOL_KEY_QUERY = "coding.query"
TOOL_KEY_STATUS = "coding.status"
ALLOWED_CHANNELS = {None, "voice", "internal", "mobile"}  # canales del dueno; nunca api, mcp, whatsapp ni widget
RUNNER_ONLINE_SECONDS = 90
MODES = {"implementar": "Hace el cambio en una rama nueva y corre las validaciones",
         "revisar": "Solo lee y analiza el codigo, sin modificar nada",
         "consultar": "Responde una pregunta sobre el codigo (solo lectura)"}


def _ago(seconds: float) -> str:
    if seconds < 90:
        return "hace un momento"
    if seconds < 3600:
        return f"hace {int(seconds // 60)} min"
    return f"hace {int(seconds // 3600)} h"


class CodingService:
    def __init__(self, store: CodingStore) -> None:
        self.store = store

    # ------------------------------------------------------------ catalogo de proyectos
    def projects(self, agent: Any) -> tuple[list[dict[str, Any]], bool]:
        """(proyectos que ofrecen los runners del agente, hay alguno en linea)."""
        runners = self.store.runners(agent)
        now = time.time()
        online = any(now - r["last_seen"] <= RUNNER_ONLINE_SECONDS for r in runners)
        seen: dict[str, dict[str, Any]] = {}
        for runner in runners:
            for project in runner["projects"]:
                key = str(project.get("key") or "").strip()
                if key and key not in seen:
                    seen[key] = {"key": key, "label": str(project.get("label") or key)}
        return list(seen.values()), online

    def tool_defs(self, agent: Any, channel: str | None) -> list[dict[str, Any]]:
        if channel not in ALLOWED_CHANNELS or not self.store.is_enabled(agent):
            return []
        projects, online = self.projects(agent)
        if not projects:
            return []
        catalog = "; ".join(f"{p['key']} = {p['label']}" for p in projects)
        status_note = "" if online else " Ahora el PC esta desconectado: la tarea quedara en cola hasta que Jarvis se abra."
        return [
            {
                "name": "tarea_de_codigo", "key": TOOL_KEY_TASK, "label": "Tarea de código", "side_effect": "write",
                "description": (
                    "Encarga una tarea de programacion a Claude Code en el PC del usuario (crear o modificar codigo, agregar tests, "
                    "corregir errores, refactorizar). Se ejecuta en una rama git aislada y luego corre las validaciones del "
                    "proyecto; el resultado se avisa por voz al terminar (puede tardar varios minutos). Usala solo cuando el usuario pida "
                    "explicitamente un CAMBIO de codigo en uno de sus proyectos; para preguntas usa consultar_codigo. En 'instruccion' "
                    "escribe la tarea completa "
                    f"y concreta, en espanol, con lo que el usuario pidio. Proyectos: {catalog}.{status_note}"
                ),
                "params": [
                    {"name": "proyecto", "type": "enum", "required": True, "description": "Proyecto donde trabajar",
                     "enum": [p["key"] for p in projects]},
                    {"name": "instruccion", "type": "string", "required": True, "multiline": True,
                     "description": "Que hacer, con el detalle que dio el usuario"},
                    {"name": "modo", "type": "enum", "required": False, "enum": ["implementar", "revisar"],
                     "description": "implementar (por defecto) o revisar (analisis profundo, sin cambios)"},
                ],
            },
            {
                "name": "consultar_codigo", "key": TOOL_KEY_QUERY, "label": "Consultar código", "side_effect": "read",
                "description": (
                    "Responde preguntas sobre el codigo de un proyecto del usuario revisandolo en su PC con Claude Code, SIN modificar "
                    "nada: cuantos tests hay, que hace un modulo, donde esta algo, que endpoints existen, que cambio hay sin commitear, "
                    "si algo esta implementado, etc. Usala siempre que el usuario pregunte algo de sus proyectos que no este en tu "
                    "conocimiento; nunca digas que no tienes acceso al codigo. La respuesta llega por voz en menos de un minuto: dile "
                    f"que lo estas revisando. Proyectos: {catalog}.{status_note}"
                ),
                "params": [
                    {"name": "proyecto", "type": "enum", "required": True, "description": "Proyecto a revisar",
                     "enum": [p["key"] for p in projects]},
                    {"name": "pregunta", "type": "string", "required": True, "description": "La pregunta del usuario, completa"},
                ],
            },
            {
                "name": "estado_tareas_de_codigo", "key": TOOL_KEY_STATUS, "label": "Estado de tareas de código", "side_effect": "read",
                "description": "Consulta las ultimas tareas de codigo encargadas (en cola, en curso o terminadas) con su resultado y validaciones.",
                "params": [],
            },
        ]

    # ------------------------------------------------------------ ejecucion (desde el ToolAgent)
    def execute_tool(self, agent: Any, key: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        if key == TOOL_KEY_STATUS:
            return {"ok": True, "output": {"tareas": [self.brief(job) for job in self.store.list_jobs(agent, 5)]}}
        if key not in {TOOL_KEY_TASK, TOOL_KEY_QUERY}:
            return {"ok": False, "error": f"Herramienta desconocida: {key}"}
        projects, online = self.projects(agent)
        project = str(args.get("proyecto") or "").strip()
        if key == TOOL_KEY_QUERY:
            instruction, mode = str(args.get("pregunta") or "").strip(), "consultar"
        else:
            instruction = str(args.get("instruccion") or "").strip()
            mode = str(args.get("modo") or "implementar").strip() or "implementar"
        if project not in {p["key"] for p in projects}:
            return {"ok": False, "error": f"Proyecto no disponible: {project}"}
        if len(instruction) < 8:
            return {"ok": False, "error": "La instruccion es demasiado corta"}
        if mode not in MODES:
            return {"ok": False, "error": f"Modo invalido: {mode}"}
        job = self.store.create_job(agent, session_id=session_id, requested_by=None, project=project, instruction=instruction[:4000],
                                    mode=mode)
        label = next(p["label"] for p in projects if p["key"] == project)
        if mode == "consultar":
            message = (f"Lo estoy revisando en el codigo de {label}; te respondo por voz en menos de un minuto." if online
                       else f"Tu PC esta desconectado: revisare {label} cuando abras Jarvis.")
        else:
            message = (f"Tarea encargada en {label}. Claude Code la empezara en tu PC en unos segundos y te avisare por voz cuando termine."
                       if online else f"Tarea encargada en {label}, pero tu PC esta desconectado: empezara cuando abras Jarvis.")
        return {"ok": True, "execution_id": job["job_id"],
                "output": {"ok": True, "action": "coding.query" if mode == "consultar" else "coding.task", "resumen": message, "tarea": job["job_id"][:8], "proyecto": label,
                           "modo": mode}}

    @staticmethod
    def brief(job: dict[str, Any]) -> dict[str, Any]:
        result = job.get("result") or {}
        validations = result.get("validations") or []
        return {
            "tarea": job["job_id"][:8], "proyecto": job["project"], "estado": job["status"], "instruccion": job["instruction"][:200],
            "resumen": job.get("summary"), "rama": result.get("branch"), "archivos": result.get("files_changed"),
            "validaciones": [f"{v.get('name')}: {'ok' if v.get('ok') else 'fallo'}" for v in validations],
            "cuando": _ago(time.time() - float(job["created_at"])),
        }

    # ------------------------------------------------------------ runner local
    def heartbeat(self, agent: Any, runner_id: str, label: str, projects: list[dict[str, Any]]) -> dict[str, Any]:
        clean = [{"key": str(p.get("key"))[:60], "label": str(p.get("label") or p.get("key"))[:120]} for p in projects if p.get("key")]
        self.store.heartbeat(agent, runner_id[:80], (label or "")[:120], clean[:30])
        return {"enabled": self.store.is_enabled(agent), "projects": clean}

    def claim(self, agent: Any, runner_id: str) -> dict[str, Any] | None:
        runner = next((r for r in self.store.runners(agent) if r["runner_id"] == runner_id), None)
        if runner is None:
            return None
        return self.store.claim_next(agent, runner_id, {p["key"] for p in runner["projects"]})
