"""Reindexado asincrono: cada pedido de reindexado es una fila en `agent_index_builds` y un job en la cola.

El reindexado sincrono (`POST /agents/{id}/index/rebuild`) sigue existiendo, pero con muchos documentos o embeddings
lentos supera el corte de 30 s de Spring. Este modulo lo separa del request:

    POST /agents/{id}/index/builds        -> 202 + fila `queued`
    GET  /agents/{id}/index/builds/{id}   -> queued | running | done | failed (+ backend, totales, error)

La construccion corre en la cola de `operations/background_jobs.py` (worker o hilo del motor; en modo `thread`, en el
pool local; en `inline`, en el mismo request). El handler recarga el agente desde la base, asi que funciona igual en
otro proceso. Un segundo pedido mientras hay uno activo devuelve el activo en vez de encolar otro.
"""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

INDEX_BUILD_JOB_KIND = "agent_index_build"
ACTIVE_STATUSES = ("queued", "running")


class IndexBuildStore:
    def __init__(self, db_path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_index_builds (
                    build_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    backend TEXT,
                    total_documents INTEGER,
                    total_chunks INTEGER,
                    error TEXT,
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_index_builds_agent ON agent_index_builds (agent_id, created_at)")

    def _connect(self):
        conn = dbapi.connect(self.db_path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        return {key: row[key] for key in row.keys()}

    def create(self, company_id: str, agent_id: str) -> dict[str, Any]:
        now = self.clock()
        build_id = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_index_builds (build_id, company_id, agent_id, status, created_at, updated_at) "
                "VALUES (?, ?, ?, 'queued', ?, ?)",
                (build_id, company_id, agent_id, now, now),
            )
        return self.get(build_id)  # type: ignore[return-value]

    def get(self, build_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            return self._row(conn.execute("SELECT * FROM agent_index_builds WHERE build_id = ?", (build_id,)).fetchone())

    def latest(self, agent_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            return self._row(conn.execute(
                "SELECT * FROM agent_index_builds WHERE agent_id = ? ORDER BY created_at DESC LIMIT 1", (agent_id,)
            ).fetchone())

    def first_done(self, agent_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            return self._row(conn.execute(
                "SELECT * FROM agent_index_builds WHERE agent_id = ? AND status = 'done' ORDER BY finished_at ASC LIMIT 1",
                (agent_id,),
            ).fetchone())

    def active(self, agent_id: str, *, newer_than: float) -> dict[str, Any] | None:
        with self._connect() as conn:
            return self._row(conn.execute(
                "SELECT * FROM agent_index_builds WHERE agent_id = ? AND status IN ('queued', 'running') AND updated_at >= ? "
                "ORDER BY created_at DESC LIMIT 1",
                (agent_id, newer_than),
            ).fetchone())

    def mark_running(self, build_id: str) -> None:
        now = self.clock()
        with self._connect() as conn:
            conn.execute("UPDATE agent_index_builds SET status = 'running', started_at = ?, updated_at = ? WHERE build_id = ?",
                         (now, now, build_id))

    def mark_done(self, build_id: str, *, backend: str, total_documents: int, total_chunks: int) -> None:
        now = self.clock()
        with self._connect() as conn:
            conn.execute(
                "UPDATE agent_index_builds SET status = 'done', backend = ?, total_documents = ?, total_chunks = ?, "
                "error = NULL, finished_at = ?, updated_at = ? WHERE build_id = ?",
                (backend, total_documents, total_chunks, now, now, build_id),
            )

    def mark_failed(self, build_id: str, error: str) -> None:
        now = self.clock()
        with self._connect() as conn:
            conn.execute(
                "UPDATE agent_index_builds SET status = 'failed', error = ?, finished_at = ?, updated_at = ? WHERE build_id = ?",
                (error[:500], now, now, build_id),
            )

    def fail_abandoned(self, *, older_than: float) -> int:
        """Cierra lo que quedo activo sin avanzar (proceso muerto sin cola durable que lo reintente)."""
        now = self.clock()
        with self._connect() as conn:
            return conn.execute(
                "UPDATE agent_index_builds SET status = 'failed', error = 'El reindexado se interrumpio; vuelve a intentarlo', "
                "finished_at = ?, updated_at = ? WHERE status IN ('queued', 'running') AND updated_at < ?",
                (now, now, now - older_than),
            ).rowcount


class IndexBuildService:
    """Encola reindexados y los ejecuta en el handler de la cola."""

    def __init__(self, store: IndexBuildStore, agent_service: Any, jobs: Any, *, active_window_seconds: float = 1800.0) -> None:
        self.store = store
        self.agent_service = agent_service
        self.jobs = jobs
        self.active_window_seconds = active_window_seconds
        jobs.register(INDEX_BUILD_JOB_KIND, self._run_payload)

    def start(self, agent: Any) -> dict[str, Any]:
        current = self.store.active(agent.agent_id, newer_than=self.store.clock() - self.active_window_seconds)
        if current is not None:
            return current
        build = self.store.create(agent.company_id, agent.agent_id)
        logger.info("agent_index_build_queued agent_id=%s company_id=%s build_id=%s", agent.agent_id, agent.company_id,
                    build["build_id"])
        try:
            self.jobs.submit(INDEX_BUILD_JOB_KIND, company_id=agent.company_id, agent_id=agent.agent_id,
                             payload={"build_id": build["build_id"], "agent_id": agent.agent_id, "company_id": agent.company_id})
        except Exception as exc:  # noqa: BLE001 - sin cola no hay construccion: la fila no debe quedar colgada
            self.store.mark_failed(build["build_id"], f"No se pudo encolar el reindexado: {exc}")
        return self.store.get(build["build_id"]) or build

    def get(self, agent: Any, build_id: str) -> dict[str, Any] | None:
        build = self.store.get(build_id)
        if build is None or build["agent_id"] != agent.agent_id or build["company_id"] != agent.company_id:
            return None
        return build

    def latest(self, agent: Any) -> dict[str, Any] | None:
        build = self.store.latest(agent.agent_id)
        if build is None or build["company_id"] != agent.company_id:
            return None
        return build

    def time_to_ready_ms(self, agent: Any) -> int | None:
        """Alta del agente: desde que se creo hasta su primer indice listo (objetivo del roadmap: < 10 min)."""
        created = getattr(agent, "created_at", None)
        first = self.store.first_done(agent.agent_id)
        if created is None or first is None or first.get("finished_at") is None:
            return None
        if created.tzinfo is None:
            from datetime import UTC

            created = created.replace(tzinfo=UTC)
        return max(0, int((float(first["finished_at"]) - created.timestamp()) * 1000))

    def _run_payload(self, payload: dict[str, Any]) -> None:
        build_id = str(payload.get("build_id") or "")
        build = self.store.get(build_id)
        if build is None or build["status"] not in ACTIVE_STATUSES:
            return  # ya termino (job repetido) o no existe
        agent = self.agent_service.repository.get_agent(str(payload.get("agent_id") or ""))
        if agent is None or agent.company_id != payload.get("company_id"):
            self.store.mark_failed(build_id, "El agente ya no existe")
            return
        self.store.mark_running(build_id)
        try:
            result = self.agent_service.rebuild_index(agent)
        except Exception as exc:  # noqa: BLE001 - el error queda en la fila; el usuario decide si reintenta
            self.store.mark_failed(build_id, str(exc) or type(exc).__name__)
            logger.warning("agent_index_build_failed agent_id=%s build_id=%s detail=%s", agent.agent_id, build_id, exc)
            return
        self.store.mark_done(build_id, backend=result.backend, total_documents=result.total_documents,
                             total_chunks=result.total_chunks)
        logger.info("agent_index_build_done agent_id=%s build_id=%s backend=%s chunks=%s", agent.agent_id, build_id,
                    result.backend, result.total_chunks)


def build_payload(build: dict[str, Any]) -> dict[str, Any]:
    def iso(value: Any) -> str | None:
        if value is None:
            return None
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(value)))

    finished = build.get("finished_at")
    started = build.get("started_at")
    return {
        "build_id": build["build_id"],
        "agent_id": build["agent_id"],
        "status": build["status"],
        "backend": build.get("backend"),
        "total_documents": build.get("total_documents"),
        "total_chunks": build.get("total_chunks"),
        "error": build.get("error"),
        "created_at": iso(build.get("created_at")),
        "started_at": iso(started),
        "finished_at": iso(finished),
        "duration_ms": int((float(finished) - float(started)) * 1000) if finished and started else None,
    }
