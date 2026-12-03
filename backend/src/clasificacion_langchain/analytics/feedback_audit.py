from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from clasificacion_langchain.persistence import dbapi


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentFeedbackRecord:
    company_id: str
    agent_id: str
    rating: str
    question: str
    answer: str
    sources: list[str]
    comment: str | None = None
    expected_answer: str | None = None
    session_id: str | None = None
    source_channel: str | None = None


@dataclass(frozen=True)
class AgentFeedbackSummary:
    company_id: str
    agent_id: str
    feedback_total: int
    thumbs_up: int
    thumbs_down: int
    positive_rate: float
    with_comment: int
    with_expected_answer: int


class InMemoryAgentFeedbackStore:
    def __init__(self, max_rows: int = 5000) -> None:
        self._rows: list[tuple[datetime, AgentFeedbackRecord]] = []
        self._max_rows = max(100, max_rows)

    def record(self, record: AgentFeedbackRecord) -> None:
        self._rows.append((datetime.now(UTC), record))
        overflow = len(self._rows) - self._max_rows
        if overflow > 0:
            del self._rows[:overflow]

    def summary(
        self,
        company_id: str,
        agent_id: str,
        since_days: int = 30,
    ) -> AgentFeedbackSummary:
        cutoff = datetime.now(UTC) - timedelta(days=max(1, since_days))
        selected = [
            row
            for created_at, row in self._rows
            if created_at >= cutoff and row.company_id == company_id and row.agent_id == agent_id
        ]

        total = len(selected)
        thumbs_up = len([row for row in selected if row.rating == "up"])
        thumbs_down = len([row for row in selected if row.rating == "down"])
        with_comment = len([row for row in selected if (row.comment or "").strip()])
        with_expected_answer = len([row for row in selected if (row.expected_answer or "").strip()])
        positive_rate = round(thumbs_up / max(total, 1), 6)

        return AgentFeedbackSummary(
            company_id=company_id,
            agent_id=agent_id,
            feedback_total=total,
            thumbs_up=thumbs_up,
            thumbs_down=thumbs_down,
            positive_rate=positive_rate,
            with_comment=with_comment,
            with_expected_answer=with_expected_answer,
        )


class SqliteAgentFeedbackStore:
    """Feedback persistente (tabla agent_feedback en SQLITE_DB_PATH): sobrevive a reinicios."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    rating TEXT NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    sources_json TEXT NOT NULL,
                    comment TEXT,
                    expected_answer TEXT,
                    session_id TEXT,
                    source_channel TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_agent_feedback_agent_created ON agent_feedback (company_id, agent_id, created_at)"
            )

    def _connect(self) -> sqlite3.Connection:
        return dbapi.connect(self.db_path, timeout=30)

    def record(self, record: AgentFeedbackRecord) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_feedback (
                    created_at, company_id, agent_id, rating, question, answer, sources_json,
                    comment, expected_answer, session_id, source_channel
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    datetime.now(UTC).isoformat(timespec="microseconds"),
                    record.company_id,
                    record.agent_id,
                    record.rating,
                    record.question,
                    record.answer,
                    json.dumps(list(record.sources or []), ensure_ascii=False),
                    record.comment,
                    record.expected_answer,
                    record.session_id,
                    record.source_channel,
                ),
            )

    def summary(self, company_id: str, agent_id: str, since_days: int = 30) -> AgentFeedbackSummary:
        cutoff = (datetime.now(UTC) - timedelta(days=max(1, since_days))).isoformat(timespec="microseconds")
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*),
                    SUM(CASE WHEN rating = 'up' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN rating = 'down' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN TRIM(COALESCE(comment, '')) <> '' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN TRIM(COALESCE(expected_answer, '')) <> '' THEN 1 ELSE 0 END)
                FROM agent_feedback
                WHERE company_id = ? AND agent_id = ? AND created_at >= ?
                """,
                (company_id, agent_id, cutoff),
            ).fetchone()
        total = int(row[0] or 0)
        thumbs_up = int(row[1] or 0)
        return AgentFeedbackSummary(
            company_id=company_id,
            agent_id=agent_id,
            feedback_total=total,
            thumbs_up=thumbs_up,
            thumbs_down=int(row[2] or 0),
            positive_rate=round(thumbs_up / max(total, 1), 6),
            with_comment=int(row[3] or 0),
            with_expected_answer=int(row[4] or 0),
        )


class AgentFeedbackService:
    def __init__(self, store: "InMemoryAgentFeedbackStore | SqliteAgentFeedbackStore | None") -> None:
        self.store = store

    def enabled(self) -> bool:
        return self.store is not None

    def record(self, record: AgentFeedbackRecord) -> None:
        if self.store is None:
            return
        self.store.record(record)

    def summary(
        self,
        company_id: str,
        agent_id: str,
        since_days: int = 30,
    ) -> AgentFeedbackSummary:
        if self.store is None:
            return AgentFeedbackSummary(
                company_id=company_id,
                agent_id=agent_id,
                feedback_total=0,
                thumbs_up=0,
                thumbs_down=0,
                positive_rate=0.0,
                with_comment=0,
                with_expected_answer=0,
            )
        return self.store.summary(company_id=company_id, agent_id=agent_id, since_days=since_days)


def build_agent_feedback_service_from_env() -> AgentFeedbackService:
    # "auto" (por defecto): SQLite en SQLITE_DB_PATH salvo que la persistencia
    # sea "memory". "memory" sigue disponible solo para pruebas.
    backend = os.getenv("AGENT_FEEDBACK_BACKEND", "auto").strip().lower()

    if backend in {"none", "off", "disabled"}:
        return AgentFeedbackService(store=None)

    if backend in {"", "auto"}:
        from clasificacion_langchain.runtime.builders import persistence_backend

        backend = "memory" if persistence_backend() == "memory" else "sqlite"

    if backend == "sqlite":
        from clasificacion_langchain.runtime.builders import sqlite_db_path

        path = os.getenv("AGENT_FEEDBACK_SQLITE_PATH", "").strip() or sqlite_db_path()
        try:
            return AgentFeedbackService(store=SqliteAgentFeedbackStore(path))
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent_feedback_sqlite_init_failed detail=%s (se usa memoria)", exc)
            return AgentFeedbackService(store=InMemoryAgentFeedbackStore())

    if backend == "memory":
        max_rows_raw = os.getenv("AGENT_FEEDBACK_MAX_ROWS", "5000").strip()
        try:
            max_rows = int(max_rows_raw)
        except ValueError:
            max_rows = 5000
        return AgentFeedbackService(store=InMemoryAgentFeedbackStore(max_rows=max_rows))

    logger.warning("agent_feedback_disabled reason=unknown_backend backend=%s", backend)
    return AgentFeedbackService(store=None)
