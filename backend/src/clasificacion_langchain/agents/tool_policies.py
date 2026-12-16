"""
Fase 19: limites por herramienta y formato de salida (tarjetas / plantilla / libre).

Limites (por agente y por herramienta, aplicados en el servidor):
- max por conversacion y max por dia. Contadores persistidos en SQLite
  (agent_tool_usage). El "dia" es la fecha en TOOL_LIMITS_TIMEZONE (por defecto
  America/Santiago).
- max_results: tope del argumento de resultados en herramientas de consulta.
- Gmail enviar/responder: lista de destinatarios permitidos (dominios o correos) y
  maximo de destinatarios. Slack: canales permitidos. Calendar crear: maximo de
  asistentes y solo horario laboral. Sheets: planillas permitidas.

Formato: cada resultado se normaliza a un bloque tipado (email_list, email,
event_list, slot_list, event, file_list, file_text, rows, channel_list, user,
action_result) que la UI muestra como tarjetas, independiente del texto del LLM.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from clasificacion_langchain.flows.workspace_nodes import recipient_allowed, recipients_of
from clasificacion_langchain.persistence import dbapi

LIMIT_KEYS = {
    "per_conversation", "per_day", "max_results", "allowed_recipients", "max_recipients",
    "allowed_channels", "max_attendees", "working_hours_only", "allowed_spreadsheets",
}
RESULT_ARGS = ("max_results", "max_slots")
OUTPUT_MODES = {"cards", "template", "free"}

DEFAULT_TEMPLATES = {
    "email_list": "- {from_name} - {subject} ({date_relative}): {snippet}",
    "event_list": "- {title}: {start_label}",
    "slot_list": "- {start_label} a {end_label}",
    "file_list": "- {name} ({modified_relative}) {link}",
    "channel_list": "- #{name}",
    "rows": "- {row}",
}


def limits_timezone() -> ZoneInfo:
    try:
        return ZoneInfo(os.getenv("TOOL_LIMITS_TIMEZONE", "America/Santiago"))
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def day_bucket(now: float | None = None) -> str:
    return datetime.fromtimestamp(now if now is not None else time.time(), tz=limits_timezone()).strftime("%Y-%m-%d")


def clean_limits(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in LIMIT_KEYS or value in (None, "", []):
            continue
        if key in {"per_conversation", "per_day", "max_results", "max_recipients", "max_attendees"}:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if number > 0:
                clean[key] = min(number, 10000)
        elif key == "working_hours_only":
            clean[key] = bool(value)
        else:
            items = value if isinstance(value, list) else re.split(r"[,\n]", str(value))
            items = [str(item).strip() for item in items if str(item).strip()]
            if items:
                clean[key] = items[:200]
    return clean


def clean_output(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    mode = str(raw.get("mode") or "").strip()
    if mode not in OUTPUT_MODES:
        return {}
    result: dict[str, Any] = {"mode": mode}
    if mode == "template":
        template = str(raw.get("template") or "").strip()[:500]
        if template:
            result["template"] = template
    try:
        result["max_items"] = max(1, min(50, int(raw.get("max_items") or 5)))
    except (TypeError, ValueError):
        result["max_items"] = 5
    return result


class ToolUsageStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_tool_usage (
                    agent_id TEXT NOT NULL,
                    tool_key TEXT NOT NULL,
                    scope_kind TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (agent_id, tool_key, scope_kind, scope_id)
                );
                CREATE TABLE IF NOT EXISTS agent_tool_cursors (
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    tool_key TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    next_token TEXT,
                    shown INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (agent_id, session_id, tool_key)
                );
                CREATE TABLE IF NOT EXISTS agent_tool_blocks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    tool_key TEXT NOT NULL,
                    session_id TEXT,
                    reason TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return dbapi.connect(self.db_path, timeout=30)

    def count(self, agent_id: str, tool_key: str, scope_kind: str, scope_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT count FROM agent_tool_usage WHERE agent_id = ? AND tool_key = ? AND scope_kind = ? AND scope_id = ?",
                (agent_id, tool_key, scope_kind, scope_id),
            ).fetchone()
        return int(row[0]) if row else 0

    def increment(self, agent_id: str, tool_key: str, session_id: str, now: float | None = None) -> None:
        stamp = int(now if now is not None else time.time())
        with self._lock, self._connect() as conn:
            for kind, scope in (("day", day_bucket(now)), ("conv", session_id or "-")):
                conn.execute(
                    """
                    INSERT INTO agent_tool_usage (agent_id, tool_key, scope_kind, scope_id, count, updated_at) VALUES (?, ?, ?, ?, 1, ?)
                    ON CONFLICT(agent_id, tool_key, scope_kind, scope_id) DO UPDATE SET count = agent_tool_usage.count + 1, updated_at = excluded.updated_at
                    """,
                    (agent_id, tool_key, kind, scope, stamp),
                )

    def record_block(self, *, agent_id: str, company_id: str, tool_key: str, session_id: str, reason: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_tool_blocks (agent_id, company_id, tool_key, session_id, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (agent_id, company_id, tool_key, session_id, reason[:500], int(time.time())),
            )

    # ----------------------------------------------------- paginacion (fase 20)
    def save_cursor(self, agent_id: str, session_id: str, tool_key: str, args: dict[str, Any], next_token: str | None, shown: int) -> None:
        """Contexto de la ultima busqueda paginada de la conversacion: el token nunca sale del servidor."""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_tool_cursors (agent_id, session_id, tool_key, args_json, next_token, shown, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id, session_id, tool_key) DO UPDATE SET args_json = excluded.args_json, next_token = excluded.next_token,
                    shown = excluded.shown, updated_at = excluded.updated_at
                """,
                (agent_id, session_id or "-", tool_key, json.dumps(args, ensure_ascii=False, default=str), next_token, int(shown), int(time.time())),
            )

    def get_cursor(self, agent_id: str, session_id: str, tool_key: str, max_age_s: int = 6 * 3600) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT args_json, next_token, shown, updated_at FROM agent_tool_cursors WHERE agent_id = ? AND session_id = ? AND tool_key = ?",
                (agent_id, session_id or "-", tool_key),
            ).fetchone()
        if row is None or int(row[3]) < time.time() - max_age_s:
            return None
        return {"args": json.loads(row[0]), "next_token": row[1], "shown": int(row[2])}

    def today(self, agent_id: str, now: float | None = None) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT tool_key, count FROM agent_tool_usage WHERE agent_id = ? AND scope_kind = 'day' AND scope_id = ?",
                (agent_id, day_bucket(now)),
            ).fetchall()
        return {key: int(count) for key, count in rows}


def check_limits(*, usage: ToolUsageStore, agent_id: str, key: str, name: str, args: dict[str, Any], limits: dict[str, Any],
                 session_id: str, now: float | None = None) -> str | None:
    """Devuelve el motivo del rechazo (texto para el LLM y la UI) o None si se permite."""
    per_day = limits.get("per_day")
    if per_day:
        used = usage.count(agent_id, key, "day", day_bucket(now))
        if used >= per_day:
            return f"Limite diario alcanzado para {name} ({used}/{per_day})"
    per_conv = limits.get("per_conversation")
    if per_conv:
        used = usage.count(agent_id, key, "conv", session_id or "-")
        if used >= per_conv:
            return f"Limite por conversacion alcanzado para {name} ({used}/{per_conv})"
    addresses = recipients_of([args.get(field) for field in ("to", "cc") if args.get(field)])
    if limits.get("max_recipients") and len(addresses) > limits["max_recipients"]:
        return f"{name}: {len(addresses)} destinatarios supera el maximo permitido ({limits['max_recipients']})"
    if limits.get("allowed_recipients") and addresses:
        blocked = [address for address in addresses if not recipient_allowed(address, limits["allowed_recipients"])]
        if blocked:
            return f"{name}: destinatarios no permitidos por la politica del agente: {', '.join(blocked)}"
    channel = str(args.get("channel") or "").strip()
    if limits.get("allowed_channels") and channel:
        allowed = {item.lstrip("#").lower() for item in limits["allowed_channels"]}
        if channel.lstrip("#").lower() not in allowed:
            return f"{name}: el canal {channel} no esta permitido para este agente"
    attendees = recipients_of(args.get("attendees")) if args.get("attendees") else []
    if limits.get("max_attendees") and len(attendees) > limits["max_attendees"]:
        return f"{name}: {len(attendees)} asistentes supera el maximo ({limits['max_attendees']})"
    if limits.get("working_hours_only") and args.get("start"):
        try:
            start = datetime.fromisoformat(str(args["start"]).replace("Z", "+00:00"))
            end = datetime.fromisoformat(str(args.get("end") or args["start"]).replace("Z", "+00:00"))
            local = [item if item.tzinfo else item.replace(tzinfo=limits_timezone()) for item in (start, end)]
            local = [item.astimezone(limits_timezone()) for item in local]
            if any(item.weekday() >= 5 for item in local) or local[0].hour < 9 or (local[1].hour, local[1].minute) > (18, 0):
                return f"{name}: solo se permite agendar en horario laboral (lunes a viernes, 09:00-18:00)"
        except ValueError:
            return f"{name}: fecha de inicio no valida"
    sheet = str(args.get("spreadsheet_id") or "").strip()
    if limits.get("allowed_spreadsheets") and sheet and sheet not in limits["allowed_spreadsheets"]:
        return f"{name}: la planilla {sheet} no esta permitida para este agente"
    return None


def cap_results(args: dict[str, Any], params: list[dict[str, Any]], limits: dict[str, Any]) -> dict[str, Any]:
    cap = limits.get("max_results")
    if not cap:
        return args
    names = {str(p["name"]) for p in params}
    capped = dict(args)
    for field in RESULT_ARGS:
        if field in names:
            try:
                current = int(capped.get(field) or cap)
            except (TypeError, ValueError):
                current = cap
            capped[field] = min(current, cap)
    return capped


# ================================================================== display


_DAYS = ["lun", "mar", "mie", "jue", "vie", "sab", "dom"]
_MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _moment(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or str(value).isdigit():
        number = float(value)
        return datetime.fromtimestamp(number / 1000 if number > 10_000_000_000 else number, tz=timezone.utc)
    text = str(value)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            moment = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def _relative(value: Any, now: datetime | None = None) -> str:
    """Fecha relativa en la zona de TOOL_LIMITS_TIMEZONE: 'hace 2 h', 'ayer 18:40', 'lun 09:15', '3 nov'."""
    moment = _moment(value)
    if moment is None:
        return str(value or "")
    zone = limits_timezone()
    now = (now or datetime.now(timezone.utc)).astimezone(zone)
    local = moment.astimezone(zone)
    delta = (now - local).total_seconds()
    hhmm = local.strftime("%H:%M")
    if delta < 0:  # futuro (eventos)
        ahead = -delta
        if ahead < 3600:
            return f"en {max(1, int(ahead // 60))} min"
        if local.date() == now.date():
            return f"hoy {hhmm}"
        if local.date() == now.date() + timedelta(days=1):
            return f"mañana {hhmm}"
        if ahead < 6 * 86400:
            return f"{_DAYS[local.weekday()]} {hhmm}"
        return f"{local.day} {_MONTHS[local.month - 1]}" + ("" if local.year == now.year else f" {local.year}")
    if delta < 60:
        return "ahora"
    if delta < 3600:
        return f"hace {int(delta // 60)} min"
    if local.date() == now.date():
        return f"hace {int(delta // 3600)} h"
    if local.date() == now.date() - timedelta(days=1):
        return f"ayer {hhmm}"
    if delta < 6 * 86400:
        return f"{_DAYS[local.weekday()]} {hhmm}"
    return f"{local.day} {_MONTHS[local.month - 1]}" + ("" if local.year == now.year else f" {local.year}")


def _label_time(value: Any) -> str:
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    if moment.tzinfo is not None:
        moment = moment.astimezone(limits_timezone())
    return f"{_DAYS[moment.weekday()]} {moment.strftime('%d/%m %H:%M')}"


def split_sender(sender: str) -> tuple[str, str]:
    """'Nombre <correo>' -> (nombre, correo). Sin nombre: (correo, correo)."""
    from email.utils import parseaddr

    name, address = parseaddr(sender or "")
    name = name.strip().strip('"')
    address = address.strip()
    if not address and not name:
        return (sender or "", "")
    return (name or address, address)


def _name_of(sender: str) -> str:
    return split_sender(sender)[0]


# Categorias = etiquetas propias de Gmail (no se inventan): orden de los grupos en la UI.
EMAIL_GROUPS = [
    ("importante", "Importante"),
    ("personal", "Personal"),
    ("notificaciones", "Notificaciones"),
    ("foros", "Foros"),
    ("social", "Redes sociales"),
    ("sin_categoria", "Sin categoría"),
    ("promociones", "Promociones"),
]
GROUP_LABELS = dict(EMAIL_GROUPS)
_BADGES = {"IMPORTANT": "Importante", "STARRED": "Destacado", "CATEGORY_PERSONAL": "Personal", "CATEGORY_UPDATES": "Notificaciones",
           "CATEGORY_PROMOTIONS": "Promociones", "CATEGORY_SOCIAL": "Redes sociales", "CATEGORY_FORUMS": "Foros"}


def email_category(labels: list[str] | None) -> str:
    """
    Grupo segun las etiquetas de Gmail: destacado o marcado importante (fuera de Promociones /
    Redes sociales / Foros) -> importante; luego la pestana de categoria de Gmail.
    """
    tags = set(labels or [])
    if "STARRED" in tags:
        return "importante"
    if "CATEGORY_PROMOTIONS" in tags:
        return "promociones"
    if "CATEGORY_SOCIAL" in tags:
        return "social"
    if "CATEGORY_FORUMS" in tags:
        return "foros"
    if "IMPORTANT" in tags:
        return "importante"
    if "CATEGORY_UPDATES" in tags:
        return "notificaciones"
    if "CATEGORY_PERSONAL" in tags:
        return "personal"
    return "sin_categoria"


def _email(item: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    labels = list(item.get("labels") or [])
    name, address = split_sender(str(item.get("from") or ""))
    category = email_category(labels)
    result = {
        "message_id": item.get("message_id") or item.get("id"),
        "thread_id": item.get("thread_id") or item.get("threadId"),
        "from": item.get("from") or "",
        "from_name": name,
        "from_email": address,
        "to": item.get("to") or "",
        "subject": item.get("subject") or "(sin asunto)",
        "date": item.get("date") or "",
        "date_relative": _relative(item.get("internal_date_ms") or item.get("date"), now),
        "snippet": (item.get("snippet") or "")[:240],
        "unread": "UNREAD" in labels,
        "category": category,
        "category_label": GROUP_LABELS[category],
        "badges": [label for key, label in _BADGES.items() if key in labels],
    }
    if "has_attachments" in item:
        result["has_attachments"] = bool(item["has_attachments"])
    return result


def group_emails(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups = []
    for key, label in EMAIL_GROUPS:
        members = [item for item in items if item.get("category") == key]
        if members:
            groups.append({"key": key, "label": label, "count": len(members), "items": members,
                           "collapsed": key not in {"importante", "personal"} and len(members) > 3})
    return groups


def total_text(total: Any, exact: bool) -> str | None:
    if total is None:
        return None
    return f"{total}" if exact else f"~{total} (aprox.)"


def page_label(*, count: int, offset: int, total: Any, exact: bool, has_more: bool, noun: str) -> str:
    """Encabezado sin cifras inventadas: 'Mostrando 10 de ~23 no leídos', '4 no leídos', 'Mostrando 10 (hay más)'."""
    shown = (f"{offset + 1}-{offset + count}" if count > 1 else f"{offset + 1}") if offset else f"{count}"
    if total is None:
        return f"Mostrando {shown} {noun}" + (" (hay más)" if has_more else "")
    if not offset and not has_more and exact and count == total:
        return f"{total} {noun}"
    return f"Mostrando {shown} de {'' if exact else '~'}{total} {noun}"


def _event(item: dict[str, Any]) -> dict[str, Any]:
    return {**{k: item.get(k) for k in ("event_id", "title", "start", "end", "html_link", "meet_link", "location", "status")},
            "attendees": item.get("attendees") or [], "start_label": _label_time(item.get("start")), "end_label": _label_time(item.get("end"))}


def _paging(output: dict[str, Any], count: int, offset: int, noun: str) -> dict[str, Any]:
    total = output.get("total")
    exact = bool(output.get("total_exact"))
    has_more = bool(output.get("has_more"))
    return {"total": total, "total_exact": exact, "has_more": has_more, "offset": offset,
            "summary_label": page_label(count=count, offset=offset, total=total, exact=exact, has_more=has_more, noun=noun)}


def normalize_display(tool_key: str, output: Any, *, offset: int = 0, max_items: int | None = None,
                      now: datetime | None = None) -> dict[str, Any] | None:
    """Bloque tipado para la UI a partir del resultado real de la herramienta."""
    if not isinstance(output, dict):
        return None
    limit = max_items if max_items and max_items > 0 else None
    if tool_key.startswith("skill:"):  # fase 24: paquetes de skill
        artifact = output.get("artifact")
        if not isinstance(artifact, dict) or not artifact.get("url"):
            return None  # skills de texto: el resultado va directo al LLM
        return {"type": "artifact", "skill": output.get("skill"), "artifact_id": artifact.get("artifact_id"), "title": artifact.get("title") or "",
                "status": artifact.get("status") or "pending", "url": artifact["url"], "kind": artifact.get("kind")}
    if output.get("action") and "ok" in output:  # respuesta estandar de un flujo de accion
        ids = {k: v for k, v in output.items() if k not in {"ok", "action", "resumen"} and v not in (None, "")}
        links = {k: v for k, v in ids.items() if isinstance(v, str) and v.startswith("http")}
        return {"type": "action_result", "ok": bool(output.get("ok")), "action": output.get("action"), "summary": output.get("resumen") or "",
                "ids": {k: v for k, v in ids.items() if k not in links}, "links": links}
    if tool_key == "gmail.search":
        items = [_email(m, now) for m in (output.get("messages") or [])[:limit]]
        query = str(output.get("query") or "")
        unread = "is:unread" in query.lower() or "label:unread" in query.lower()
        noun = "no leídos" if unread else "correos"
        return {"type": "email_list", "count": len(items), "query": query, "unread_query": unread, "items": items,
                "groups": group_emails(items), **_paging(output, len(items), offset, noun)}
    if tool_key == "gmail.get":
        return {"type": "email", "item": {**_email(output), "body_text": (output.get("body_text") or "")[:4000]}}
    if tool_key == "google.calendar.list_events":
        items = [_event(e) for e in (output.get("events") or [])[:limit]]
        return {"type": "event_list", "count": len(items), "items": items, **_paging(output, len(items), offset, "eventos")}
    if tool_key == "google.calendar.find_free_slots":
        return {"type": "slot_list", "count": output.get("count", 0), "timezone": output.get("timezone"),
                "items": [{"start": s.get("start"), "end": s.get("end"), "start_label": _label_time(s.get("start")), "end_label": _label_time(s.get("end"))} for s in output.get("slots") or []]}
    if tool_key == "google.drive.search_files":
        items = [
            {"file_id": f.get("file_id"), "name": f.get("name"), "mime_type": f.get("mime_type"), "link": f.get("web_link"), "owner": f.get("owner"),
             "modified_relative": _relative(f.get("modified_time"), now)} for f in (output.get("files") or [])[:limit]]
        return {"type": "file_list", "count": len(items), "items": items, **_paging(output, len(items), offset, "archivos")}
    if tool_key == "google.drive.get_file_text":
        return {"type": "file_text", "item": {"file_id": output.get("file_id"), "name": output.get("name"), "link": output.get("web_link"),
                                               "excerpt": (output.get("text") or "")[:1200], "truncated": bool(output.get("truncated")), "chars": output.get("chars")}}
    if tool_key in {"google.sheets.read_range", "google.sheets.find_rows"}:
        rows = output.get("rows") or []
        if tool_key == "google.sheets.find_rows":
            header = output.get("header") or []
            table = [header] + [[row.get(column, "") for column in header] for row in rows]
        else:
            table = rows
        body = table[1:51][:limit]
        block = {"type": "rows", "count": len(body), "range": output.get("range"),
                 "header": table[0] if table else [], "items": [{"row": " | ".join(str(c) for c in r), "cells": r} for r in body]}
        if tool_key == "google.sheets.find_rows":
            block.update(_paging(output, len(body), offset, "filas"))
        return block
    if tool_key == "slack.list_channels":
        return {"type": "channel_list", "count": output.get("count", 0), "items": [{"id": c.get("id"), "name": c.get("name"), "is_member": c.get("is_member")} for c in output.get("channels") or []]}
    if tool_key == "slack.get_user":
        return {"type": "user", "item": {k: output.get(k) for k in ("id", "name", "real_name", "display_name", "email")}}
    return None


class _Safe(dict):
    def __missing__(self, key: str) -> str:
        return ""


def render_template(block: dict[str, Any], template: str | None, max_items: int) -> str:
    items = block.get("items")
    if not isinstance(items, list):
        item = block.get("item") or {}
        items = [item]
    pattern = template or DEFAULT_TEMPLATES.get(str(block.get("type")), "- {name}{title}{subject}")
    lines = []
    for item in items[:max_items]:
        flat = {k: (", ".join(map(str, v)) if isinstance(v, list) else ("" if v is None else v)) for k, v in item.items()} if isinstance(item, dict) else {}
        try:
            lines.append(pattern.format_map(_Safe(flat)).strip())
        except (ValueError, IndexError):
            lines.append(str(item))
    more = len(items) - max_items
    if more > 0:
        lines.append(f"(y {more} mas)")
    return "\n".join(lines) if lines else "(sin resultados)"


# ============================================================ vista para el LLM (fase 20)

TRIAGE_INSTRUCTION = (
    "El usuario YA ve las tarjetas agrupadas por categoria. Responde en 1 o 2 oraciones de triage, sin listas, "
    "sin vinetas y sin negritas: cuantos hay (usa resumen.total_texto tal cual; si total_exacto es false di 'aprox.' "
    "o '~'; si total es null no digas un total), cuantos se muestran, lo relevante (Importante / Personal: remitente y tema) "
    "y el resto resumido por categoria con remitentes (ej.: 'El resto son promociones (Paris x2, Canva)'). "
    "Si hay_mas es true, ofrece ver los siguientes."
)
LIST_INSTRUCTION = (
    "El usuario YA ve las tarjetas. Responde en 1 o 2 oraciones con lo relevante, sin repetir la lista, sin vinetas ni negritas. "
    "No afirmes un total que no este en resumen.total_texto; si hay_mas es true di que hay mas resultados y ofrece verlos."
)


def summary_for_llm(block: dict[str, Any]) -> dict[str, Any]:
    """Resumen compacto (cabe en el limite de caracteres) con totales reales y la instruccion de triage."""
    items = block.get("items") if isinstance(block.get("items"), list) else []
    summary: dict[str, Any] = {
        "mostrando": len(items),
        "desde": int(block.get("offset") or 0) + 1,
        "total": block.get("total"),
        "total_exacto": bool(block.get("total_exact")),
        "total_texto": total_text(block.get("total"), bool(block.get("total_exact"))),
        "hay_mas": bool(block.get("has_more")),
        "encabezado": block.get("summary_label"),
    }
    kind = block.get("type")
    if kind == "artifact":
        return {"mostrado_al_usuario": "Se mostro una tarjeta con el link al resultado.", "titulo": block.get("title"), "url": block.get("url"),
                "estado": "generando (tarda cerca de un minuto)" if block.get("status") == "pending" else block.get("status"),
                "instruccion": "Responde en 1-2 frases: confirma que se esta generando y escribe el link tal cual en una linea propia "
                               "(en WhatsApp no hay tarjetas). No describas el contenido como si ya lo hubieras visto."}
    if kind == "email_list":
        summary["por_categoria"] = {group["label"]: group["count"] for group in block.get("groups") or []}
        rows = [{"de": item.get("from_name"), "asunto": item.get("subject"), "categoria": item.get("category_label"),
                 "fecha": item.get("date_relative"), "no_leido": item.get("unread"), "extracto": (item.get("snippet") or "")[:110]}
                for item in items]
        return {"mostrado_al_usuario": f"Se mostraron {len(items)} tarjeta(s) de correo agrupadas por categoria.", "resumen": summary,
                "correos": rows, "instruccion": TRIAGE_INSTRUCTION}
    if kind == "event_list":
        rows = [{"titulo": item.get("title"), "inicio": item.get("start_label"), "lugar": item.get("location") or None} for item in items]
    elif kind == "file_list":
        rows = [{"nombre": item.get("name"), "modificado": item.get("modified_relative"), "dueno": item.get("owner")} for item in items]
    elif kind == "rows":
        rows = [item.get("row") for item in items]
    else:
        return {}
    return {"mostrado_al_usuario": f"Se mostraron {len(items)} tarjeta(s).", "resumen": summary, "datos": rows, "instruccion": LIST_INSTRUCTION}
