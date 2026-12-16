"""
Acciones estandar (fase 19): "herramientas sueltas para CONSULTAR, flujos para ACTUAR".

Cada accion de escritura (Gmail, Slack, Calendar, Drive, Sheets) se ejecuta via un
flujo publicado con la misma forma visible:

  [Herramienta del agente (entradas)] -> [Validar politica] -> [Accion del conector] -> [Respuesta estandar]

El agente nunca invoca la accion cruda: se le ofrece el flujo (nombre, descripcion y
esquema del disparador). Los grafos se generan aqui (fuente unica) y el gateway los
crea/actualiza y publica por tenant de forma idempotente (marcador en la descripcion).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .tool_registry import TOOL_SPECS, WRITE_TYPES


@dataclass(frozen=True)
class StandardAction:
    action: str  # tipo de nodo del conector (etiqueta de accion)
    tool_name: str
    label: str
    resumen: str  # plantilla de resumen (variables del nodo de accion / herramienta)
    ids: dict[str, str]
    policy: dict[str, Any]


def _out(field: str) -> str:
    return "{{ $node['Accion'].output." + field + " }}"


def _in(field: str) -> str:
    return "{{ $node['Herramienta'].output." + field + " }}"


STANDARD_ACTIONS: dict[str, StandardAction] = {
    item.action: item
    for item in (
        StandardAction("gmail.send", "enviar_correo", "Gmail · Enviar correo", f"Correo enviado a {_in('to')}: {_in('subject')}",
                       {"message_id": _out("message_id"), "thread_id": _out("thread_id")},
                       {"recipient_fields": ["to", "cc"], "max_recipients": 10, "max_length": 20000}),
        StandardAction("gmail.reply", "responder_correo", "Gmail · Responder correo", f"Respuesta enviada a {_out('to')} ({_out('subject')})",
                       {"message_id": _out("message_id"), "thread_id": _out("thread_id")}, {"max_length": 20000}),
        StandardAction("gmail.label", "etiquetar_correo", "Gmail · Etiquetar correo", f"Etiquetas actualizadas en {_in('message_id')}",
                       {"message_id": _out("message_id")}, {}),
        StandardAction("slack.post_message", "publicar_en_slack", "Slack · Publicar mensaje", f"Mensaje publicado en {_out('channel')}",
                       {"channel": _out("channel"), "ts": _out("ts")}, {"max_length": 4000}),
        StandardAction("slack.reply_thread", "responder_hilo_slack", "Slack · Responder en hilo", f"Respuesta publicada en el hilo {_in('thread_ts')}",
                       {"channel": _out("channel"), "ts": _out("ts")}, {"max_length": 4000}),
        StandardAction("google.calendar.create_event", "crear_evento", "Calendar · Crear evento", f"Evento creado: {_out('title')} ({_out('start')})",
                       {"event_id": _out("event_id"), "link": _out("html_link"), "meet": _out("meet_link")}, {"recipient_fields": ["attendees"], "max_recipients": 50}),
        StandardAction("google.calendar.update_event", "actualizar_evento", "Calendar · Actualizar evento", f"Evento actualizado: {_out('title')} ({_out('start')})",
                       {"event_id": _out("event_id")}, {"recipient_fields": ["attendees"], "max_recipients": 50}),
        StandardAction("google.calendar.cancel_event", "cancelar_evento", "Calendar · Cancelar evento", f"Evento cancelado ({_in('event_id')})",
                       {"event_id": _out("event_id")}, {}),
        StandardAction("google.drive.create_text_file", "crear_archivo_drive", "Drive · Crear archivo", f"Archivo creado: {_out('name')}",
                       {"file_id": _out("file_id"), "link": _out("web_link")}, {"max_length": 200000}),
        StandardAction("google.sheets.append_rows", "agregar_filas_planilla", "Sheets · Agregar filas", f"Filas agregadas en {_out('updated_range')}",
                       {"range": _out("updated_range")}, {}),
        StandardAction("google.sheets.update_range", "actualizar_rango_planilla", "Sheets · Actualizar rango", f"Rango actualizado: {_out('updated_range')}",
                       {"range": _out("updated_range")}, {}),
    )
}

MARKER = "[accion-estandar:{action}]"


def standard_flow(action: str, connection_id: str = "") -> dict[str, Any]:
    """Grafo + metadatos del flujo estandar de una accion de escritura."""
    if action not in STANDARD_ACTIONS or action not in WRITE_TYPES:
        raise ValueError(f"Accion sin flujo estandar: {action}")
    item = STANDARD_ACTIONS[action]
    spec = TOOL_SPECS[action]
    fields = [
        {"name": param.name, "type": param.type if param.type != "list" else "string", "required": param.required,
         "description": param.description + (" (separados por coma)" if param.type == "list" else ""), "enum": list(param.enum)}
        for param in spec.params
    ]
    action_config: dict[str, Any] = {param.name: _in(param.name) for param in spec.params}
    action_config.update(connection_id=connection_id, timeout_ms=30000, retries=0)
    required = [param.name for param in spec.params if param.required]
    policy = {"required": required, **item.policy}
    graph = {
        "nodes": [
            {"id": "n_tool", "type": "trigger.agent_tool", "name": "Herramienta", "position": {"x": 280, "y": 40},
             "config": {"tool_name": item.tool_name, "description": f"{spec.description} Accion estandar de escritura: se confirma con el usuario antes de ejecutarse.",
                        "side_effect": "write", "action": action, "fields": fields}},
            {"id": "n_policy", "type": "logic.policy", "name": "Validar politica", "position": {"x": 280, "y": 180},
             "config": {"allowed_recipients": [], **policy}},
            {"id": "n_action", "type": action, "name": "Accion", "position": {"x": 280, "y": 320}, "config": action_config},
            {"id": "n_end", "type": "logic.end", "name": "Respuesta estandar", "position": {"x": 280, "y": 460},
             "config": {"response": {"ok": True, "action": action, "resumen": item.resumen, **item.ids}}},
        ],
        "edges": [
            {"id": "e1", "source": "n_tool", "target": "n_policy"},
            {"id": "e2", "source": "n_policy", "target": "n_action"},
            {"id": "e3", "source": "n_action", "target": "n_end"},
        ],
    }
    return {
        "action": action,
        "provider": spec.provider,
        "tool_name": item.tool_name,
        "name": f"Accion · {item.label}",
        "description": f"{spec.description} {MARKER.format(action=action)}",
        "marker": MARKER.format(action=action),
        "graph": graph,
    }


def standard_catalog() -> list[dict[str, Any]]:
    return [standard_flow(action) for action in STANDARD_ACTIONS]
