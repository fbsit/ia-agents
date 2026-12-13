"""Persistencia de las tareas largas del agente (dbapi: SQLite o Postgres)."""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from clasificacion_langchain.persistence import dbapi

ACTIVE_STATUSES = ("planificando", "esperando_aprobacion", "en_cola", "ejecutando")
_FIELDS = ("title", "plan", "budget_usd", "max_steps", "spent_usd", "plan_spent_usd", "steps_used", "result", "stop_reason",
           "library_entry_id", "action_id", "detail", "decided_by", "plan_expires_at", "approved_at", "started_at", "finished_at")


class TaskStore:
    def __init__(self, db_path: str | Path, clock: Any = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        self._lock = threading.Lock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_tasks (
                    task_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    request TEXT NOT NULL,
                    status TEXT NOT NULL,
                    plan TEXT,
                    budget_usd REAL NOT NULL,
                    max_steps INTEGER NOT NULL,
                    spent_usd REAL NOT NULL DEFAULT 0,
                    plan_spent_usd REAL NOT NULL DEFAULT 0,
                    steps_used INTEGER NOT NULL DEFAULT 0,
                    result TEXT,
                    stop_reason TEXT,
                    library_entry_id TEXT,
                    action_id TEXT,
                    detail TEXT,
                    created_by TEXT,
                    decided_by TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    plan_expires_at REAL,
                    approved_at REAL,
                    started_at REAL,
                    finished_at REAL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_tasks_agent ON agent_tasks (company_id, agent_id, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_tasks_status ON agent_tasks (status, updated_at)")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def create(self, task: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        task_id = f"tsk_{uuid.uuid4().hex[:20]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_tasks (task_id, company_id, agent_id, title, request, status, budget_usd, max_steps, created_by, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (task_id, task["company_id"], task["agent_id"], task["title"], task["request"], "planificando", float(task["budget_usd"]),
                 int(task["max_steps"]), task.get("created_by"), now, now))
        return self.by_id(task_id) or {}

    def by_id(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return dict(row) if row else None

    def get(self, company_id: str, agent_id: str, task_id: str) -> dict[str, Any] | None:
        task = self.by_id(task_id)
        return task if task and task["company_id"] == company_id and task["agent_id"] == agent_id else None

    def list(self, company_id: str, agent_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_tasks WHERE company_id = ? AND agent_id = ? ORDER BY created_at DESC LIMIT ?",
                                (company_id, agent_id, limit)).fetchall()
        return [dict(row) for row in rows]

    def transition(self, task_id: str, from_statuses: tuple[str, ...], to_status: str, fields: dict[str, Any] | None = None) -> bool:
        """Cambio de estado atomico: solo si la tarea sigue en uno de ``from_statuses`` (una sola ejecucion aunque se reencole)."""
        values = {key: value for key, value in (fields or {}).items() if key in _FIELDS}
        assignments = ", ".join([f"{key} = ?" for key in values] + ["status = ?", "updated_at = ?"])
        marks = ", ".join("?" for _ in from_statuses)
        with self._lock, self._connect() as conn:
            cursor = conn.execute(f"UPDATE agent_tasks SET {assignments} WHERE task_id = ? AND status IN ({marks})",
                                  (*values.values(), to_status, self.clock(), task_id, *from_statuses))
        return cursor.rowcount == 1

    def count_active(self, company_id: str, agent_id: str) -> int:
        marks = ", ".join("?" for _ in ACTIVE_STATUSES)
        with self._connect() as conn:
            row = conn.execute(f"SELECT COUNT(*) AS total FROM agent_tasks WHERE company_id = ? AND agent_id = ? AND status IN ({marks})",
                               (company_id, agent_id, *ACTIVE_STATUSES)).fetchone()
        return int(row["total"] or 0)

    def created_since(self, company_id: str, agent_id: str, since: float) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS total FROM agent_tasks WHERE company_id = ? AND agent_id = ? AND created_at >= ?",
                               (company_id, agent_id, since)).fetchone()
        return int(row["total"] or 0)

    def expire(self, now: float, running_timeout: float) -> int:
        """Planes sin decision a tiempo -> vencida; ejecuciones colgadas (el proceso murio) -> fallida."""
        with self._lock, self._connect() as conn:
            first = conn.execute("UPDATE agent_tasks SET status = 'vencida', detail = 'El plan vencio sin decision', updated_at = ? "
                                 "WHERE status = 'esperando_aprobacion' AND plan_expires_at < ?", (now, now)).rowcount
            second = conn.execute("UPDATE agent_tasks SET status = 'fallida', detail = 'La ejecucion se interrumpio (motor reiniciado)', "
                                  "finished_at = ?, updated_at = ? WHERE status = 'ejecutando' AND started_at < ?",
                                  (now, now, now - running_timeout)).rowcount
        return int(first or 0) + int(second or 0)

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_tasks WHERE agent_id = ?", (agent_id,))
