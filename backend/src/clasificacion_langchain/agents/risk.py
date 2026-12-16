"""
Niveles de riesgo de las herramientas del agente (etapa 2 de autonomia). Decididos en codigo, nunca en el prompt:

- ``proceder``: lecturas; se ejecutan sin preguntar.
- ``confirmar``: escrituras; piden confirmacion (boton o un "si" en el chat).
- ``boton``: acciones dificiles de deshacer; solo se confirman con el boton (consola o bandeja), nunca con un "si" por
  voz o mensaje.
- ``nunca``: lista dura. No se ofrecen al modelo y, si una accion pendiente llegara a existir, no se ejecuta aunque se
  apruebe. Se amplia por entorno con ``AGENT_TOOLS_DENY`` (tipos de accion separados por coma).

Las propuestas de rutinas programadas ademas tienen su propia lista: una rutina nunca propone borrar, sobrescribir ni
tocar codigo o memoria, y todo lo que proponga se confirma con boton ("el disparo no es consentimiento").
"""

from __future__ import annotations

import os
from typing import Any

PROCEDER = "proceder"
CONFIRMAR = "confirmar"
BOTON = "boton"
NUNCA = "nunca"

# Dificiles de deshacer o con efecto sobre terceros que no se recupera.
BUTTON_ONLY = {
    "google.calendar.cancel_event",
    "google.calendar.update_event",
    "google.sheets.update_range",
}
# Lista dura para todos los canales. Vacia por defecto: hoy no hay herramientas catastroficas; el mecanismo queda listo.
NEVER: set[str] = set()
# Lo que una rutina programada jamas puede proponer.
# (vale tambien para las tareas largas: una tarea no encarga otras ni programa rutinas)
NEVER_FROM_ROUTINES = BUTTON_ONLY | {"memory.forget", "coding.task", "coding.query", "routines.create", "tasks.create"}

BUTTON_REASON = "Acción sensible (difícil de deshacer): confírmala con el botón, no por voz ni por mensaje."
PROPOSAL_REASON = "Propuesta de una rutina programada: se aprueba solo con el botón de la bandeja."
TASK_PROPOSAL_REASON = "Propuesta de una tarea en segundo plano: se aprueba solo con el botón de la bandeja."


def action_type(tool: Any) -> str:
    """Tipo de accion real de una herramienta: la accion enlazada de un flujo, o su clave."""
    return str(getattr(tool, "action", None) or getattr(tool, "key", None) or getattr(tool, "node_type", None) or getattr(tool, "name", ""))


def never_list() -> set[str]:
    extra = {item.strip() for item in (os.getenv("AGENT_TOOLS_DENY") or "").split(",") if item.strip()}
    return NEVER | extra


def tier(tool: Any) -> str:
    kind = action_type(tool)
    if kind in never_list():
        return NUNCA
    if getattr(tool, "side_effect", "read") != "write":
        return PROCEDER
    if kind in BUTTON_ONLY:
        return BOTON
    return CONFIRMAR


def allowed_in_routine(tool: Any) -> bool:
    return tier(tool) != NUNCA and action_type(tool) not in NEVER_FROM_ROUTINES
