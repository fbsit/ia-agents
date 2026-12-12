"""Trabajo en segundo plano del motor: memoria, artefactos de skills, reindexado, evaluaciones RAG y flujos disparados.

Tres modos (`BACKGROUND_JOBS_BACKEND`, default `auto` = `redis` si hay `REDIS_URL`, si no `thread`):

- `inline`: corre en el mismo hilo (tests).
- `thread`: pool de hilos dentro del proceso, como antes. Se pierde si el motor se reinicia.
- `redis`: la fila del job vive en `background_jobs` (fuente de verdad, sobre dbapi) y Redis solo transporta el
  `job_id`. Lo consume `cli/worker.py` (contenedor `worker`) y, si `BACKGROUND_WORKER_EMBEDDED` no es false, tambien
  un hilo dentro del motor. Entrega al-menos-una-vez: `claim()` pasa el job de `queued` a `running` de forma atomica,
  asi que un `job_id` repetido en Redis no se ejecuta dos veces. Un barrido periodico reencola lo `queued` que quedo
  sin transportar y lo `running` colgado (worker muerto); tras `BACKGROUND_JOB_MAX_ATTEMPTS` intentos queda `failed`.

Cada job corre dentro de `tenant_scope(company_id)`: respeta la politica de claves LLM del tenant.
Los payloads son JSON (ids y datos), nunca objetos vivos: el handler recarga el agente desde la base.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from clasificacion_langchain.persistence import dbapi
from clasificacion_langchain.settings.llm_keys import tenant_scope

logger = logging.getLogger(__name__)

JobHandler = Callable[[dict[str, Any]], None]

_TRUE = {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default


@dataclass(slots=True)
class BackgroundJob:
    job_id: str
    kind: str
    company_id: str
    agent_id: str
    payload: dict[str, Any]
    status: str
    attempts: int
    error: str | None
    created_at: float
    updated_at: float


class BackgroundJobStore:
    """Fila por job. Estados: queued -> running -> done | failed (o de vuelta a queued para reintentar)."""

    def __init__(self, db_path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS background_jobs (
                    job_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_background_jobs_status ON background_jobs (status, updated_at)")

    def _connect(self):
        conn = dbapi.connect(self.db_path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row(row: Any) -> BackgroundJob | None:
        if row is None:
            return None
        return BackgroundJob(
            job_id=row["job_id"], kind=row["kind"], company_id=row["company_id"], agent_id=row["agent_id"],
            payload=json.loads(row["payload_json"] or "{}"), status=row["status"], attempts=int(row["attempts"] or 0),
            error=row["error"], created_at=float(row["created_at"]), updated_at=float(row["updated_at"]),
        )

    def create(self, kind: str, company_id: str, agent_id: str, payload: dict[str, Any]) -> BackgroundJob:
        now = self.clock()
        job = BackgroundJob(job_id=uuid.uuid4().hex, kind=kind, company_id=company_id, agent_id=agent_id, payload=payload,
                            status="queued", attempts=0, error=None, created_at=now, updated_at=now)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO background_jobs (job_id, kind, company_id, agent_id, payload_json, status, attempts, error, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)",
                (job.job_id, kind, company_id, agent_id, json.dumps(payload, ensure_ascii=False), "queued", now, now),
            )
        return job

    def get(self, job_id: str) -> BackgroundJob | None:
        with self._connect() as conn:
            return self._row(conn.execute("SELECT * FROM background_jobs WHERE job_id = ?", (job_id,)).fetchone())

    def claim(self, job_id: str) -> BackgroundJob | None:
        """queued -> running de forma atomica. None si otro worker ya lo tomo o ya termino."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE background_jobs SET status = 'running', attempts = attempts + 1, updated_at = ? "
                "WHERE job_id = ? AND status = 'queued'",
                (self.clock(), job_id),
            )
            if cursor.rowcount != 1:
                return None
        return self.get(job_id)

    def complete(self, job_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE background_jobs SET status = 'done', error = NULL, updated_at = ? WHERE job_id = ?",
                         (self.clock(), job_id))

    def fail(self, job_id: str, error: str, *, retry: bool) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE background_jobs SET status = ?, error = ?, updated_at = ? WHERE job_id = ?",
                         ("queued" if retry else "failed", error[:500], self.clock(), job_id))

    def requeue_stale(self, *, running_older_than: float, max_attempts: int) -> list[str]:
        """running colgado (worker muerto): vuelve a queued (devuelve sus ids), o failed si ya agoto los intentos."""
        now = self.clock()
        cutoff = now - running_older_than
        with self._connect() as conn:
            failed = conn.execute(
                "UPDATE background_jobs SET status = 'failed', error = 'Sin respuesta del worker', updated_at = ? "
                "WHERE status = 'running' AND updated_at < ? AND attempts >= ?",
                (now, cutoff, max_attempts),
            ).rowcount
            stale = [row["job_id"] for row in conn.execute(
                "SELECT job_id FROM background_jobs WHERE status = 'running' AND updated_at < ?", (cutoff,)
            ).fetchall()]
            requeued = []
            for job_id in stale:
                cursor = conn.execute(
                    "UPDATE background_jobs SET status = 'queued', updated_at = ? WHERE job_id = ? AND status = 'running' AND updated_at < ?",
                    (now, job_id, cutoff),
                )
                if cursor.rowcount == 1:
                    requeued.append(job_id)
        if failed or requeued:
            logger.warning("background_jobs_stale requeued=%s failed=%s", len(requeued), failed)
        return requeued

    def queued_older_than(self, seconds: float, limit: int = 200) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id FROM background_jobs WHERE status = 'queued' AND updated_at < ? ORDER BY updated_at LIMIT ?",
                (self.clock() - seconds, limit),
            ).fetchall()
        return [row["job_id"] for row in rows]

    def purge_finished(self, older_than: float) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM background_jobs WHERE status IN ('done', 'failed') AND updated_at < ?",
                                (self.clock() - older_than,)).rowcount

    def counts(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS total FROM background_jobs GROUP BY status").fetchall()
        return {row["status"]: int(row["total"]) for row in rows}


class RedisJobQueue:
    """Transporte: lista Redis de job_id. Perder un mensaje no pierde el job (el barrido lo reencola desde la base)."""

    def __init__(self, redis_url: str, key: str = "background_jobs") -> None:
        import redis

        self.client = redis.Redis.from_url(redis_url, decode_responses=True)
        self.key = key

    def push(self, job_id: str) -> None:
        self.client.rpush(self.key, job_id)

    def pop(self, timeout_seconds: int = 2) -> str | None:
        item = self.client.blpop(self.key, timeout=max(1, timeout_seconds))
        return str(item[1]) if item else None


class InMemoryJobQueue:
    """Transporte en proceso (tests del modo durable sin Redis)."""

    def __init__(self) -> None:
        import queue

        self._queue: Any = queue.Queue()

    def push(self, job_id: str) -> None:
        self._queue.put(job_id)

    def pop(self, timeout_seconds: int = 2) -> str | None:
        import queue

        try:
            return self._queue.get(timeout=timeout_seconds)
        except queue.Empty:
            return None


class BackgroundJobs:
    def __init__(self, mode: str, *, store: BackgroundJobStore | None = None, queue: Any = None, max_threads: int = 4,
                 max_attempts: int = 3, running_timeout: float = 900.0, requeue_after: float = 60.0) -> None:
        if mode == "durable" and (store is None or queue is None):
            raise ValueError("El modo durable necesita store y queue")
        self.mode = mode  # inline | thread | durable
        self.store = store
        self.queue = queue
        self.max_attempts = max(1, max_attempts)
        self.running_timeout = running_timeout
        self.requeue_after = requeue_after
        self.handlers: dict[str, JobHandler] = {}
        self._pool = ThreadPoolExecutor(max_workers=max(1, max_threads), thread_name_prefix="bg-job") if mode == "thread" else None
        self._worker_started = False
        self._lock = threading.Lock()

    @property
    def durable(self) -> bool:
        return self.mode == "durable"

    def register(self, kind: str, handler: JobHandler) -> None:
        self.handlers[kind] = handler

    def submit(self, kind: str, *, company_id: str, agent_id: str, payload: dict[str, Any]) -> str | None:
        if kind not in self.handlers:
            raise KeyError(f"Sin handler para el job {kind}")
        if self.mode == "inline":
            self._execute(kind, company_id, payload)
            return None
        if self.mode == "thread":
            self._pool.submit(self._execute, kind, company_id, payload)
            return None
        job = self.store.create(kind, company_id, agent_id, payload)
        try:
            self.queue.push(job.job_id)
        except Exception as exc:  # noqa: BLE001 - queda queued en la base; el barrido lo reencola
            logger.warning("background_job_push_failed job_id=%s detail=%s", job.job_id, exc)
        logger.info("background_job_queued kind=%s job_id=%s company_id=%s", kind, job.job_id, company_id)
        return job.job_id

    def _execute(self, kind: str, company_id: str, payload: dict[str, Any]) -> None:
        try:
            with tenant_scope(company_id):
                self.handlers[kind](payload)
        except Exception as exc:  # noqa: BLE001 - en modo hilo/inline el fallo solo se registra
            logger.warning("background_job_failed kind=%s company_id=%s detail=%s", kind, company_id, exc)

    # ------------------------------------------------------------ worker (modo durable)
    def run_job(self, job_id: str) -> str:
        """Ejecuta un job reclamado. Devuelve el estado final: done | queued (reintento) | failed | skipped."""
        job = self.store.claim(job_id)
        if job is None:
            return "skipped"
        handler = self.handlers.get(job.kind)
        if handler is None:
            self.store.fail(job.job_id, f"Sin handler para {job.kind}", retry=False)
            return "failed"
        started = time.perf_counter()
        try:
            with tenant_scope(job.company_id):
                handler(job.payload)
        except Exception as exc:  # noqa: BLE001
            retry = job.attempts < self.max_attempts
            self.store.fail(job.job_id, f"{type(exc).__name__}: {exc}", retry=retry)
            logger.warning("background_job_error kind=%s job_id=%s attempt=%s retry=%s detail=%s", job.kind, job.job_id,
                           job.attempts, retry, exc)
            if retry:
                self._push_quietly(job.job_id)
                return "queued"
            return "failed"
        self.store.complete(job.job_id)
        logger.info("background_job_done kind=%s job_id=%s ms=%s", job.kind, job.job_id, int((time.perf_counter() - started) * 1000))
        return "done"

    def _push_quietly(self, job_id: str) -> None:
        try:
            self.queue.push(job_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("background_job_push_failed job_id=%s detail=%s", job_id, exc)

    def sweep(self) -> int:
        """Reencola lo colgado y lo que quedo queued sin transporte. Un job_id repetido es inofensivo (claim)."""
        recovered = self.store.requeue_stale(running_older_than=self.running_timeout, max_attempts=self.max_attempts)
        pending = list(dict.fromkeys(recovered + self.store.queued_older_than(self.requeue_after)))
        for job_id in pending:
            self._push_quietly(job_id)
        self.store.purge_finished(older_than=7 * 86400)
        return len(pending)

    def worker_loop(self, stop: threading.Event | None = None, *, sweep_every: float = 30.0) -> None:
        stop = stop or threading.Event()
        logger.info("background_worker_started kinds=%s", ",".join(sorted(self.handlers)))
        next_sweep = 0.0
        while not stop.is_set():
            try:
                if time.monotonic() >= next_sweep:
                    self.sweep()
                    next_sweep = time.monotonic() + sweep_every
                job_id = self.queue.pop(timeout_seconds=2)
                if job_id:
                    self.run_job(job_id)
            except Exception as exc:  # noqa: BLE001 - el loop no muere por un error de Redis o de la base
                logger.warning("background_worker_loop_error detail=%s", exc)
                stop.wait(2)

    def start_embedded_worker(self) -> bool:
        if not self.durable:
            return False
        with self._lock:
            if self._worker_started:
                return False
            threading.Thread(target=self.worker_loop, name="background-worker", daemon=True).start()
            self._worker_started = True
        return True


def build_background_jobs_from_env(db_path: str | Path) -> BackgroundJobs:
    configured = os.getenv("BACKGROUND_JOBS_BACKEND", "auto").strip().lower() or "auto"
    redis_url = os.getenv("BACKGROUND_JOBS_REDIS_URL", "").strip() or os.getenv("REDIS_URL", "").strip()
    if configured == "auto":
        configured = "redis" if redis_url else "thread"
    max_threads = _env_int("BACKGROUND_JOBS_THREADS", 4)
    if configured == "inline":
        return BackgroundJobs("inline")
    if configured == "redis":
        if not redis_url:
            logger.warning("BACKGROUND_JOBS_BACKEND=redis sin REDIS_URL; se usan hilos en proceso")
            return BackgroundJobs("thread", max_threads=max_threads)
        try:
            queue = RedisJobQueue(redis_url, key=os.getenv("BACKGROUND_JOBS_QUEUE_KEY", "background_jobs").strip() or "background_jobs")
            queue.client.ping()
        except Exception as exc:  # noqa: BLE001
            logger.warning("background_jobs_redis_unavailable detail=%s; se usan hilos en proceso", exc)
            return BackgroundJobs("thread", max_threads=max_threads)
        return BackgroundJobs(
            "durable",
            store=BackgroundJobStore(db_path),
            queue=queue,
            max_attempts=_env_int("BACKGROUND_JOB_MAX_ATTEMPTS", 3),
            running_timeout=float(_env_int("BACKGROUND_JOB_RUNNING_TIMEOUT_SECONDS", 900)),
        )
    return BackgroundJobs("thread", max_threads=max_threads)


def embedded_background_worker_enabled() -> bool:
    return os.getenv("BACKGROUND_WORKER_EMBEDDED", "true").strip().lower() in _TRUE
