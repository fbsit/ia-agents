"""
Registro unico de acciones de conectores (fase 18).

Cada accion (Gmail, Slack, Google Calendar/Drive/Sheets) se define UNA vez:
esquema de parametros + efecto (read/write) + proveedor de conexion. El mismo
tipo se usa como nodo de flujo (ejecutor en NODE_EXECUTORS) y como
herramienta de agente (function calling); las de escritura exigen
confirmacion del usuario cuando las invoca un agente.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

PARAM_TYPES = {"string", "number", "boolean", "enum", "list"}


@dataclass(frozen=True)
class ToolParam:
    name: str
    type: str = "string"
    required: bool = False
    description: str = ""
    enum: tuple[str, ...] = ()
    multiline: bool = False
    internal: bool = False  # lo completa el sistema (p. ej. page_token); no se ofrece al LLM


@dataclass(frozen=True)
class ToolSpec:
    type: str
    provider: str  # proveedor de la conexion: gmail (Google) | slack
    family: str  # gmail | calendar | drive | sheets | slack
    label: str
    description: str
    side_effect: str  # read | write
    params: tuple[ToolParam, ...] = field(default_factory=tuple)

    @property
    def tool_name(self) -> str:
        return self.type.replace(".", "_")

    def public(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "tool_name": self.tool_name,
            "provider": self.provider,
            "family": self.family,
            "label": self.label,
            "description": self.description,
            "side_effect": self.side_effect,
            "params": [param.__dict__ | {"enum": list(param.enum)} for param in self.params],
        }


def P(name: str, type_: str = "string", required: bool = False, description: str = "", enum: tuple[str, ...] = (), multiline: bool = False,
      internal: bool = False) -> ToolParam:
    return ToolParam(name=name, type=type_, required=required, description=description, enum=enum, multiline=multiline, internal=internal)


TZ = P("timezone", description="Zona horaria IANA (por defecto America/Santiago)")
CAL = P("calendar_id", description="Calendario (por defecto primary)")
PAGE = P("page_token", description="Token de la pagina siguiente (lo completa el sistema)", internal=True)

SPECS: tuple[ToolSpec, ...] = (
    # ---------------------------------------------------------------- Gmail
    ToolSpec("gmail.search", "gmail", "gmail", "Buscar correos", "Busca correos en Gmail con la sintaxis del buscador de Gmail. Devuelve el total (exacto o aproximado) y si hay mas resultados.", "read",
             (P("query", required=True, description="Consulta de Gmail, ej.: is:unread from:cliente@x.cl"),
              P("max_results", "number", description="Maximo de resultados (1-50)"),
              P("include_body", "boolean", description="Incluir cuerpo en texto recortado"), PAGE)),
    ToolSpec("gmail.get", "gmail", "gmail", "Leer correo", "Lee cabeceras y cuerpo en texto de un correo por su message_id.", "read",
             (P("message_id", required=True, description="Id del mensaje de Gmail"),)),
    ToolSpec("gmail.send", "gmail", "gmail", "Enviar correo", "Envia un correo (o crea un borrador) desde la cuenta conectada.", "write",
             (P("to", required=True, description="Destinatarios separados por coma"),
              P("subject", required=True, description="Asunto"),
              P("body", required=True, description="Cuerpo en texto plano", multiline=True),
              P("cc", description="CC opcional"),
              P("mode", "enum", description="send envia, draft crea borrador", enum=("send", "draft")))),
    ToolSpec("gmail.reply", "gmail", "gmail", "Responder correo", "Responde un correo en su mismo hilo.", "write",
             (P("message_id", required=True, description="Id del mensaje a responder"),
              P("body", required=True, description="Cuerpo de la respuesta", multiline=True),
              P("mode", "enum", description="send envia, draft crea borrador", enum=("send", "draft")))),
    ToolSpec("gmail.label", "gmail", "gmail", "Etiquetar correo", "Agrega o quita etiquetas de un correo y lo marca como leido o no leido.", "write",
             (P("message_id", required=True, description="Id del mensaje"),
              P("add_labels", "list", description="Etiquetas a agregar"),
              P("remove_labels", "list", description="Etiquetas a quitar"),
              P("mark_as", "enum", description="read o unread", enum=("read", "unread")))),
    # ---------------------------------------------------------------- Slack
    ToolSpec("slack.post_message", "slack", "slack", "Publicar en Slack", "Publica un mensaje en un canal de Slack (id o #nombre).", "write",
             (P("channel", required=True, description="Canal: id (C0123) o #nombre"),
              P("text", required=True, description="Texto del mensaje", multiline=True),
              P("thread_ts", description="Responder dentro de un hilo (opcional)"))),
    ToolSpec("slack.reply_thread", "slack", "slack", "Responder en hilo de Slack", "Responde dentro de un hilo de Slack.", "write",
             (P("channel", required=True, description="Canal: id o #nombre"),
              P("thread_ts", required=True, description="ts del mensaje raiz del hilo"),
              P("text", required=True, description="Texto de la respuesta", multiline=True))),
    ToolSpec("slack.list_channels", "slack", "slack", "Listar canales de Slack", "Lista los canales visibles para el bot.", "read",
             (P("query", description="Filtro por nombre"), P("max_results", "number", description="Maximo de canales"))),
    ToolSpec("slack.get_user", "slack", "slack", "Leer usuario de Slack", "Lee el perfil de un usuario de Slack por su id.", "read",
             (P("user_id", required=True, description="Id del usuario (U0123)"),)),
    # ------------------------------------------------------------- Calendar
    ToolSpec("google.calendar.list_events", "gmail", "calendar", "Listar eventos", "Lista eventos de Google Calendar en un rango.", "read",
             (CAL, P("time_min", description="Desde (ISO 8601); por defecto ahora"), P("time_max", description="Hasta (ISO 8601)"),
              P("query", description="Texto a buscar"), TZ, P("max_results", "number", description="Maximo (1-50)"), PAGE)),
    ToolSpec("google.calendar.create_event", "gmail", "calendar", "Crear evento", "Crea un evento en Google Calendar e invita a los asistentes.", "write",
             (P("title", required=True, description="Titulo"), P("start", required=True, description="Inicio ISO 8601, ej. 2026-11-25T10:00"),
              P("end", required=True, description="Termino ISO 8601"), TZ, P("attendees", "list", description="Correos de asistentes"),
              P("description", description="Descripcion", multiline=True), P("location", description="Lugar"),
              P("conferencing", "boolean", description="Agregar videollamada de Google Meet"), CAL)),
    ToolSpec("google.calendar.update_event", "gmail", "calendar", "Actualizar evento", "Cambia titulo, horario, asistentes o descripcion de un evento.", "write",
             (P("event_id", required=True, description="Id del evento"), P("title", description="Nuevo titulo"), P("start", description="Nuevo inicio ISO"),
              P("end", description="Nuevo termino ISO"), P("attendees", "list", description="Asistentes (reemplaza la lista)"),
              P("description", description="Descripcion", multiline=True), P("location", description="Lugar"), TZ, CAL)),
    ToolSpec("google.calendar.cancel_event", "gmail", "calendar", "Cancelar evento", "Cancela (elimina) un evento y avisa a los asistentes.", "write",
             (P("event_id", required=True, description="Id del evento"), CAL)),
    ToolSpec("google.calendar.find_free_slots", "gmail", "calendar", "Buscar horarios libres", "Busca horarios libres (freeBusy) en dias habiles.", "read",
             (P("time_min", required=True, description="Desde (ISO 8601)"), P("time_max", required=True, description="Hasta (ISO 8601)"),
              P("duration_minutes", "number", description="Duracion de la reunion en minutos (por defecto 30)"), TZ,
              P("work_start", description="Inicio de jornada HH:MM (09:00)"), P("work_end", description="Fin de jornada HH:MM (18:00)"),
              P("calendar_ids", "list", description="Calendarios a consultar (primary)"), P("max_slots", "number", description="Maximo de horarios (1-20)"))),
    # ---------------------------------------------------------------- Drive
    ToolSpec("google.drive.search_files", "gmail", "drive", "Buscar archivos", "Busca archivos en Google Drive por nombre o contenido.", "read",
             (P("query", description="Texto a buscar"), P("mime_type", description="Filtrar por tipo MIME"),
              P("max_results", "number", description="Maximo (1-25)"), PAGE)),
    ToolSpec("google.drive.get_file_text", "gmail", "drive", "Leer texto de archivo", "Extrae el texto de un Doc, Sheet (CSV), PDF o archivo de texto (sin OCR).", "read",
             (P("file_id", required=True, description="Id del archivo"), P("max_chars", "number", description="Maximo de caracteres (por defecto 8000)"))),
    ToolSpec("google.drive.create_text_file", "gmail", "drive", "Crear archivo de texto", "Crea un archivo de texto o Google Doc en Drive.", "write",
             (P("name", required=True, description="Nombre del archivo"), P("content", required=True, description="Contenido", multiline=True),
              P("folder_id", description="Carpeta destino (opcional)"), P("as_google_doc", "boolean", description="Crear como Google Doc"))),
    # --------------------------------------------------------------- Sheets
    ToolSpec("google.sheets.read_range", "gmail", "sheets", "Leer rango", "Lee un rango A1 de una planilla.", "read",
             (P("spreadsheet_id", required=True, description="Id de la planilla"), P("range", required=True, description="Rango A1, ej. Hoja1!A1:D50"))),
    ToolSpec("google.sheets.append_rows", "gmail", "sheets", "Agregar filas", "Agrega filas al final de un rango de la planilla.", "write",
             (P("spreadsheet_id", required=True, description="Id de la planilla"), P("range", required=True, description="Rango A1 de la tabla"),
              P("rows", required=True, description="Filas como JSON [[\"a\",\"b\"]] o CSV", multiline=True))),
    ToolSpec("google.sheets.update_range", "gmail", "sheets", "Actualizar rango", "Escribe valores en un rango A1 (reemplaza el contenido).", "write",
             (P("spreadsheet_id", required=True, description="Id de la planilla"), P("range", required=True, description="Rango A1"),
              P("rows", required=True, description="Valores como JSON [[...]] o CSV", multiline=True))),
    ToolSpec("google.sheets.find_rows", "gmail", "sheets", "Buscar filas", "Busca filas donde una columna (por encabezado) sea igual a un valor.", "read",
             (P("spreadsheet_id", required=True, description="Id de la planilla"), P("range", required=True, description="Rango A1 con encabezado en la primera fila"),
              P("column", required=True, description="Nombre de la columna"), P("value", required=True, description="Valor buscado"),
              P("max_results", "number", description="Maximo de filas (1-100)"), PAGE)),
)

TOOL_SPECS: dict[str, ToolSpec] = {spec.type: spec for spec in SPECS}
READ_TYPES = [spec.type for spec in SPECS if spec.side_effect == "read"]
WRITE_TYPES = [spec.type for spec in SPECS if spec.side_effect == "write"]
# Consultas paginadas (fase 20): devuelven has_more / next_page_token y aceptan page_token.
PAGED_TYPES = {"gmail.search", "google.calendar.list_events", "google.drive.search_files", "google.sheets.find_rows"}
BY_TOOL_NAME: dict[str, ToolSpec] = {spec.tool_name: spec for spec in SPECS}


class ToolArgsError(ValueError):
    pass


def json_schema(params: list[dict[str, Any]] | tuple[ToolParam, ...]) -> dict[str, Any]:
    """Esquema JSON (subset compatible OpenAI / Anthropic) a partir de los campos."""
    properties: dict[str, Any] = {}
    required: list[str] = []
    for raw in params:
        param = raw if isinstance(raw, dict) else raw.__dict__
        if param.get("internal"):
            continue
        kind = str(param.get("type") or "string")
        prop: dict[str, Any] = {"description": str(param.get("description") or "")}
        if kind == "number":
            prop["type"] = "number"
        elif kind == "boolean":
            prop["type"] = "boolean"
        elif kind == "enum":
            prop["type"] = "string"
            prop["enum"] = [str(item) for item in (param.get("enum") or [])]
        elif kind == "list":
            prop["type"] = "array"
            prop["items"] = {"type": "string"}
        else:
            prop["type"] = "string"
        properties[str(param["name"])] = prop
        if param.get("required"):
            required.append(str(param["name"]))
    return {"type": "object", "properties": properties, "required": required}


def validate_args(params: list[dict[str, Any]] | tuple[ToolParam, ...], args: Any) -> dict[str, Any]:
    """Valida y normaliza los argumentos de una llamada (tipos, requeridos, enums)."""
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError as exc:
            raise ToolArgsError("Los argumentos no son JSON valido") from exc
    if not isinstance(args, dict):
        raise ToolArgsError("Los argumentos deben ser un objeto")
    clean: dict[str, Any] = {}
    errors: list[str] = []
    for raw in params:
        param = raw if isinstance(raw, dict) else raw.__dict__
        name = str(param["name"])
        kind = str(param.get("type") or "string")
        value = args.get(name)
        if value in (None, "", []):
            if param.get("required"):
                errors.append(f"falta '{name}'")
            continue
        if kind == "number":
            try:
                value = float(value)
                value = int(value) if value.is_integer() else value
            except (TypeError, ValueError):
                errors.append(f"'{name}' debe ser numero")
                continue
        elif kind == "boolean":
            if isinstance(value, str):
                value = value.strip().lower() in {"true", "1", "si", "sí", "yes"}
            else:
                value = bool(value)
        elif kind == "enum":
            options = [str(item) for item in (param.get("enum") or [])]
            if str(value) not in options:
                errors.append(f"'{name}' debe ser uno de: {', '.join(options)}")
                continue
            value = str(value)
        elif kind == "list":
            if isinstance(value, str):
                value = [item.strip() for item in value.split(",") if item.strip()]
            elif isinstance(value, list):
                value = [str(item).strip() for item in value if str(item).strip()]
            else:
                errors.append(f"'{name}' debe ser una lista")
                continue
        else:
            value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            if len(value) > 20000:
                errors.append(f"'{name}' es demasiado largo")
                continue
        clean[name] = value
    if errors:
        raise ToolArgsError("Argumentos no validos: " + "; ".join(errors))
    return clean
