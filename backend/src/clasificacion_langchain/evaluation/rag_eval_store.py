"""Persistencia SQLite de la evaluacion RAG (dataset por agente, corridas y resultados).

Tablas creadas de forma idempotente (CREATE TABLE IF NOT EXISTS), mismo patron que
SQLiteEvaluationJobStore. Conviven con la tabla evaluation_jobs existente.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4
from clasificacion_langchain.persistence import dbapi


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


RUN_AGGREGATE_COLUMNS = (
    "faithfulness",
    "answer_relevance",
    "context_precision",
    "context_recall",
)


class RagEvalStore:
    def __init__(self, db_path: str, interrupted_after_seconds: float = 0.0) -> None:
        # Al arrancar, las corridas `running` mas viejas que esto se cierran como interrumpidas. Con 0 (sin cola
        # durable) son todas: ningun otro proceso las va a terminar. Con cola durable, solo las abandonadas.
        self.db_path = db_path
        self.interrupted_after_seconds = max(0.0, float(interrupted_after_seconds))
        self._lock = threading.Lock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, check_same_thread=False, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rag_eval_cases (
                    case_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    reference_answer TEXT,
                    origin TEXT NOT NULL,
                    source_ref TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_rag_eval_cases_agent ON rag_eval_cases (company_id, agent_id, created_at)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rag_eval_runs (
                    run_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    finished_at TEXT,
                    top_k INTEGER NOT NULL,
                    judge_provider TEXT,
                    judge_model TEXT,
                    embedding_method TEXT,
                    rag_backend TEXT,
                    cases_total INTEGER NOT NULL DEFAULT 0,
                    cases_done INTEGER NOT NULL DEFAULT 0,
                    faithfulness REAL,
                    answer_relevance REAL,
                    context_precision REAL,
                    context_recall REAL,
                    recall_cases INTEGER NOT NULL DEFAULT 0,
                    avg_latency_ms REAL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    error TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_rag_eval_runs_agent ON rag_eval_runs (company_id, agent_id, created_at)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rag_eval_results (
                    run_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    case_id TEXT,
                    question TEXT NOT NULL,
                    reference_answer TEXT,
                    origin TEXT,
                    answer TEXT,
                    response_mode TEXT,
                    contexts_json TEXT,
                    metrics_json TEXT,
                    latency_ms INTEGER,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, position)
                )
                """
            )
            # Corridas que quedaron "running" por un reinicio del motor: se cierran como fallidas.
            conn.execute(
                """
                UPDATE rag_eval_runs
                SET status = 'failed', finished_at = ?, error = COALESCE(error, 'Interrumpida por reinicio del motor de IA')
                WHERE status = 'running' AND created_at <= ?
                """,
                (utc_now(), (datetime.now(UTC) - timedelta(seconds=self.interrupted_after_seconds)).isoformat()),
            )

    # ------------------------------------------------------------------ casos

    @staticmethod
    def _case_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "case_id": row["case_id"],
            "question": row["question"],
            "reference_answer": row["reference_answer"] or None,
            "origin": row["origin"],
            "source_ref": row["source_ref"] or None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_cases(self, company_id: str, agent_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rag_eval_cases WHERE company_id = ? AND agent_id = ? ORDER BY created_at, rowid",
                (company_id, agent_id),
            ).fetchall()
        return [self._case_row(row) for row in rows]

    def get_case(self, company_id: str, agent_id: str, case_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM rag_eval_cases WHERE company_id = ? AND agent_id = ? AND case_id = ?",
                (company_id, agent_id, case_id),
            ).fetchone()
        return self._case_row(row) if row else None

    def create_case(
        self,
        company_id: str,
        agent_id: str,
        question: str,
        reference_answer: str | None,
        origin: str,
        source_ref: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        case_id = uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rag_eval_cases
                (case_id, company_id, agent_id, question, reference_answer, origin, source_ref, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (case_id, company_id, agent_id, question, reference_answer or None, origin, source_ref, now, now),
            )
        return self.get_case(company_id, agent_id, case_id) or {}

    def update_case(
        self,
        company_id: str,
        agent_id: str,
        case_id: str,
        question: str,
        reference_answer: str | None,
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE rag_eval_cases SET question = ?, reference_answer = ?, updated_at = ?
                WHERE company_id = ? AND agent_id = ? AND case_id = ?
                """,
                (question, reference_answer or None, utc_now(), company_id, agent_id, case_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_case(company_id, agent_id, case_id)

    def delete_case(self, company_id: str, agent_id: str, case_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM rag_eval_cases WHERE company_id = ? AND agent_id = ? AND case_id = ?",
                (company_id, agent_id, case_id),
            )
            return cur.rowcount > 0

    # ---------------------------------------------------------------- corridas

    @staticmethod
    def _run_row(row: sqlite3.Row) -> dict[str, Any]:
        payload = {key: row[key] for key in row.keys()}
        payload["aggregates"] = {key: payload.pop(key) for key in RUN_AGGREGATE_COLUMNS}
        return payload

    def create_run(
        self,
        company_id: str,
        agent_id: str,
        top_k: int,
        cases_total: int,
        judge_provider: str,
        judge_model: str,
        embedding_method: str,
        rag_backend: str | None,
    ) -> dict[str, Any]:
        run_id = f"rev-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:6]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rag_eval_runs
                (run_id, company_id, agent_id, status, created_at, top_k, judge_provider, judge_model,
                 embedding_method, rag_backend, cases_total)
                VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, company_id, agent_id, utc_now(), top_k, judge_provider, judge_model, embedding_method, rag_backend, cases_total),
            )
        return self.get_run(company_id, agent_id, run_id) or {}

    def add_result(self, run_id: str, position: int, result: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO rag_eval_results
                (run_id, position, case_id, question, reference_answer, origin, answer, response_mode,
                 contexts_json, metrics_json, latency_ms, error, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    position,
                    result.get("case_id"),
                    result.get("question") or "",
                    result.get("reference_answer"),
                    result.get("origin"),
                    result.get("answer"),
                    result.get("response_mode"),
                    json.dumps(result.get("contexts") or [], ensure_ascii=False),
                    json.dumps(result.get("metrics") or {}, ensure_ascii=False),
                    result.get("latency_ms"),
                    result.get("error"),
                    utc_now(),
                ),
            )
            conn.execute(
                "UPDATE rag_eval_runs SET cases_done = (SELECT COUNT(*) FROM rag_eval_results WHERE run_id = ?) WHERE run_id = ?",
                (run_id, run_id),
            )

    def finish_run(self, run_id: str, status: str, fields: dict[str, Any]) -> None:
        allowed = set(RUN_AGGREGATE_COLUMNS) | {
            "recall_cases",
            "avg_latency_ms",
            "prompt_tokens",
            "completion_tokens",
            "error",
        }
        clean = {key: value for key, value in fields.items() if key in allowed}
        assignments = ", ".join(f"{key} = ?" for key in clean)
        sql = "UPDATE rag_eval_runs SET status = ?, finished_at = ?" + (f", {assignments}" if assignments else "") + " WHERE run_id = ?"
        with self._lock, self._connect() as conn:
            conn.execute(sql, (status, utc_now(), *clean.values(), run_id))

    def has_running(self, company_id: str, agent_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM rag_eval_runs WHERE company_id = ? AND agent_id = ? AND status = 'running' LIMIT 1",
                (company_id, agent_id),
            ).fetchone()
        return row is not None

    def get_run(self, company_id: str, agent_id: str, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM rag_eval_runs WHERE company_id = ? AND agent_id = ? AND run_id = ?",
                (company_id, agent_id, run_id),
            ).fetchone()
        return self._run_row(row) if row else None

    def list_runs(self, company_id: str, agent_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM rag_eval_runs WHERE company_id = ? AND agent_id = ?
                ORDER BY created_at DESC LIMIT ?
                """,
                (company_id, agent_id, max(1, min(limit, 200))),
            ).fetchall()
        return [self._run_row(row) for row in rows]

    def list_results(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rag_eval_results WHERE run_id = ? ORDER BY position",
                (run_id,),
            ).fetchall()
        output = []
        for row in rows:
            output.append(
                {
                    "position": row["position"],
                    "case_id": row["case_id"],
                    "question": row["question"],
                    "reference_answer": row["reference_answer"],
                    "origin": row["origin"],
                    "answer": row["answer"],
                    "response_mode": row["response_mode"],
                    "contexts": json.loads(row["contexts_json"] or "[]"),
                    "metrics": json.loads(row["metrics_json"] or "{}"),
                    "latency_ms": row["latency_ms"],
                    "error": row["error"],
                }
            )
        return output
