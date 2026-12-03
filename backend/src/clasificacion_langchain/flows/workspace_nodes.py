"""
Nodos de Google Workspace (Calendar, Drive, Sheets) y disparador
trigger.agent_tool (fase 18). Usan la conexion OAuth de Google del tenant
(proveedor "gmail") con verificacion previa del scope.
"""

from __future__ import annotations

from typing import Any, Callable

from clasificacion_langchain.connectors import google_api
from clasificacion_langchain.connectors.errors import ConnectorError

from .connector_nodes import _with_connection
from .nodes import NodeBlocked, NodeContext, NodeError, NodeResult
from .tool_registry import TOOL_SPECS, ToolArgsError, validate_args


def _args(ctx: NodeContext, node_type: str) -> dict[str, Any]:
    """Config renderizada del nodo validada con el mismo esquema que usa la herramienta del agente."""
    spec = TOOL_SPECS[node_type]
    try:
        return validate_args(spec.params, {key: value for key, value in ctx.config.items() if key not in {"connection_id"}})
    except ToolArgsError as exc:
        raise NodeError(str(exc), retryable=False) from exc


def _google(ctx: NodeContext, node_type: str, call: Callable[[Any, str, dict[str, Any]], Any]) -> NodeResult:
    family = TOOL_SPECS[node_type].family
    args = _args(ctx, node_type)

    def action(client: Any, token: str, row: dict[str, Any]) -> Any:
        google_api.require_scope(row, family)
        return call(client, token, args)

    return NodeResult(output=_with_connection(ctx, "gmail", action))


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def run_calendar_list(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.calendar.list_events", lambda c, t, a: google_api.list_events(
        c, t, calendar_id=a.get("calendar_id", ""), time_min=a.get("time_min", ""), time_max=a.get("time_max", ""),
        query=a.get("query", ""), timezone_name=a.get("timezone"), max_results=_int(a.get("max_results"), 20),
        page_token=a.get("page_token") or None))


def run_calendar_create(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.calendar.create_event", lambda c, t, a: google_api.create_event(
        c, t, calendar_id=a.get("calendar_id", ""), title=a["title"], start=a["start"], end=a["end"], timezone_name=a.get("timezone"),
        attendees=a.get("attendees", []), description=a.get("description", ""), conferencing=bool(a.get("conferencing")),
        location=a.get("location", "")))


def run_calendar_update(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.calendar.update_event", lambda c, t, a: google_api.update_event(
        c, t, calendar_id=a.get("calendar_id", ""), event_id=a["event_id"], changes=a, timezone_name=a.get("timezone")))


def run_calendar_cancel(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.calendar.cancel_event", lambda c, t, a: google_api.cancel_event(
        c, t, calendar_id=a.get("calendar_id", ""), event_id=a["event_id"]))


def run_calendar_free(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.calendar.find_free_slots", lambda c, t, a: google_api.find_free_slots(
        c, t, calendar_ids=a.get("calendar_ids", []), time_min=a["time_min"], time_max=a["time_max"],
        duration_minutes=_int(a.get("duration_minutes"), 30), timezone_name=a.get("timezone"), work_start=a.get("work_start", "09:00"),
        work_end=a.get("work_end", "18:00"), max_slots=_int(a.get("max_slots"), 5)))


def run_drive_search(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.drive.search_files", lambda c, t, a: google_api.search_files(
        c, t, query=a.get("query", ""), mime_type=a.get("mime_type", ""), max_results=_int(a.get("max_results"), 10),
        page_token=a.get("page_token") or None))


def run_drive_text(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.drive.get_file_text", lambda c, t, a: google_api.get_file_text(
        c, t, file_id=a["file_id"], max_chars=_int(a.get("max_chars"), 8000)))


def run_drive_create(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.drive.create_text_file", lambda c, t, a: google_api.create_text_file(
        c, t, name=a["name"], content=a["content"], folder_id=a.get("folder_id", ""), as_google_doc=bool(a.get("as_google_doc"))))


def _rows(value: Any) -> list[list[Any]]:
    try:
        return google_api.parse_rows(value)
    except ConnectorError as exc:
        raise NodeError(str(exc), retryable=False) from exc


def run_sheets_read(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.sheets.read_range", lambda c, t, a: google_api.read_range(c, t, spreadsheet_id=a["spreadsheet_id"], a1=a["range"]))


def run_sheets_append(ctx: NodeContext) -> NodeResult:
    rows = _rows(ctx.config.get("rows"))
    return _google(ctx, "google.sheets.append_rows", lambda c, t, a: google_api.append_rows(c, t, spreadsheet_id=a["spreadsheet_id"], a1=a["range"], rows=rows))


def run_sheets_update(ctx: NodeContext) -> NodeResult:
    rows = _rows(ctx.config.get("rows"))
    return _google(ctx, "google.sheets.update_range", lambda c, t, a: google_api.update_range(c, t, spreadsheet_id=a["spreadsheet_id"], a1=a["range"], rows=rows))


def run_sheets_find(ctx: NodeContext) -> NodeResult:
    return _google(ctx, "google.sheets.find_rows", lambda c, t, a: google_api.find_rows(
        c, t, spreadsheet_id=a["spreadsheet_id"], a1=a["range"], column=a["column"], value=str(a["value"]), max_results=_int(a.get("max_results"), 20),
        page_token=a.get("page_token") or None))


# ------------------------------------------------------- trigger.agent_tool


def run_trigger_agent_tool(ctx: NodeContext) -> NodeResult:
    """La entrada son los argumentos que el agente (o la depuracion) envia; se validan con el esquema del nodo."""
    payload = ctx.execution.get("input") if isinstance(ctx.execution.get("input"), dict) else {}
    fields = ctx.config.get("fields") if isinstance(ctx.config.get("fields"), list) else []
    try:
        args = validate_args([item for item in fields if isinstance(item, dict) and item.get("name")], payload)
    except ToolArgsError as exc:
        raise NodeError(str(exc), retryable=False) from exc
    return NodeResult(output=args)


# ------------------------------------------------------------ logic.policy


def recipients_of(values: Any) -> list[str]:
    import re

    items: list[str] = []
    for value in values if isinstance(values, list) else [values]:
        for part in re.split(r"[,;\s]+", str(value or "")):
            part = part.strip().strip("<>").lower()
            if "@" in part:
                items.append(part)
    return items


def recipient_allowed(address: str, allowlist: list[str]) -> bool:
    address = address.lower()
    for entry in allowlist:
        entry = entry.strip().lower()
        if not entry:
            continue
        if "@" in entry and not entry.startswith("@"):
            if address == entry:
                return True
        elif address.endswith("@" + entry.lstrip("@")):
            return True
    return False


def run_logic_policy(ctx: NodeContext) -> NodeResult:
    """Valida la entrada de una accion de escritura: requeridos, largo, destinatarios permitidos y maximos."""
    data = ctx.input if isinstance(ctx.input, dict) else {}
    config = ctx.config
    violations: list[dict[str, str]] = []
    for name in config.get("required") or []:
        if data.get(name) in (None, "", []):
            violations.append({"rule": "required", "detail": f"Falta '{name}'"})
    max_length = config.get("max_length")
    if isinstance(max_length, (int, float)) and max_length > 0:
        for key, value in data.items():
            if isinstance(value, str) and len(value) > max_length:
                violations.append({"rule": "max_length", "detail": f"'{key}' supera {int(max_length)} caracteres"})
    fields = [str(item) for item in config.get("recipient_fields") or []]
    if fields:
        addresses = recipients_of([data.get(name) for name in fields if data.get(name)])
        limit = config.get("max_recipients")
        if isinstance(limit, (int, float)) and limit > 0 and len(addresses) > limit:
            violations.append({"rule": "max_recipients", "detail": f"{len(addresses)} destinatarios (maximo {int(limit)})"})
        allowlist = [str(item) for item in config.get("allowed_recipients") or [] if str(item).strip()]
        if allowlist:
            blocked = [address for address in addresses if not recipient_allowed(address, allowlist)]
            if blocked:
                violations.append({"rule": "allowed_recipients", "detail": "Destinatarios no permitidos: " + ", ".join(blocked)})
    output = {"passed": not violations, "violations": violations, **{k: v for k, v in data.items() if k not in {"passed", "violations"}}}
    if violations:
        raise NodeBlocked("Bloqueado por politica: " + "; ".join(item["detail"] for item in violations), output)
    return NodeResult(output=output)


WORKSPACE_EXECUTORS: dict[str, Callable[[NodeContext], NodeResult]] = {
    "trigger.agent_tool": run_trigger_agent_tool,
    "logic.policy": run_logic_policy,
    "google.calendar.list_events": run_calendar_list,
    "google.calendar.create_event": run_calendar_create,
    "google.calendar.update_event": run_calendar_update,
    "google.calendar.cancel_event": run_calendar_cancel,
    "google.calendar.find_free_slots": run_calendar_free,
    "google.drive.search_files": run_drive_search,
    "google.drive.get_file_text": run_drive_text,
    "google.drive.create_text_file": run_drive_create,
    "google.sheets.read_range": run_sheets_read,
    "google.sheets.append_rows": run_sheets_append,
    "google.sheets.update_range": run_sheets_update,
    "google.sheets.find_rows": run_sheets_find,
}
