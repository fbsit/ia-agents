"""
Historial persistente de ejecuciones de flujos (execute y debug).

Cada corrida del motor (POST /internal/ai/runtime/flows/{id}/execute y
/internal/ai/runtime/flows/debug) deja una fila en flow_executions (SQLite,
SQLITE_DB_PATH) con: execution_id, flow, version (o 'draft' en depuracion),
modo, estado, duracion, quien la lanzo (user_id + email que envia el gateway)
y la traza. La traza se recorta para que una ejecucion con salidas enormes no
infle la base: strings largos, listas largas y, si aun excede el tope, las
salidas por nodo (se conservan nodo, estado, duracion y error).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

MAX_STRING_CHARS = 2000
MAX_LIST_ITEMS = 50
MAX_TRACE_CHARS = 200_000
MAX_IO_CHARS = 20_000


def _shrink(value: Any, depth: int = 0) -> Any:
    if depth > 12:
        return "[...]"
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING_CHARS else value[:MAX_STRING_CHARS] + f"... [+{len(value) - MAX_STRING_CHARS} caracteres]"
    if isinstance(value, list):
        items = [_shrink(item, depth + 1) for item in value[:MAX_LIST_ITEMS]]
        if len(value) > MAX_LIST_ITEMS:
            items.append(f"[+{len(value) - MAX_LIST_ITEMS} elementos]")
        return items
    if isinstance(value, dict):
        return {str(key): _shrink(item, depth + 1) for key, item in value.items()}
    return value


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def truncate_trace(trace: list[dict[str, Any]] | None) -> tuple[list[dict[str, Any]], bool]:
    """Devuelve (traza recortada, si se recorto algo)."""
    if not trace:
        return [], False
    original = _dump(trace)
    shrunk = _shrink(trace)
    truncated = _dump(shrunk) != original
    if len(_dump(shrunk)) > MAX_TRACE_CHARS:
        keep = ("node_id", "name", "type", "status", "duration_ms", "error", "attempts", "pinned", "started_at")
        shrunk = [{key: entry.get(key) for key in keep if key in entry} for entry in shrunk if isinstance(entry, dict)]
        truncated = True
    return shrunk, truncated


def _bounded_json(value: Any) -> str | None:
    if value is None:
        return None
    text = _dump(_shrink(value))
    if len(text) > MAX_IO_CHARS:
        return _dump({"_truncated": True, "preview": text[:MAX_IO_CHARS]})
    return text


class SqliteFlowExecutionStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS flow_executions (
                    execution_id TEXT PRIMARY KEY,
                    created_at_ms INTEGER NOT NULL,
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    flow_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    version_label TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_ms INTEGER,
                    started_at TEXT,
                    actor_user_id TEXT,
                    actor_email TEXT,
                    stop_after_node_id TEXT,
                    node_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    input_json TEXT,
                    output_json TEXT,
                    order_json TEXT,
                    pending_json TEXT,
                    trace_json TEXT,
                    trace_truncated INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_flow_exec_flow_created
                    ON flow_executions (company_id, flow_id, created_at_ms DESC);
                """
            )
            # Fase 16: origen de la ejecucion (manual | trigger). Columna agregada en bases existentes.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(flow_executions)").fetchall()}
            if "origin" not in columns:
                conn.execute("ALTER TABLE flow_executions ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual'")
            # Fase 18: conversacion que origino la ejecucion (herramientas de agente).
            if "conversation_id" not in columns:
                conn.execute("ALTER TABLE flow_executions ADD COLUMN conversation_id TEXT")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def record(
        self,
        *,
        company_id: str,
        org_id: str,
        flow_id: str,
        version: int,
        mode: str,
        result: dict[str, Any],
        input_payload: Any,
        actor_user_id: str | None,
        actor_email: str | None,
        stop_after_node_id: str | None,
        origin: str = "manual",
        conversation_id: str | None = None,
    ) -> None:
        trace, truncated = truncate_trace(result.get("trace"))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO flow_executions (
                    execution_id, created_at_ms, company_id, org_id, flow_id, version, version_label, mode,
                    status, duration_ms, started_at, actor_user_id, actor_email, stop_after_node_id, node_count,
                    error, input_json, output_json, order_json, pending_json, trace_json, trace_truncated, origin, conversation_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(result.get("execution_id")),
                    int(time.time() * 1000),
                    company_id,
                    org_id,
                    flow_id,
                    int(version),
                    f"v{version}" if version > 0 else "draft",
                    mode,
                    str(result.get("status") or "unknown"),
                    result.get("duration_ms"),
                    result.get("started_at"),
                    actor_user_id,
                    (actor_email or "").strip() or None,
                    stop_after_node_id,
                    len(trace),
                    (str(result.get("error"))[:2000] if result.get("error") else None),
                    _bounded_json(input_payload),
                    _bounded_json(result.get("output")),
                    _dump(result.get("order") or []),
                    _dump(result.get("pending_node_ids") or []),
                    _dump(trace),
                    1 if truncated else 0,
                    origin,
                    conversation_id,
                ),
            )

    @staticmethod
    def _summary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "execution_id": row["execution_id"],
            "flow_id": row["flow_id"],
            "version": row["version"],
            "version_label": row["version_label"],
            "mode": row["mode"],
            "status": row["status"],
            "duration_ms": row["duration_ms"],
            "started_at": row["started_at"],
            "created_at_ms": row["created_at_ms"],
            "actor_user_id": row["actor_user_id"],
            "actor_email": row["actor_email"],
            "stop_after_node_id": row["stop_after_node_id"],
            "node_count": row["node_count"],
            "error": row["error"],
            "origin": row["origin"] if "origin" in row.keys() else "manual",
            "conversation_id": row["conversation_id"] if "conversation_id" in row.keys() else None,
        }

    def list(self, *, company_id: str, flow_id: str, limit: int = 30, before_ms: int | None = None) -> list[dict[str, Any]]:
        params: list[Any] = [company_id, flow_id]
        where_before = ""
        if before_ms is not None:
            where_before = " AND created_at_ms < ?"
            params.append(before_ms)
        params.append(max(1, min(limit, 200)))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM flow_executions
                WHERE company_id = ? AND flow_id = ?{where_before}
                ORDER BY created_at_ms DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [self._summary(row) for row in rows]

    def get(self, *, company_id: str, flow_id: str, execution_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM flow_executions WHERE company_id = ? AND flow_id = ? AND execution_id = ?",
                (company_id, flow_id, execution_id),
            ).fetchone()
        if row is None:
            return None

        def _load(raw: str | None, default: Any) -> Any:
            if not raw:
                return default
            try:
                return json.loads(raw)
            except ValueError:
                return default

        detail = self._summary(row)
        detail.update(
            {
                "type": "flow",
                "id": row["flow_id"],
                "input": _load(row["input_json"], None),
                "output": _load(row["output_json"], {}),
                "order": _load(row["order_json"], []),
                "pending_node_ids": _load(row["pending_json"], []),
                "trace": _load(row["trace_json"], []),
                "trace_truncated": bool(row["trace_truncated"]),
            }
        )
        return detail


class FlowExecutionService:
    def __init__(self, store: SqliteFlowExecutionStore | None) -> None:
        self.store = store

    def record(self, **kwargs: Any) -> None:
        self._record_usage(kwargs)
        if self.store is None:
            return
        try:
            self.store.record(**kwargs)
        except Exception as exc:  # noqa: BLE001 - persistir el historial nunca rompe la ejecucion
            logger.warning("flow_execution_record_failed detail=%s", exc)

    @staticmethod
    def _record_usage(kwargs: dict[str, Any]) -> None:
        """Fase 23: una ejecucion de flujo = un evento flow_execution (idempotente por execution_id)."""
        from clasificacion_langchain.usage import record as record_usage

        result = kwargs.get("result") if isinstance(kwargs.get("result"), dict) else {}
        execution_id = str(result.get("execution_id") or "")
        payload = kwargs.get("input_payload") if isinstance(kwargs.get("input_payload"), dict) else {}
        record_usage(company_id=str(kwargs.get("company_id") or ""), org_id=str(kwargs.get("org_id") or ""),
                     agent_id=str(payload.get("agent_id") or "") or None, event_type="flow_execution",
                     idempotency_key=f"flow:{execution_id}" if execution_id else None,
                     meta={"flow_id": kwargs.get("flow_id"), "mode": kwargs.get("mode"), "origin": kwargs.get("origin") or "manual",
                           "status": result.get("status")})

    def list(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self.store.list(**kwargs) if self.store is not None else []

    def get(self, **kwargs: Any) -> dict[str, Any] | None:
        return self.store.get(**kwargs) if self.store is not None else None


def build_flow_execution_service_from_env(sqlite_db_path: str) -> FlowExecutionService:
    backend = os.getenv("FLOW_EXECUTIONS_BACKEND", "sqlite").strip().lower()
    if backend in {"", "none", "off", "disabled"}:
        return FlowExecutionService(store=None)
    try:
        return FlowExecutionService(store=SqliteFlowExecutionStore(sqlite_db_path))
    except Exception as exc:  # noqa: BLE001
        logger.warning("flow_executions_disabled reason=init_failed detail=%s", exc)
        return FlowExecutionService(store=None)
