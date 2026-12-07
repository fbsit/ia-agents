"""Validacion del grafo de un flujo y orden topologico."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .templating import referenced_node_keys

NODE_TYPES: dict[str, str] = {
    "trigger.webhook": "Webhook entrante",
    "trigger.chat": "Mensaje de chat",
    "agent.rag": "Agente RAG",
    "skill.http": "Skill HTTP",
    "skill.prompt": "Skill prompt",
    "logic.if": "Condicion",
    "logic.guardrail": "Guardrail",
    "logic.handoff": "Derivar a humano",
    "logic.end": "Respuesta final",
    # Conectores nativos (fase 16)
    "trigger.gmail": "Correo nuevo en Gmail",
    "trigger.slack": "Evento de Slack",
    "gmail.send": "Gmail: enviar correo",
    "gmail.reply": "Gmail: responder",
    "gmail.search": "Gmail: buscar correos",
    "gmail.get": "Gmail: leer correo",
    "gmail.label": "Gmail: etiquetas",
    "slack.post_message": "Slack: publicar mensaje",
    "slack.reply_thread": "Slack: responder en hilo",
    "slack.list_channels": "Slack: listar canales",
    "slack.get_user": "Slack: leer usuario",
    # Fase 18: flujo como herramienta del agente y Google Workspace
    "trigger.agent_tool": "Herramienta del agente",
    "trigger.memory_due": "Recordatorio de memoria",
    "commerce.stage": "Etapa de compra",
    "logic.policy": "Validar politica",
    "google.calendar.list_events": "Calendar: listar eventos",
    "google.calendar.create_event": "Calendar: crear evento",
    "google.calendar.update_event": "Calendar: actualizar evento",
    "google.calendar.cancel_event": "Calendar: cancelar evento",
    "google.calendar.find_free_slots": "Calendar: horarios libres",
    "google.drive.search_files": "Drive: buscar archivos",
    "google.drive.get_file_text": "Drive: leer texto",
    "google.drive.create_text_file": "Drive: crear archivo",
    "google.sheets.read_range": "Sheets: leer rango",
    "google.sheets.append_rows": "Sheets: agregar filas",
    "google.sheets.update_range": "Sheets: actualizar rango",
    "google.sheets.find_rows": "Sheets: buscar filas",
}

TRIGGER_TYPES = {"trigger.webhook", "trigger.chat", "trigger.gmail", "trigger.slack", "trigger.agent_tool", "trigger.memory_due"}
# Disparadores por evento: el flujo publicado se registra y se ejecuta solo.
EVENT_TRIGGER_TYPES = {"trigger.gmail": "gmail", "trigger.slack": "slack"}
IF_HANDLES = {"true", "false"}


class FlowValidationError(ValueError):
    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or [message]


@dataclass
class FlowNode:
    id: str
    type: str
    name: str
    config: dict[str, Any]
    position: dict[str, Any] = field(default_factory=dict)


@dataclass
class FlowEdge:
    id: str
    source: str
    target: str
    source_handle: str | None = None


@dataclass
class FlowGraph:
    nodes: list[FlowNode]
    edges: list[FlowEdge]
    order: list[str]

    def node(self, node_id: str) -> FlowNode:
        for item in self.nodes:
            if item.id == node_id:
                return item
        raise KeyError(node_id)

    def incoming(self, node_id: str) -> list[FlowEdge]:
        return [edge for edge in self.edges if edge.target == node_id]


def _as_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_graph(raw: Any) -> FlowGraph:
    """Valida el grafo y devuelve nodos, aristas y orden topologico (rechaza ciclos)."""
    if not isinstance(raw, dict):
        raise FlowValidationError("El grafo debe ser un objeto con 'nodes' y 'edges'")
    raw_nodes = raw.get("nodes") or []
    raw_edges = raw.get("edges") or []
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        raise FlowValidationError("'nodes' y 'edges' deben ser listas")

    errors: list[str] = []
    nodes: list[FlowNode] = []
    seen_ids: set[str] = set()
    seen_names: dict[str, str] = {}
    for index, item in enumerate(raw_nodes):
        if not isinstance(item, dict):
            errors.append(f"Nodo #{index + 1}: debe ser un objeto")
            continue
        node_id = _as_str(item.get("id"))
        node_type = _as_str(item.get("type"))
        if not node_id:
            errors.append(f"Nodo #{index + 1}: falta 'id'")
            continue
        if node_id in seen_ids:
            errors.append(f"Nodo '{node_id}': id duplicado")
            continue
        if node_type not in NODE_TYPES:
            errors.append(f"Nodo '{node_id}': tipo no soportado '{node_type or '-'}'")
            continue
        name = _as_str(item.get("name")) or node_id
        if name in seen_names:
            errors.append(f"Nombre de nodo duplicado: '{name}' (los nombres se usan en las variables)")
            continue
        config = item.get("config") if isinstance(item.get("config"), dict) else {}
        position = item.get("position") if isinstance(item.get("position"), dict) else {}
        seen_ids.add(node_id)
        seen_names[name] = node_id
        nodes.append(FlowNode(id=node_id, type=node_type, name=name, config=dict(config), position=dict(position)))

    by_id = {node.id: node for node in nodes}
    edges: list[FlowEdge] = []
    seen_edges: set[tuple[str, str, str | None]] = set()
    for index, item in enumerate(raw_edges):
        if not isinstance(item, dict):
            errors.append(f"Conexion #{index + 1}: debe ser un objeto")
            continue
        source = _as_str(item.get("source"))
        target = _as_str(item.get("target"))
        handle = _as_str(item.get("sourceHandle") or item.get("source_handle")) or None
        edge_id = _as_str(item.get("id")) or f"e{index + 1}"
        if source not in by_id or target not in by_id:
            errors.append(f"Conexion '{edge_id}': origen o destino inexistente")
            continue
        if source == target:
            errors.append(f"Conexion '{edge_id}': un nodo no puede conectarse consigo mismo")
            continue
        if by_id[target].type in TRIGGER_TYPES:
            errors.append(f"Conexion '{edge_id}': un disparador no puede tener entradas")
            continue
        source_type = by_id[source].type
        if source_type == "logic.if":
            if handle not in IF_HANDLES:
                errors.append(f"Conexion '{edge_id}': la salida de una condicion debe ser 'true' o 'false'")
                continue
        elif source_type in {"logic.handoff", "logic.end"}:
            errors.append(f"Conexion '{edge_id}': '{by_id[source].name}' es un nodo final y no tiene salidas")
            continue
        else:
            handle = None
        key = (source, target, handle)
        if key in seen_edges:
            continue
        seen_edges.add(key)
        edges.append(FlowEdge(id=edge_id, source=source, target=target, source_handle=handle))

    if errors:
        raise FlowValidationError("El grafo no es valido: " + "; ".join(errors), errors)
    if not nodes:
        raise FlowValidationError("El flujo no tiene nodos")

    order = _topological_order(nodes, edges)

    # Las variables $node['X'] deben apuntar a nodos existentes.
    keys = set(by_id) | set(seen_names)
    for node in nodes:
        for ref in referenced_node_keys(node.config):
            if ref not in keys:
                errors.append(f"Nodo '{node.name}': la variable referencia al nodo inexistente '{ref}'")
    if errors:
        raise FlowValidationError("El grafo no es valido: " + "; ".join(errors), errors)

    return FlowGraph(nodes=nodes, edges=edges, order=order)


def _topological_order(nodes: list[FlowNode], edges: list[FlowEdge]) -> list[str]:
    index_of = {node.id: idx for idx, node in enumerate(nodes)}
    indegree = {node.id: 0 for node in nodes}
    outgoing: dict[str, list[str]] = {node.id: [] for node in nodes}
    for edge in edges:
        indegree[edge.target] += 1
        outgoing[edge.source].append(edge.target)

    def sort_key(node_id: str) -> tuple[int, float, float, int]:
        node = nodes[index_of[node_id]]
        is_trigger = 0 if node.type in TRIGGER_TYPES else 1
        x = float(node.position.get("x") or 0) if isinstance(node.position.get("x"), (int, float)) else 0.0
        y = float(node.position.get("y") or 0) if isinstance(node.position.get("y"), (int, float)) else 0.0
        # Flujo vertical en el editor: a igual nivel se ejecuta de arriba hacia abajo y de izquierda a derecha.
        return (is_trigger, y, x, index_of[node_id])

    ready = sorted([node_id for node_id, deg in indegree.items() if deg == 0], key=sort_key)
    order: list[str] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for target in outgoing[current]:
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)
        ready.sort(key=sort_key)

    if len(order) != len(nodes):
        in_cycle = [nodes[index_of[node_id]].name for node_id, deg in indegree.items() if deg > 0]
        raise FlowValidationError(
            "El flujo contiene un ciclo entre: " + ", ".join(sorted(in_cycle)),
            [f"Ciclo detectado: {', '.join(sorted(in_cycle))}"],
        )
    return order
