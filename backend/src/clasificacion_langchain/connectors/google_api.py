"""
Google Workspace (fase 18): Calendar, Drive y Sheets via REST con httpx.

Usa la misma conexion OAuth de Google del tenant (proveedor "gmail" por
compatibilidad) con permisos incrementales. Cada llamada verifica antes que
la conexion tenga el scope; si falta, el error pide "Ampliar permisos".
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .errors import ConnectorError, google_http_error, network_error
from .gmail_api import CALENDAR_SCOPES, DRIVE_SCOPES, SCOPES as GMAIL_SCOPES, SHEETS_SCOPES

CALENDAR = "https://www.googleapis.com/calendar/v3"
DRIVE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
SHEETS = "https://sheets.googleapis.com/v4"

DEFAULT_TIMEZONE = "America/Santiago"
MAX_DRIVE_RESULTS = 25
MAX_DOWNLOAD_BYTES = 2_000_000
MAX_TEXT_CHARS = 20_000

FAMILY_SCOPES = {
    "gmail": [item for item in GMAIL_SCOPES if "gmail" in item],
    "calendar": CALENDAR_SCOPES,
    "drive": DRIVE_SCOPES,
    "sheets": SHEETS_SCOPES,
}
FAMILY_LABEL = {"gmail": "Gmail", "calendar": "Calendar", "drive": "Drive", "sheets": "Sheets"}


def require_scope(row: dict[str, Any], family: str, needed: str | None = None) -> None:
    """Rechaza antes de llamar a Google si la conexion no otorgo el permiso (scopes incrementales)."""
    granted = set(str(row.get("scopes") or "").split())
    wanted = [needed] if needed else FAMILY_SCOPES[family]
    if not any(scope in granted for scope in wanted):
        raise ConnectorError(
            f"Reconecta la cuenta de Google para otorgar permiso de {FAMILY_LABEL[family]} "
            "(boton 'Ampliar permisos' en Tenant > Conexiones).",
            status_code=403,
            code="missing_scope",
        )


def _request(client: httpx.Client, method: str, url: str, action: str, label: str, **kwargs: Any) -> httpx.Response:
    try:
        response = client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise network_error("google", action, exc) from exc
    if response.status_code >= 400:
        raise google_http_error(response, action, label)
    return response


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo((name or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConnectorError(f"Zona horaria no valida: {name}", status_code=400) from exc


def parse_datetime(value: str, zone: ZoneInfo, field: str) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ConnectorError(f"Falta la fecha '{field}'", status_code=400)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConnectorError(f"Fecha no valida en '{field}': usa ISO 8601 (2026-11-25T10:00)", status_code=400) from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)


# ------------------------------------------------------------------ Calendar


def _event_view(item: dict[str, Any]) -> dict[str, Any]:
    start = item.get("start") or {}
    end = item.get("end") or {}
    return {
        "event_id": item.get("id"),
        "title": item.get("summary") or "",
        "start": start.get("dateTime") or start.get("date"),
        "end": end.get("dateTime") or end.get("date"),
        "status": item.get("status"),
        "attendees": [person.get("email") for person in item.get("attendees") or [] if isinstance(person, dict)],
        "location": item.get("location") or "",
        "description": (item.get("description") or "")[:2000],
        "html_link": item.get("htmlLink"),
        "meet_link": item.get("hangoutLink"),
    }


def list_events(client: httpx.Client, token: str, *, calendar_id: str, time_min: str, time_max: str, query: str,
                timezone_name: str | None, max_results: int, page_token: str | None = None) -> dict[str, Any]:
    zone = tz(timezone_name)
    params: dict[str, Any] = {"singleEvents": "true", "orderBy": "startTime", "maxResults": str(max(1, min(50, max_results)))}
    start = parse_datetime(time_min, zone, "time_min") if time_min else datetime.now(zone)
    params["timeMin"] = start.isoformat()
    if time_max:
        params["timeMax"] = parse_datetime(time_max, zone, "time_max").isoformat()
    if query:
        params["q"] = query
    if page_token:
        params["pageToken"] = page_token
    payload = _request(client, "GET", f"{CALENDAR}/calendars/{calendar_id or 'primary'}/events", "listar eventos", "Google Calendar",
                       headers=_auth(token), params=params).json()
    events = [_event_view(item) for item in payload.get("items") or [] if isinstance(item, dict)]
    next_token = payload.get("nextPageToken") or None
    # Calendar no informa un total: solo si hay mas paginas.
    return {"count": len(events), "events": events, "calendar_id": calendar_id or "primary", "has_more": bool(next_token),
            "next_page_token": next_token, "total": None if next_token else (len(events) if not page_token else None),
            "total_exact": not next_token and not page_token}


def create_event(client: httpx.Client, token: str, *, calendar_id: str, title: str, start: str, end: str, timezone_name: str | None,
                 attendees: list[str], description: str, conferencing: bool, location: str) -> dict[str, Any]:
    zone = tz(timezone_name)
    start_dt = parse_datetime(start, zone, "start")
    end_dt = parse_datetime(end, zone, "end")
    if end_dt <= start_dt:
        raise ConnectorError("La hora de termino debe ser posterior al inicio", status_code=400)
    body: dict[str, Any] = {
        "summary": title,
        "description": description,
        "location": location,
        "start": {"dateTime": start_dt.isoformat(), "timeZone": zone.key},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": zone.key},
        "attendees": [{"email": email} for email in attendees],
    }
    params: dict[str, str] = {"sendUpdates": "all" if attendees else "none"}
    if conferencing:
        body["conferenceData"] = {"createRequest": {"requestId": uuid.uuid4().hex, "conferenceSolutionKey": {"type": "hangoutsMeet"}}}
        params["conferenceDataVersion"] = "1"
    item = _request(client, "POST", f"{CALENDAR}/calendars/{calendar_id or 'primary'}/events", "crear el evento", "Google Calendar",
                    headers=_auth(token), params=params, json=body).json()
    return _event_view(item)


def update_event(client: httpx.Client, token: str, *, calendar_id: str, event_id: str, changes: dict[str, Any],
                 timezone_name: str | None) -> dict[str, Any]:
    zone = tz(timezone_name)
    body: dict[str, Any] = {}
    if changes.get("title"):
        body["summary"] = changes["title"]
    if changes.get("description"):
        body["description"] = changes["description"]
    if changes.get("location"):
        body["location"] = changes["location"]
    if changes.get("start"):
        body["start"] = {"dateTime": parse_datetime(changes["start"], zone, "start").isoformat(), "timeZone": zone.key}
    if changes.get("end"):
        body["end"] = {"dateTime": parse_datetime(changes["end"], zone, "end").isoformat(), "timeZone": zone.key}
    if changes.get("attendees"):
        body["attendees"] = [{"email": email} for email in changes["attendees"]]
    if not body:
        raise ConnectorError("No hay cambios para el evento", status_code=400)
    item = _request(client, "PATCH", f"{CALENDAR}/calendars/{calendar_id or 'primary'}/events/{event_id}", "actualizar el evento",
                    "Google Calendar", headers=_auth(token), params={"sendUpdates": "all"}, json=body).json()
    return _event_view(item)


def cancel_event(client: httpx.Client, token: str, *, calendar_id: str, event_id: str) -> dict[str, Any]:
    _request(client, "DELETE", f"{CALENDAR}/calendars/{calendar_id or 'primary'}/events/{event_id}", "cancelar el evento",
             "Google Calendar", headers=_auth(token), params={"sendUpdates": "all"})
    return {"event_id": event_id, "cancelled": True}


def find_free_slots(client: httpx.Client, token: str, *, calendar_ids: list[str], time_min: str, time_max: str, duration_minutes: int,
                    timezone_name: str | None, work_start: str, work_end: str, max_slots: int) -> dict[str, Any]:
    zone = tz(timezone_name)
    start = parse_datetime(time_min, zone, "time_min")
    end = parse_datetime(time_max, zone, "time_max")
    if end <= start:
        raise ConnectorError("El rango de busqueda es invalido", status_code=400)
    if end - start > timedelta(days=31):
        raise ConnectorError("El rango maximo para buscar horarios es de 31 dias", status_code=400)
    ids = calendar_ids or ["primary"]
    payload = _request(
        client, "POST", f"{CALENDAR}/freeBusy", "consultar disponibilidad", "Google Calendar", headers=_auth(token),
        json={"timeMin": start.isoformat(), "timeMax": end.isoformat(), "timeZone": zone.key, "items": [{"id": item} for item in ids]},
    ).json()
    busy: list[tuple[datetime, datetime]] = []
    for calendar in (payload.get("calendars") or {}).values():
        for item in calendar.get("busy") or []:
            busy.append((parse_datetime(item["start"], zone, "busy"), parse_datetime(item["end"], zone, "busy")))
    busy.sort()
    duration = timedelta(minutes=max(5, min(480, duration_minutes)))
    ws_h, ws_m = (int(part) for part in (work_start or "09:00").split(":"))
    we_h, we_m = (int(part) for part in (work_end or "18:00").split(":"))
    slots: list[dict[str, str]] = []
    cursor = start.astimezone(zone)
    while cursor + duration <= end and len(slots) < max(1, min(20, max_slots)):
        day_start = cursor.replace(hour=ws_h, minute=ws_m, second=0, microsecond=0)
        day_end = cursor.replace(hour=we_h, minute=we_m, second=0, microsecond=0)
        if cursor < day_start:
            cursor = day_start
        if cursor + duration > day_end or cursor.weekday() >= 5:
            cursor = (cursor + timedelta(days=1)).replace(hour=ws_h, minute=ws_m, second=0, microsecond=0)
            continue
        candidate_end = cursor + duration
        overlap = next((b for b in busy if b[0] < candidate_end and b[1] > cursor), None)
        if overlap is not None:
            cursor = overlap[1].astimezone(zone)
            continue
        slots.append({"start": cursor.isoformat(), "end": candidate_end.isoformat()})
        cursor = candidate_end
    return {"count": len(slots), "slots": slots, "busy_count": len(busy), "timezone": zone.key}


# --------------------------------------------------------------------- Drive

_GOOGLE_EXPORT = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}


def _drive_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("'", "\\'")


def search_files(client: httpx.Client, token: str, *, query: str, mime_type: str, max_results: int, page_token: str | None = None) -> dict[str, Any]:
    clauses = ["trashed = false"]
    if query:
        safe = _drive_escape(query)
        clauses.append(f"(name contains '{safe}' or fullText contains '{safe}')")
    if mime_type:
        clauses.append(f"mimeType = '{_drive_escape(mime_type)}'")
    params = {
        "q": " and ".join(clauses),
        "pageSize": str(max(1, min(MAX_DRIVE_RESULTS, max_results))),
        "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,size,webViewLink,owners(emailAddress))",
        "orderBy": "modifiedTime desc",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    if page_token:
        params["pageToken"] = page_token
    payload = _request(client, "GET", f"{DRIVE}/files", "buscar archivos", "Google Drive", headers=_auth(token), params=params).json()
    files = [
        {
            "file_id": item.get("id"),
            "name": item.get("name"),
            "mime_type": item.get("mimeType"),
            "modified_time": item.get("modifiedTime"),
            "size": int(item["size"]) if str(item.get("size") or "").isdigit() else None,
            "web_link": item.get("webViewLink"),
            "owner": ((item.get("owners") or [{}])[0] or {}).get("emailAddress"),
        }
        for item in payload.get("files") or []
        if isinstance(item, dict)
    ]
    next_token = payload.get("nextPageToken") or None
    # Drive no informa un total: solo si hay mas paginas.
    return {"count": len(files), "files": files, "has_more": bool(next_token), "next_page_token": next_token,
            "total": None if next_token or page_token else len(files), "total_exact": not next_token and not page_token}


def get_file_text(client: httpx.Client, token: str, *, file_id: str, max_chars: int) -> dict[str, Any]:
    meta = _request(client, "GET", f"{DRIVE}/files/{file_id}", "leer el archivo", "Google Drive", headers=_auth(token),
                    params={"fields": "id,name,mimeType,size,webViewLink", "supportsAllDrives": "true"}).json()
    mime = str(meta.get("mimeType") or "")
    limit = max(200, min(MAX_TEXT_CHARS, max_chars))
    if mime in _GOOGLE_EXPORT:
        response = _request(client, "GET", f"{DRIVE}/files/{file_id}/export", "exportar el archivo", "Google Drive",
                            headers=_auth(token), params={"mimeType": _GOOGLE_EXPORT[mime]})
        text = response.content[:MAX_DOWNLOAD_BYTES].decode("utf-8", errors="replace")
    else:
        size = int(meta["size"]) if str(meta.get("size") or "").isdigit() else 0
        if size > MAX_DOWNLOAD_BYTES:
            raise ConnectorError(f"El archivo pesa {size // 1024} KB; el maximo para leer texto es {MAX_DOWNLOAD_BYTES // 1024} KB", status_code=400)
        if not (mime.startswith("text/") or mime in {"application/json", "application/pdf", "text/csv"}):
            raise ConnectorError(f"Tipo de archivo no soportado para extraer texto: {mime} (sin OCR)", status_code=400)
        response = _request(client, "GET", f"{DRIVE}/files/{file_id}", "descargar el archivo", "Google Drive",
                            headers=_auth(token), params={"alt": "media", "supportsAllDrives": "true"})
        data = response.content[:MAX_DOWNLOAD_BYTES]
        if mime == "application/pdf":
            try:
                from pypdf import PdfReader

                reader = PdfReader(io.BytesIO(data))
                text = "\n".join((page.extract_text() or "") for page in reader.pages[:50])
            except Exception as exc:  # noqa: BLE001
                raise ConnectorError(f"No se pudo extraer texto del PDF (sin OCR): {exc}", status_code=400) from exc
        else:
            text = data.decode("utf-8", errors="replace")
    text = text.strip()
    return {
        "file_id": file_id,
        "name": meta.get("name"),
        "mime_type": mime,
        "web_link": meta.get("webViewLink"),
        "text": text[:limit],
        "truncated": len(text) > limit,
        "chars": len(text),
    }


def create_text_file(client: httpx.Client, token: str, *, name: str, content: str, folder_id: str, as_google_doc: bool) -> dict[str, Any]:
    if not name.strip():
        raise ConnectorError("Falta el nombre del archivo", status_code=400)
    metadata: dict[str, Any] = {"name": name.strip(), "mimeType": "application/vnd.google-apps.document" if as_google_doc else "text/plain"}
    if folder_id:
        metadata["parents"] = [folder_id]
    boundary = f"agentes{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(metadata)}\r\n"
        f"--{boundary}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n{content}\r\n--{boundary}--"
    ).encode("utf-8")
    item = _request(
        client, "POST", f"{DRIVE_UPLOAD}/files", "crear el archivo", "Google Drive", headers={**_auth(token), "Content-Type": f"multipart/related; boundary={boundary}"},
        params={"uploadType": "multipart", "fields": "id,name,mimeType,webViewLink", "supportsAllDrives": "true"}, content=body,
    ).json()
    return {"file_id": item.get("id"), "name": item.get("name"), "mime_type": item.get("mimeType"), "web_link": item.get("webViewLink")}


# -------------------------------------------------------------------- Sheets

_A1 = re.compile(r"^[^!]{0,100}!?[A-Za-z]{0,3}\d{0,7}(:[A-Za-z]{0,3}\d{0,7})?$")


def _range(value: str) -> str:
    text = (value or "").strip()
    if not text or not _A1.match(text):
        raise ConnectorError("Rango A1 no valido (ej.: Hoja1!A1:D20)", status_code=400)
    return text


def read_range(client: httpx.Client, token: str, *, spreadsheet_id: str, a1: str) -> dict[str, Any]:
    payload = _request(client, "GET", f"{SHEETS}/spreadsheets/{spreadsheet_id}/values/{_range(a1)}", "leer el rango", "Google Sheets",
                       headers=_auth(token)).json()
    values = payload.get("values") or []
    return {"range": payload.get("range"), "rows": values[:500], "row_count": len(values), "truncated": len(values) > 500}


def parse_rows(value: Any) -> list[list[Any]]:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            value = json.loads(text)
        except ValueError:
            value = [row for row in csv.reader(io.StringIO(text))]
    if isinstance(value, list) and value and not isinstance(value[0], list):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(row, list) for row in value):
        raise ConnectorError("rows debe ser una lista de filas (JSON [[...]] o CSV)", status_code=400)
    if len(value) > 500:
        raise ConnectorError("Maximo 500 filas por llamada", status_code=400)
    return value


def append_rows(client: httpx.Client, token: str, *, spreadsheet_id: str, a1: str, rows: list[list[Any]]) -> dict[str, Any]:
    if not rows:
        raise ConnectorError("No hay filas para agregar", status_code=400)
    payload = _request(
        client, "POST", f"{SHEETS}/spreadsheets/{spreadsheet_id}/values/{_range(a1)}:append", "agregar filas", "Google Sheets",
        headers=_auth(token), params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"}, json={"values": rows},
    ).json()
    updates = payload.get("updates") or {}
    return {"updated_range": updates.get("updatedRange"), "updated_rows": updates.get("updatedRows"), "updated_cells": updates.get("updatedCells")}


def update_range(client: httpx.Client, token: str, *, spreadsheet_id: str, a1: str, rows: list[list[Any]]) -> dict[str, Any]:
    if not rows:
        raise ConnectorError("No hay valores para escribir", status_code=400)
    payload = _request(
        client, "PUT", f"{SHEETS}/spreadsheets/{spreadsheet_id}/values/{_range(a1)}", "actualizar el rango", "Google Sheets",
        headers=_auth(token), params={"valueInputOption": "USER_ENTERED"}, json={"values": rows},
    ).json()
    return {"updated_range": payload.get("updatedRange"), "updated_rows": payload.get("updatedRows"), "updated_cells": payload.get("updatedCells")}


def find_rows(client: httpx.Client, token: str, *, spreadsheet_id: str, a1: str, column: str, value: str, max_results: int,
              page_token: str | None = None) -> dict[str, Any]:
    data = read_range(client, token, spreadsheet_id=spreadsheet_id, a1=a1)
    rows = data["rows"]
    if not rows:
        return {"count": 0, "rows": [], "header": []}
    header = [str(item) for item in rows[0]]
    try:
        index = next(i for i, name in enumerate(header) if name.strip().lower() == column.strip().lower())
    except StopIteration as exc:
        raise ConnectorError(f"La columna '{column}' no existe en el encabezado ({', '.join(header)})", status_code=400) from exc
    needle = str(value).strip().lower()
    matches = []
    for number, row in enumerate(rows[1:], start=2):
        cell = str(row[index]).strip().lower() if index < len(row) else ""
        if cell == needle:
            matches.append({"row_number": number, **{header[i]: (row[i] if i < len(row) else "") for i in range(len(header))}})
    # El rango ya se leyo completo: el total es exacto y la "pagina" es un desplazamiento.
    offset = int(page_token) if str(page_token or "").isdigit() else 0
    limit = max(1, min(100, max_results))
    page = matches[offset:offset + limit]
    more = offset + limit < len(matches)
    return {"count": len(page), "rows": page, "header": header, "total": len(matches), "total_exact": True,
            "has_more": more, "next_page_token": str(offset + limit) if more else None}


def now_iso(zone_name: str | None = None) -> str:
    return datetime.now(timezone.utc).astimezone(tz(zone_name)).isoformat()
