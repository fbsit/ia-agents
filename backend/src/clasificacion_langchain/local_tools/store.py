"""Persistencia de las herramientas locales: runners que las ofrecen y la cola de trabajos (dbapi: SQLite o Postgres)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from clasificacion_langchain.persistence import dbapi


class LocalToolStore:
    def __init__(self, db_path: str | Path, clock: Any = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        self._lock = threading.Lock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS local_tool_runners (
                    runner_key TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    runner_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL,
                    last_seen REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_local_tool_runners_agent ON local_tool_runners (company_id, agent_id);
                CREATE TABLE IF NOT EXISTS local_tool_jobs (
                    job_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT,
                    tool TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error TEXT,
                    runner_id TEXT,
                    created_at REAL NOT NULL,
                    claimed_at REAL,
                    finished_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_local_tool_jobs_queue ON local_tool_jobs (company_id, agent_id, status, created_at);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ runners
    def heartbeat(self, company_id: str, agent_id: str, runner_id: str, label: str, capabilities: dict[str, Any]) -> None:
        key = f"{agent_id}:{runner_id}"
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM local_tool_runners WHERE runner_key = ?", (key,))
            conn.execute("INSERT INTO local_tool_runners (runner_key, company_id, agent_id, runner_id, label, capabilities_json, last_seen) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)", (key, company_id, agent_id, runner_id, label, json.dumps(capabilities), self.clock()))

    def runners(self, company_id: str, agent_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM local_tool_runners WHERE company_id = ? AND agent_id = ?", (company_id, agent_id)).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["capabilities"] = json.loads(data.pop("capabilities_json") or "{}")
            result.append(data)
        return result

    # ------------------------------------------------------------ trabajos
    def create(self, company_id: str, agent_id: str, session_id: str | None, tool: str, args: dict[str, Any]) -> str:
        job_id = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute("INSERT INTO local_tool_jobs (job_id, company_id, agent_id, session_id, tool, args_json, status, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (job_id, company_id, agent_id, session_id, tool, json.dumps(args, ensure_ascii=False), "queued", self.clock()))
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM local_tool_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["args"] = json.loads(data.pop("args_json") or "{}")
        data["result"] = json.loads(data.pop("result_json")) if data.get("result_json") else None
        return data

    def claim(self, company_id: str, agent_id: str, runner_id: str, newer_than: float) -> dict[str, Any] | None:
        """El trabajo mas antiguo aun vigente pasa a 'running' para un solo runner."""
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE local_tool_jobs SET status = 'expired', finished_at = ? WHERE company_id = ? AND agent_id = ? "
                         "AND status = 'queued' AND created_at < ?", (self.clock(), company_id, agent_id, newer_than))
            row = conn.execute("SELECT job_id FROM local_tool_jobs WHERE company_id = ? AND agent_id = ? AND status = 'queued' "
                               "ORDER BY created_at LIMIT 1", (company_id, agent_id)).fetchone()
            if row is None:
                return None
            cursor = conn.execute("UPDATE local_tool_jobs SET status = 'running', runner_id = ?, claimed_at = ? WHERE job_id = ? "
                                  "AND status = 'queued'", (runner_id, self.clock(), row["job_id"]))
            if cursor.rowcount != 1:
                return None
        return self.get(row["job_id"])

    def complete(self, company_id: str, agent_id: str, job_id: str, runner_id: str, ok: bool, result: Any, error: str | None) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "UPDATE local_tool_jobs SET status = ?, result_json = ?, error = ?, finished_at = ? WHERE job_id = ? AND company_id = ? "
                "AND agent_id = ? AND runner_id = ? AND status = 'running'",
                ("done" if ok else "failed", json.dumps(result, ensure_ascii=False, default=str) if ok else None,
                 None if ok else (error or "Error")[:1000], self.clock(), job_id, company_id, agent_id, runner_id))
        return cursor.rowcount == 1

    def abandon(self, job_id: str, reason: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE local_tool_jobs SET status = 'expired', error = ?, finished_at = ? WHERE job_id = ? "
                         "AND status IN ('queued', 'running')", (reason, self.clock(), job_id))

    def scrub(self, company_id: str, agent_id: str, job_id: str, note: dict[str, Any]) -> None:
        """Reemplaza el resultado (una captura de pantalla) por una nota: la imagen no queda guardada en el motor."""
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE local_tool_jobs SET result_json = ? WHERE job_id = ? AND company_id = ? AND agent_id = ?",
                         (json.dumps(note, ensure_ascii=False), job_id, company_id, agent_id))

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._connect() as conn:
            for table in ("local_tool_runners", "local_tool_jobs"):
                conn.execute(f"DELETE FROM {table} WHERE agent_id = ?", (agent_id,))
