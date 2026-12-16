"""
Mapa de capacidades: que puede hacer el agente y por que via, armado en cada turno con las herramientas reales.

Un modelo chico mira las herramientas una por una y, si ninguna se llama como lo pedido ("agenda"), responde "no tengo
acceso" aunque otra via sirva (el calendario de Outlook en el Chrome del PC). El mapa agrupa las herramientas por
capacidad y nombra la via de cada una, asi el modelo ve los caminos alternativos sin reglas por caso. Conectar algo
nuevo (un conector de Google Calendar, otro sitio en el navegador) lo suma solo, sin tocar codigo.

Ademas, cuando el modelo igual se rinde ("no puedo", "no tengo acceso") y hay herramientas, el ToolAgent hace una
segunda pasada con REROUTE_NOTE: si hay otra via, la propone y pregunta antes de usarla (nunca la ejecuta sin su si).
"""

from __future__ import annotations

import re
from typing import Any, Callable

# Solo se arma el mapa cuando el agente tiene herramientas del dueno (PC, rutinas, tareas, codigo): un bot de ventas no
# necesita saber que "no tiene agenda".
OWNER_KINDS = {"local", "routines", "tasks", "coding"}


def _key(tool: Any) -> str:
    return str(getattr(tool, "key", "") or getattr(tool, "node_type", "") or "")


def _name(tool: Any) -> str:
    return str(getattr(tool, "name", "") or "")


def _browser_sites(tool: Any) -> list[str]:
    for param in getattr(tool, "params", None) or []:
        if param.get("name") == "sitio" and param.get("enum"):
            return [str(item) for item in param["enum"]]
    return []


def _via(tool: Any) -> str:
    key, name = _key(tool), _name(tool)
    kind = str(getattr(tool, "kind", "") or "")
    if key.startswith("local.mail_read") or key.startswith("local.calendar_read"):
        return "Chrome del PC, solo lectura"
    if key == "local.browser_task":
        return "Claude Code con el Chrome del PC: " + ", ".join(_browser_sites(tool))
    if kind == "local":
        return "PC del dueno"
    if key.startswith(("gmail.", "google.")):
        return "conector de Google (API)"
    if key.startswith(("outlook.", "microsoft.", "slack.")):
        return "conector (API)"
    if kind == "coding":
        return "Claude Code en el PC, solo cambios o consultas de codigo en un repositorio"
    if name == "encargar_tarea":
        return "tarea larga en segundo plano (con plan y aprobacion)"
    return "herramienta"


# (clave, como se dice, si una herramienta la cubre, pista cuando no hay ninguna via)
Capability = tuple[str, str, Callable[[Any], bool], str]
CAPABILITIES: list[Capability] = [
    ("correo", "Leer correo", lambda t: _key(t).startswith(("gmail.", "local.mail_read", "outlook.mail")),
     "conectar Gmail en Consola -> Conectores, o dejar el correo como sitio de lectura del navegador del PC"),
    ("agenda", "Ver agenda / calendario", lambda t: _key(t).startswith(("google.calendar.list", "google.calendar.find", "local.calendar_read")),
     "conectar Google Calendar en Consola -> Conectores, o dejar el calendario como sitio de lectura del navegador del PC"),
    ("agenda_escribir", "Crear o mover un evento puntual en el calendario (algo que se repite o un aviso es una rutina, no un evento)", lambda t: _key(t).startswith(("google.calendar.create", "google.calendar.update")),
     "conectar Google Calendar en Consola -> Conectores (el navegador del PC no escribe)"),
    ("web", "Buscar o leer en internet", lambda t: _key(t) in {"local.web_search", "local.web_page"}, ""),
    ("navegador", "Hacer algo en un sitio con la sesion del dueno", lambda t: _key(t) == "local.browser_task", ""),
    ("pantalla", "Captura de la pantalla del PC (llega como imagen al WhatsApp del dueno)", lambda t: _key(t) == "local.screenshot",
     "pedirla por WhatsApp desde el numero del dueno, con la captura activada en el PC (captura_pantalla en ~/.jarvis/local-tools.json)"),
    ("archivos", "Archivos del PC", lambda t: _key(t) in {"local.list_files", "local.read_file"}, ""),
    ("drive", "Archivos de Google Drive", lambda t: _key(t).startswith("google.drive."), ""),
    ("planillas", "Planillas", lambda t: _key(t).startswith("google.sheets."), ""),
    ("musica", "Poner musica o videos", lambda t: _key(t) == "local.youtube_play", ""),
    ("rutinas", "Programar avisos, recordatorios y rutinas que se repiten (ej. todos los dias a las 9 revisar la agenda o el correo y avisar)", lambda t: str(getattr(t, "kind", "")) == "routines", ""),
    ("tareas", "Encargos largos de varios pasos (investigar, comparar)", lambda t: str(getattr(t, "kind", "")) == "tasks", ""),
    ("codigo", "Cambios de codigo en el PC", lambda t: str(getattr(t, "kind", "")) == "coding", ""),
    ("memoria", "Recordar datos del dueno", lambda t: str(getattr(t, "kind", "")) == "memory", ""),
    ("biblioteca", "Biblioteca de conocimiento", lambda t: str(getattr(t, "kind", "")) == "library", ""),
]


def capability_map(tools: list[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, label, covers, hint in CAPABILITIES:
        routes = [{"tool": _name(tool), "via": _via(tool)} for tool in tools if covers(tool)]
        if routes or hint:
            rows.append({"capability": key, "label": label, "routes": routes, "missing": hint if not routes else ""})
    return rows


def capability_prompt(tools: list[Any]) -> str:
    if not any(str(getattr(tool, "kind", "")) in OWNER_KINDS for tool in tools):
        return ""
    lines = []
    for row in capability_map(tools):
        if row["routes"]:
            vias = "; ".join(f"{route['tool']} ({route['via']})" for route in row["routes"])
            lines.append(f"- {row['label']}: {vias}")
        else:
            lines.append(f"- {row['label']}: sin via directa (para tenerla: {row['missing']})")
    if not lines:
        return ""
    return (
        "Mapa de capacidades (lo que puedes hacer y por que via):\n" + "\n".join(lines) + "\n"
        "Antes de decir que no puedes o que no tienes acceso a algo, revisa este mapa: si una herramienta lo cubre, usala. "
        "Si no hay via directa pero otra sirve (por ejemplo leer el calendario de Outlook en el Chrome del PC, o encargar "
        "una tarea para investigar), NO la ejecutes todavia: proponla en una frase y pregunta si la usas. Si no hay ninguna "
        "via, di que falta y como conectarlo, y ofrece lo mas cercano que si puedes hacer del mapa (no ofrezcas "
        "instrucciones genericas para que lo haga el dueno). Nunca uses una via alternativa para escribir, enviar o borrar. "
        "Si el dueno pregunta que puedes hacer, responde con este mapa en concreto (lo que hay y por que via, y lo que "
        "falta conectar), no con una lista generica.\n"
    )


REROUTE_NOTE = (
    "\nRevision antes de responder: tu borrador dice que no puedes o que no tienes acceso. Revisa el mapa de capacidades y "
    "tus herramientas. Si una herramienta cubre directo lo pedido, usala ahora. Si solo hay un camino alternativo, no lo "
    "ejecutes: responde en una o dos frases cual es y termina preguntando si lo usas (por ejemplo: 'Tu agenda no esta "
    "conectada directo, pero puedo leer tu calendario de Outlook en tu Chrome. ¿Lo hago?'). Lo que se repite o es para "
    "despues (todos los dias, recuerdame) no es un evento: usa programar_rutina. Ofrecer instrucciones para que el dueno "
    "lo haga solo no es otra via. Si de verdad no hay ninguna via, responde lo mismo que ibas a responder y di que falta "
    "conectar.\n"
)

_GAVE_UP = re.compile(
    r"\b(no (tengo|cuento con) (acceso|permiso|la capacidad|la posibilidad|forma|una herramienta|herramientas?)|"
    r"no (puedo|podr[eé]|es posible|me es posible) (acceder|ver|revisar|leer|consultar|abrir|hacer eso|hacerlo|ayudarte con eso)|"
    r"no tengo (tu|su) (agenda|calendario|correo)|fuera de mi alcance|no est[aá] (conectad[oa]|disponible))",
    re.IGNORECASE,
)


def gave_up(text: str) -> bool:
    return bool(_GAVE_UP.search(text or ""))


# Marca en tool_calls de un turno que termino proponiendo otra via: los canales con botones ofrecen Si / No.
PROPOSED_ROUTE = "otra_via"


def proposes_route(text: str) -> bool:
    """La segunda pasada termino ofreciendo otra via ("... puedo leerlo en tu Chrome. ¿Lo hago?")."""
    text = (text or "").strip()
    if not text.endswith("?") or not re.search(r"\b(puedo|podr[ií]a|te sirve|quieres que)\b", text, re.IGNORECASE):
        return False
    # Solo es otra via si nombra una (Chrome, una rutina, una tarea...); "puedo guiarte para que lo hagas tu" no lleva botones.
    if _GUIDE_ONLY.search(text):
        return False
    return bool(_NAMED_ROUTE.search(text))


_NAMED_ROUTE = re.compile(r"\b(chrome|navegador|pc|computador|rutinas?|tareas?|encargo|outlook|gmail|google calendar|youtube|"
                          r"internet|web|biblioteca|archivos?|carpeta)\b", re.IGNORECASE)
_GUIDE_ONLY = re.compile(r"\b(guiarte|explicarte c[oó]mo|darte (las )?instrucciones|instrucciones para que|hacerlo t[uú] mism[oa])\b",
                         re.IGNORECASE)
