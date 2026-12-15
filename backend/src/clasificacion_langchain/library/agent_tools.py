"""
Herramientas de la biblioteca para el propio agente (Jarvis): consultar la biblioteca y proponer guardar algo en ella.

- ``buscar_en_biblioteca`` y ``leer_entrada_biblioteca`` son de lectura y estan en todos los canales.
- ``guardar_en_biblioteca`` es de escritura (pasa por la confirmacion del ToolAgent) y solo en canales del dueno
  (voice/internal): un cliente final por WhatsApp o widget nunca escribe en la biblioteca.

Lo que se guarda pasa por el mismo camino que un aporte por MCP: clasificacion, fusion con lo que ya existe o revision.
"""

from __future__ import annotations

import logging
from typing import Any

from .service import KINDS, LibraryError, LibraryNotFound, LibraryService

logger = logging.getLogger(__name__)

TOOL_KEY_SEARCH = "library.search"
TOOL_KEY_READ = "library.read"
TOOL_KEY_SAVE = "library.save"
WRITE_CHANNELS = {"voice", "internal", "mobile"}
READ_PAGE_CHARS = 3200


class LibraryAgentTools:
    def __init__(self, service: LibraryService) -> None:
        self.service = service

    def tool_defs(self, agent: Any, channel: str | None) -> list[dict[str, Any]]:
        settings = self.service.store.settings(agent.company_id, agent.agent_id)
        if not settings["enabled"] or not settings["agent_tools"]:
            return []
        clients = self.service.clients(agent)
        hint = f" Clientes y proyectos que aparecen en la biblioteca: {', '.join(clients)}." if clients else ""
        tools: list[dict[str, Any]] = [
            {
                "name": "buscar_en_biblioteca", "key": TOOL_KEY_SEARCH, "label": "Buscar en la biblioteca", "side_effect": "read",
                "description": (
                    "Busca en la biblioteca de conocimiento del equipo (procesos, limites, decisiones, incidentes, documentacion "
                    "tecnica de clientes y proyectos). Usala antes de responder dudas de trabajo sobre un cliente o sistema. Si el "
                    "usuario habla de un cliente o proyecto, pasalo en 'cliente' para no mezclar informacion de otros clientes. "
                    "Devuelve titulo, tipo, sistema y resumen; para el detalle usa leer_entrada_biblioteca." + hint
                ),
                "params": [
                    {"name": "consulta", "type": "string", "required": True, "description": "Que buscar, en palabras normales"},
                    {"name": "cliente", "type": "string", "required": False, "description": "Cliente o proyecto (por ejemplo Cuprum)"},
                    {"name": "tipo", "type": "enum", "required": False, "enum": list(KINDS), "description": "Tipo de entrada"},
                ],
            },
            {
                "name": "leer_entrada_biblioteca", "key": TOOL_KEY_READ, "label": "Leer entrada de la biblioteca", "side_effect": "read",
                "description": (
                    "Lee el detalle completo de una entrada de la biblioteca por su entry_id (sale de buscar_en_biblioteca). "
                    "Los textos largos vienen por partes: pide 'parte' 2, 3... si hace falta."
                ),
                "params": [
                    {"name": "entry_id", "type": "string", "required": True, "description": "Id de la entrada"},
                    {"name": "parte", "type": "number", "required": False, "description": "Parte del detalle (1 por defecto)"},
                ],
            },
        ]
        if channel is None or channel in WRITE_CHANNELS:
            tools.append({
                "name": "guardar_en_biblioteca", "key": TOOL_KEY_SAVE, "label": "Guardar en la biblioteca", "side_effect": "write",
                "description": (
                    "Propone guardar en la biblioteca algo nuevo que salio trabajando con el usuario: un proceso, un limite de un "
                    "sistema, una decision, un incidente y su solucion, un dato tecnico. Usala cuando el usuario lo pida o cuando "
                    "aparezca conocimiento util y estable que no estaba en la biblioteca (ofrecelo, no lo guardes sin que lo pida). "
                    "No guardes datos personales, claves ni conversacion casual. Escribe el texto completo y autosuficiente en "
                    "espanol (sistema, fechas, cifras, por que). Si ya existe una entrada del tema, la bibliotecaria la actualiza "
                    "con una version nueva; los documentos originales no se pisan." + hint
                ),
                "params": [
                    {"name": "texto", "type": "string", "required": True, "multiline": True, "description": "Conocimiento a guardar"},
                    {"name": "cliente", "type": "string", "required": False, "description": "Cliente o proyecto al que pertenece"},
                ],
            })
        return tools

    def execute_tool(self, agent: Any, key: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        try:
            if key == TOOL_KEY_SEARCH:
                results = self.service.search(agent, str(args.get("consulta") or ""), kind=args.get("tipo") or None,
                                              client=args.get("cliente") or None, limit=6)
                if not results and args.get("cliente"):
                    return {"ok": True, "output": {"resultados": [], "nota": f"No hay entradas de {args['cliente']} que coincidan. "
                                                   "Dilo asi; no respondas con informacion de otro cliente."}}
                if not results:
                    return {"ok": True, "output": {"resultados": [], "nota": "No hay entradas que coincidan en la biblioteca."}}
                compact = [self._compact(item) for item in results]
                # El mejor resultado trae su detalle: el resumen del clasificador suele ser generico y un modelo
                # chico respondia "no hay informacion" sin pedir leer_entrada_biblioteca.
                compact[0].update(self._first_page(agent, results[0]["entry_id"]))
                return {"ok": True, "output": {"resultados": compact, "nota": (
                    "El primer resultado incluye su detalle; los demas solo el resumen. Responde solo con las entradas cuyo "
                    "titulo corresponda a lo que se pregunta y no mezcles entradas de temas distintos.")}}
            if key == TOOL_KEY_READ:
                entry = self.service.read(agent, str(args.get("entry_id") or "").strip())
                body = entry["body"]
                pages = max(1, -(-len(body) // READ_PAGE_CHARS))
                page = min(max(1, int(args.get("parte") or 1)), pages)
                chunk = body[(page - 1) * READ_PAGE_CHARS: page * READ_PAGE_CHARS]
                return {"ok": True, "output": {"titulo": entry["title"], "tipo": entry["kind_label"], "sistema": entry["system"],
                                               "etiquetas": entry["tags"], "version": entry["version"], "parte": page,
                                               "partes": pages, "detalle": chunk}}
            if key == TOOL_KEY_SAVE:
                result = self.service.submit(agent, text=str(args.get("texto") or ""), author=f"{agent.name} (conversación)",
                                             source="agente", client=args.get("cliente") or None,
                                             rate_key=f"agent:{agent.agent_id}")
                logger.info("library_agent_contribution agent_id=%s action=%s", agent.agent_id, result["action"])
                return {"ok": True, "execution_id": result["entry"]["entry_id"],
                        "output": {"ok": True, "action": "library.save", "resumen": result["message"],
                                   "entrada": result["entry"]["title"], "estado": result["status"]}}
        except (LibraryError, LibraryNotFound) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": f"Herramienta desconocida: {key}"}

    def _first_page(self, agent: Any, entry_id: str) -> dict[str, Any]:
        try:
            body = self.service.read(agent, entry_id)["body"]
        except (LibraryError, LibraryNotFound):
            return {}
        return {"detalle": body[:READ_PAGE_CHARS], "partes": max(1, -(-len(body) // READ_PAGE_CHARS))}

    @staticmethod
    def _compact(item: dict[str, Any]) -> dict[str, Any]:
        return {"entry_id": item["entry_id"], "titulo": item["title"], "tipo": item["kind_label"], "sistema": item["system"],
                "etiquetas": item["tags"], "resumen": item["summary"]}
