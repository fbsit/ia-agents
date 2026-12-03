"""Persistencia de tareas de codigo (fase 26): runners locales, cola de tareas y su progreso (SQLite)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from clasificacion_langchain.persistence import dbapi

JOB_STATUSES = {"queued", "running", "done", "failed", "cancelled"}


class CodingStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS coding_settings (
                    agent_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS coding_runners (
                    agent_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    runner_id TEXT NOT NULL,
                    label TEXT,
                    projects_json TEXT NOT NULL,
                    last_seen REAL NOT NULL,
                    PRIMARY KEY (agent_id, runner_id)
                );
                CREATE TABLE IF NOT EXISTS coding_jobs (
                    job_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    requested_by TEXT,
                    project TEXT NOT NULL,
                    instruction TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    runner_id TEXT,
                    summary TEXT,
                    result_json TEXT,
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_coding_jobs_agent ON coding_jobs (company_id, agent_id, created_at);
                CREATE TABLE IF NOT EXISTS coding_job_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    at REAL NOT NULL,
                    message TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_coding_job_events_job ON coding_job_events (job_id, id);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ ajustes
    def is_enabled(self, agent: Any) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM coding_settings WHERE agent_id = ?", (agent.agent_id,)).fetchone()
        return bool(row and row["company_id"] == agent.company_id and row["enabled"])

    def set_enabled(self, agent: Any, enabled: bool) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO coding_settings (agent_id, company_id, enabled, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET company_id = excluded.company_id, enabled = excluded.enabled, updated_at = excluded.updated_at
                """,
                (agent.agent_id, agent.company_id, 1 if enabled else 0, time.time()),
            )

    # ------------------------------------------------------------ runners
    def heartbeat(self, agent: Any, runner_id: str, label: str, projects: list[dict[str, Any]]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO coding_runners (agent_id, company_id, runner_id, label, projects_json, last_seen) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id, runner_id) DO UPDATE SET company_id = excluded.company_id, label = excluded.label,
                    projects_json = excluded.projects_json, last_seen = excluded.last_seen
                """,
                (agent.agent_id, agent.company_id, runner_id, label, json.dumps(projects, ensure_ascii=False), time.time()),
            )

    def runners(self, agent: Any) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM coding_runners WHERE agent_id = ? AND company_id = ? ORDER BY last_seen DESC",
                (agent.agent_id, agent.company_id),
            ).fetchall()
        return [{"runner_id": r["runner_id"], "label": r["label"], "projects": json.loads(r["projects_json"]), "last_seen": r["last_seen"]}
                for r in rows]

    # ------------------------------------------------------------ tareas
    def create_job(self, agent: Any, *, session_id: str, requested_by: str | None, project: str, instruction: str, mode: str) -> dict:
        now = time.time()
        job_id = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO coding_jobs (job_id, company_id, org_id, agent_id, session_id, requested_by, project, instruction, mode,
                                         status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (job_id, agent.company_id, getattr(agent, "org_id", "") or "", agent.agent_id, session_id, requested_by, project,
                 instruction, mode, now, now),
            )
        return self.get_job(agent, job_id)  # type: ignore[return-value]

    def claim_next(self, agent: Any, runner_id: str, projects: set[str]) -> dict | None:
        """La tarea en cola mas antigua de un proyecto que este runner atiende (atomico entre runners)."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id, project FROM coding_jobs WHERE agent_id = ? AND company_id = ? AND status = 'queued' ORDER BY created_at",
                (agent.agent_id, agent.company_id),
            ).fetchall()
            target = next((row["job_id"] for row in rows if row["project"] in projects), None)
            if target is None:
                return None
            now = time.time()
            updated = conn.execute(
                "UPDATE coding_jobs SET status = 'running', runner_id = ?, started_at = ?, updated_at = ? WHERE job_id = ? AND status = 'queued'",
                (runner_id, now, now, target),
            ).rowcount
        return self.get_job(agent, target) if updated else None

    def add_event(self, agent: Any, job_id: str, message: str) -> bool:
        if self.get_job(agent, job_id) is None:
            return False
        with self._lock, self._connect() as conn:
            conn.execute("INSERT INTO coding_job_events (job_id, at, message) VALUES (?, ?, ?)", (job_id, time.time(), message[:500]))
            conn.execute("UPDATE coding_jobs SET updated_at = ? WHERE job_id = ?", (time.time(), job_id))
        return True

    def finish(self, agent: Any, job_id: str, *, status: str, summary: str, result: dict[str, Any]) -> dict | None:
        if status not in {"done", "failed", "cancelled"}:
            raise ValueError(f"Estado final invalido: {status}")
        if self.get_job(agent, job_id) is None:
            return None
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE coding_jobs SET status = ?, summary = ?, result_json = ?, finished_at = ?, updated_at = ? WHERE job_id = ?",
                (status, summary[:4000], json.dumps(result, ensure_ascii=False), now, now, job_id),
            )
        return self.get_job(agent, job_id)

    def get_job(self, agent: Any, job_id: str, *, with_events: bool = False) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM coding_jobs WHERE job_id = ? AND agent_id = ? AND company_id = ?",
                               (job_id, agent.agent_id, agent.company_id)).fetchone()
            events = conn.execute("SELECT at, message FROM coding_job_events WHERE job_id = ? ORDER BY id", (job_id,)).fetchall() \
                if (row is not None and with_events) else []
        if row is None:
            return None
        job = {key: row[key] for key in row.keys() if key != "result_json"}
        job["result"] = json.loads(row["result_json"]) if row["result_json"] else None
        if with_events:
            job["events"] = [{"at": e["at"], "message": e["message"]} for e in events]
        return job

    def list_jobs(self, agent: Any, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id FROM coding_jobs WHERE agent_id = ? AND company_id = ? ORDER BY created_at DESC LIMIT ?",
                (agent.agent_id, agent.company_id, max(1, min(limit, 100))),
            ).fetchall()
        return [job for job in (self.get_job(agent, row["job_id"]) for row in rows) if job is not None]

    def fail_stale_running(self, older_than_seconds: float) -> int:
        """Tareas 'running' sin noticias del runner (se cerro Jarvis o se corto la luz) pasan a fallidas."""
        cutoff = time.time() - older_than_seconds
        with self._lock, self._connect() as conn:
            return conn.execute(
                "UPDATE coding_jobs SET status = 'failed', summary = 'El runner dejo de responder durante la tarea', finished_at = ?, "
                "updated_at = ? WHERE status = 'running' AND updated_at < ?",
                (time.time(), time.time(), cutoff),
            ).rowcount
