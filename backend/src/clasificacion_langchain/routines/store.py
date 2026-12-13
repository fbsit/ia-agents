"""Persistencia de rutinas programadas, sus corridas y los avisos al dueno (dbapi: SQLite o Postgres)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from clasificacion_langchain.persistence import dbapi


class RoutineStore:
    def __init__(self, db_path: str | Path, clock: Any = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        self._lock = threading.Lock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_routines (
                    routine_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    schedule_json TEXT NOT NULL,
                    timezone TEXT NOT NULL,
                    active_from TEXT NOT NULL,
                    active_to TEXT NOT NULL,
                    enabled INTEGER NOT NULL,
                    next_run_at REAL,
                    last_run_at REAL,
                    last_status TEXT,
                    last_detail TEXT,
                    created_by TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_routines_due ON agent_routines (enabled, next_run_at);
                CREATE INDEX IF NOT EXISTS idx_agent_routines_agent ON agent_routines (company_id, agent_id);
                CREATE TABLE IF NOT EXISTS agent_routine_runs (
                    run_id TEXT PRIMARY KEY,
                    routine_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    trigger TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT,
                    started_at REAL NOT NULL,
                    finished_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_routine_runs_agent ON agent_routine_runs (company_id, agent_id, started_at);
                CREATE TABLE IF NOT EXISTS agent_notifications (
                    notification_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    routine_id TEXT,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL,
                    desktop_delivered_at REAL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_notifications_agent ON agent_notifications (company_id, agent_id, created_at);
                CREATE TABLE IF NOT EXISTS agent_routine_settings (
                    agent_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_tools INTEGER NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(agent_routine_settings)").fetchall()}
            if "owner_user_id" not in columns:
                # Dueno de las rutinas que el agente crea por conversacion: su memoria es la que leen las corridas.
                conn.execute("ALTER TABLE agent_routine_settings ADD COLUMN owner_user_id TEXT")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ ajustes
    def agent_tools(self, company_id: str, agent_id: str) -> bool:
        """El agente puede programar y consultar rutinas por conversacion (opt-in por agente)."""
        with self._connect() as conn:
            row = conn.execute("SELECT agent_tools FROM agent_routine_settings WHERE agent_id = ? AND company_id = ?",
                               (agent_id, company_id)).fetchone()
        return bool(row and row["agent_tools"])

    def set_agent_tools(self, company_id: str, agent_id: str, enabled: bool, owner_user_id: str | None = None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_routine_settings WHERE agent_id = ?", (agent_id,))
            conn.execute("INSERT INTO agent_routine_settings (agent_id, company_id, agent_tools, owner_user_id, updated_at) "
                         "VALUES (?, ?, ?, ?, ?)", (agent_id, company_id, 1 if enabled else 0, owner_user_id, self.clock()))

    def owner(self, company_id: str, agent_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT owner_user_id FROM agent_routine_settings WHERE agent_id = ? AND company_id = ?",
                               (agent_id, company_id)).fetchone()
        return row["owner_user_id"] if row and row["owner_user_id"] else None

    # ------------------------------------------------------------ rutinas
    @staticmethod
    def _routine(row: Any) -> dict[str, Any]:
        data = dict(row)
        data["schedule"] = json.loads(data.pop("schedule_json") or "{}")
        data["enabled"] = bool(data["enabled"])
        return data

    def save(self, routine: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        routine_id = routine.get("routine_id") or uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT created_at, created_by FROM agent_routines WHERE routine_id = ?", (routine_id,)).fetchone()
            conn.execute("DELETE FROM agent_routines WHERE routine_id = ?", (routine_id,))
            conn.execute(
                "INSERT INTO agent_routines (routine_id, company_id, agent_id, name, prompt, schedule_json, timezone, active_from, "
                "active_to, enabled, next_run_at, last_run_at, last_status, last_detail, created_by, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (routine_id, routine["company_id"], routine["agent_id"], routine["name"], routine["prompt"],
                 json.dumps(routine["schedule"], ensure_ascii=False), routine["timezone"], routine.get("active_from") or "",
                 routine.get("active_to") or "", 1 if routine.get("enabled", True) else 0, routine.get("next_run_at"),
                 routine.get("last_run_at"), routine.get("last_status"), routine.get("last_detail"),
                 existing["created_by"] if existing else routine.get("created_by"),
                 existing["created_at"] if existing else now, now),
            )
        return self.get(routine["company_id"], routine["agent_id"], routine_id)  # type: ignore[return-value]

    def get(self, company_id: str, agent_id: str, routine_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_routines WHERE routine_id = ? AND company_id = ? AND agent_id = ?",
                               (routine_id, company_id, agent_id)).fetchone()
        return self._routine(row) if row else None

    def by_id(self, routine_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_routines WHERE routine_id = ?", (routine_id,)).fetchone()
        return self._routine(row) if row else None

    def list(self, company_id: str, agent_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_routines WHERE company_id = ? AND agent_id = ? ORDER BY created_at",
                                (company_id, agent_id)).fetchall()
        return [self._routine(row) for row in rows]

    def delete(self, company_id: str, agent_id: str, routine_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute("DELETE FROM agent_routines WHERE routine_id = ? AND company_id = ? AND agent_id = ?",
                                  (routine_id, company_id, agent_id))
        return cursor.rowcount > 0

    def due(self, now: float, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_routines WHERE enabled = 1 AND next_run_at IS NOT NULL AND next_run_at <= ? "
                                "ORDER BY next_run_at LIMIT ?", (now, limit)).fetchall()
        return [self._routine(row) for row in rows]

    def claim(self, routine_id: str, expected_next: float, new_next: float | None) -> bool:
        """Mueve el proximo disparo solo si nadie lo movio antes: una corrida por disparo aunque haya varias replicas."""
        with self._lock, self._connect() as conn:
            cursor = conn.execute("UPDATE agent_routines SET next_run_at = ? WHERE routine_id = ? AND enabled = 1 AND next_run_at = ?",
                                  (new_next, routine_id, expected_next))
        return cursor.rowcount == 1

    def finish(self, routine_id: str, status: str, detail: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE agent_routines SET last_run_at = ?, last_status = ?, last_detail = ? WHERE routine_id = ?",
                         (self.clock(), status, detail[:500], routine_id))

    # ------------------------------------------------------------ corridas
    def start_run(self, routine: dict[str, Any], trigger: str) -> str:
        run_id = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute("INSERT INTO agent_routine_runs (run_id, routine_id, company_id, agent_id, trigger, status, detail, started_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, routine["routine_id"], routine["company_id"], routine["agent_id"], trigger, "corriendo", "", self.clock()))
        return run_id

    def end_run(self, run_id: str, status: str, detail: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE agent_routine_runs SET status = ?, detail = ?, finished_at = ? WHERE run_id = ?",
                         (status, detail[:500], self.clock(), run_id))

    def runs_since(self, company_id: str, agent_id: str, since: float) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS total FROM agent_routine_runs WHERE company_id = ? AND agent_id = ? AND started_at >= ?",
                               (company_id, agent_id, since)).fetchone()
        return int(row["total"] or 0)

    def runs(self, company_id: str, agent_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_routine_runs WHERE company_id = ? AND agent_id = ? ORDER BY started_at DESC LIMIT ?",
                                (company_id, agent_id, limit)).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------ avisos
    def notify(self, company_id: str, agent_id: str, routine_id: str | None, title: str, body: str) -> dict[str, Any]:
        notification_id = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute("INSERT INTO agent_notifications (notification_id, company_id, agent_id, routine_id, title, body, status, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (notification_id, company_id, agent_id, routine_id, title[:120], body[:6000], "nueva", self.clock()))
        return self.notifications(company_id, agent_id, limit=1)[0]

    def notifications(self, company_id: str, agent_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_notifications WHERE company_id = ? AND agent_id = ? ORDER BY created_at DESC LIMIT ?",
                                (company_id, agent_id, limit)).fetchall()
        return [dict(row) for row in rows]

    def mark_read(self, company_id: str, agent_id: str, notification_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute("UPDATE agent_notifications SET status = 'leida' WHERE notification_id = ? AND company_id = ? AND agent_id = ?",
                                  (notification_id, company_id, agent_id))
        return cursor.rowcount > 0

    def claim_desktop(self, company_id: str, agent_id: str, limit: int = 5) -> list[dict[str, Any]]:
        """Avisos aun no entregados al escritorio; quedan marcados para no repetirlos."""
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_notifications WHERE company_id = ? AND agent_id = ? AND desktop_delivered_at IS NULL "
                                "ORDER BY created_at LIMIT ?", (company_id, agent_id, limit)).fetchall()
            claimed = []
            for row in rows:
                cursor = conn.execute("UPDATE agent_notifications SET desktop_delivered_at = ? WHERE notification_id = ? "
                                      "AND desktop_delivered_at IS NULL", (self.clock(), row["notification_id"]))
                if cursor.rowcount == 1:
                    claimed.append(dict(row))
        return claimed

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._connect() as conn:
            for table in ("agent_routines", "agent_routine_runs", "agent_notifications", "agent_routine_settings"):
                conn.execute(f"DELETE FROM {table} WHERE agent_id = ?", (agent_id,))
