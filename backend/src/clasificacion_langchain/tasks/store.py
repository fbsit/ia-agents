"""Persistencia de las tareas largas del agente (dbapi: SQLite o Postgres)."""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from clasificacion_langchain.persistence import dbapi

ACTIVE_STATUSES = ("planificando", "esperando_aprobacion", "en_cola", "ejecutando")
_FIELDS = ("title", "plan", "budget_usd", "max_steps", "spent_usd", "plan_spent_usd", "steps_used", "result", "stop_reason",
           "library_entry_id", "action_id", "detail", "decided_by", "plan_expires_at", "approved_at", "started_at", "finished_at",
           "executor", "runner_id", "claimed_at", "token_hash", "token_expires_at", "local_cost_usd", "taint")
# Columnas agregadas despues de la primera version (ejecucion en el PC con Claude Code): se suman a tablas existentes.
_ADDED_COLUMNS = (("executor", "TEXT NOT NULL DEFAULT 'api'"), ("runner_id", "TEXT"), ("claimed_at", "REAL"), ("token_hash", "TEXT"),
                  ("token_expires_at", "REAL"), ("local_cost_usd", "REAL NOT NULL DEFAULT 0"), ("taint", "TEXT"))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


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
            existing = {row["name"] for row in conn.execute("PRAGMA table_info(agent_tasks)").fetchall()}
            for name, ddl in _ADDED_COLUMNS:
                if name not in existing:
                    conn.execute(f"ALTER TABLE agent_tasks ADD COLUMN {name} {ddl}")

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
                "executor, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (task_id, task["company_id"], task["agent_id"], task["title"], task["request"], "planificando", float(task["budget_usd"]),
                 int(task["max_steps"]), task.get("created_by"), task.get("executor") or "api", now, now))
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

    # ------------------------------------------------------------ ejecucion en el PC (Claude Code local)
    def claim_local(self, company_id: str, agent_id: str, runner_id: str, now: float) -> dict[str, Any] | None:
        """El runner del PC toma la tarea local mas antigua sin dueno: un plan por escribir o una ejecucion aprobada.

        Atomico: solo gana quien cambia ``claimed_at`` de NULL a su marca (dos runners nunca toman la misma)."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT task_id, status FROM agent_tasks WHERE company_id = ? AND agent_id = ? AND executor = 'local' "
                "AND claimed_at IS NULL AND status IN ('planificando', 'en_cola') ORDER BY created_at LIMIT 5",
                (company_id, agent_id)).fetchall()
            for row in rows:
                new_status = "ejecutando" if row["status"] == "en_cola" else "planificando"
                cursor = conn.execute(
                    "UPDATE agent_tasks SET claimed_at = ?, runner_id = ?, status = ?, started_at = CASE WHEN ? = 'ejecutando' "
                    "THEN ? ELSE started_at END, updated_at = ? WHERE task_id = ? AND executor = 'local' AND claimed_at IS NULL "
                    "AND status = ?", (now, runner_id, new_status, new_status, now, now, row["task_id"], row["status"]))
                if cursor.rowcount == 1:
                    found = conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (row["task_id"],)).fetchone()
                    return {**dict(found), "phase": "plan" if new_status == "planificando" else "run"}
        return None

    def fall_back_to_api(self, task_id: str, status: str) -> bool:
        """Nadie tomo la tarea en el PC a tiempo: pasa a la API. Atomico contra un claim que llegue justo ahora."""
        with self._lock, self._connect() as conn:
            cursor = conn.execute("UPDATE agent_tasks SET executor = 'api', updated_at = ? WHERE task_id = ? AND executor = 'local' "
                                  "AND claimed_at IS NULL AND status = ?", (self.clock(), task_id, status))
        return cursor.rowcount == 1

    def by_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_tasks WHERE token_hash = ?", (hash_token(token),)).fetchone()
        return dict(row) if row else None

    def use_step(self, task_id: str) -> bool:
        """Un paso de herramienta pedido por Claude Code: solo si quedan pasos (atomico)."""
        with self._lock, self._connect() as conn:
            cursor = conn.execute("UPDATE agent_tasks SET steps_used = steps_used + 1, updated_at = ? WHERE task_id = ? "
                                  "AND steps_used < max_steps", (self.clock(), task_id))
        return cursor.rowcount == 1

    def set_fields(self, task_id: str, status: str, fields: dict[str, Any]) -> bool:
        return self.transition(task_id, (status,), status, fields)

    def expire(self, now: float, running_timeout: float) -> int:
        """Planes sin decision a tiempo -> vencida; ejecuciones colgadas (el proceso murio) -> fallida."""
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE agent_tasks SET status = 'fallida', detail = 'El PC no entrego el plan a tiempo', token_hash = NULL, "
                         "finished_at = ?, updated_at = ? WHERE status = 'planificando' AND claimed_at IS NOT NULL AND claimed_at < ?",
                         (now, now, now - 900))
            first = conn.execute("UPDATE agent_tasks SET status = 'vencida', detail = 'El plan vencio sin decision', updated_at = ? "
                                 "WHERE status = 'esperando_aprobacion' AND plan_expires_at < ?", (now, now)).rowcount
            second = conn.execute("UPDATE agent_tasks SET status = 'fallida', detail = 'La ejecucion se interrumpio (motor reiniciado)', "
                                  "token_hash = NULL, finished_at = ?, updated_at = ? WHERE status = 'ejecutando' AND started_at < ?",
                                  (now, now, now - running_timeout)).rowcount
        return int(first or 0) + int(second or 0)

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_tasks WHERE agent_id = ?", (agent_id,))
