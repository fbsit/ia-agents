"""Artefactos generados por skills (p. ej. el HTML de un diagrama).

Metadatos en SQLite (tabla `skill_artifacts`) y contenido en disco local o en el bucket S3 que ya
usan los documentos (`DOC_STORAGE_BACKEND=s3`, prefijo `<S3_PREFIX>/skill-artifacts/`): en Railway el
disco es efimero. El `artifact_id` (128 bits aleatorios) es el capability token del link publico.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from clasificacion_langchain.persistence import dbapi

ARTIFACT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
STATUSES = {"pending", "ready", "failed"}


class ArtifactContentStore(Protocol):
    backend: str

    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def get(self, key: str) -> bytes | None: ...


class LocalArtifactContentStore:
    backend = "local"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("Clave de artefacto invalida")
        return path

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, key: str) -> bytes | None:
        path = self._path(key)
        return path.read_bytes() if path.is_file() else None


class S3ArtifactContentStore:
    """Reutiliza el cliente/bucket de S3DocumentStorage (misma configuracion RUSTFS_*/S3_*)."""

    backend = "s3"

    def __init__(self, s3_storage: Any) -> None:
        self.client = s3_storage.client
        self.bucket = s3_storage.bucket
        self.prefix = f"{s3_storage.prefix}/skill-artifacts"

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=f"{self.prefix}/{key}", Body=data, ContentType=content_type)

    def get(self, key: str) -> bytes | None:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=f"{self.prefix}/{key}")
        except Exception:  # noqa: BLE001 - NoSuchKey u otro error del proveedor: se trata como ausente
            return None
        return response["Body"].read()


@dataclass(slots=True)
class ArtifactRecord:
    artifact_id: str
    company_id: str
    org_id: str
    agent_id: str
    session_id: str
    skill_key: str
    skill_version: str
    title: str
    status: str
    error: str | None
    content_type: str
    storage: str
    storage_key: str | None
    size_bytes: int
    model: str | None
    created_at: float
    updated_at: float
    quality_json: str | None = None

    @property
    def quality(self) -> dict[str, Any]:
        try:
            return json.loads(self.quality_json) if self.quality_json else {}
        except ValueError:
            return {}

    def public(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id, "skill_key": self.skill_key, "skill_version": self.skill_version, "title": self.title,
            "status": self.status, "error": self.error, "size_bytes": self.size_bytes, "model": self.model, "quality": self.quality,
            "created_at": self.created_at, "updated_at": self.updated_at,
        }


_COLUMNS = ("artifact_id", "company_id", "org_id", "agent_id", "session_id", "skill_key", "skill_version", "title", "status", "error",
            "content_type", "storage", "storage_key", "size_bytes", "model", "created_at", "updated_at", "quality_json")


class SkillArtifactStore:
    def __init__(self, db_path: str | Path, content: ArtifactContentStore) -> None:
        self.db_path = str(db_path)
        self.content = content
        self._lock = threading.Lock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS skill_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    skill_key TEXT NOT NULL,
                    skill_version TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT,
                    content_type TEXT NOT NULL,
                    storage TEXT NOT NULL,
                    storage_key TEXT,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    model TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    quality_json TEXT
                )
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(skill_artifacts)")}
            if "quality_json" not in columns:  # tablas creadas antes de la fase 24.2
                conn.execute("ALTER TABLE skill_artifacts ADD COLUMN quality_json TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_skill_artifacts_agent ON skill_artifacts (company_id, agent_id, created_at)")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row(row: sqlite3.Row | None) -> ArtifactRecord | None:
        return ArtifactRecord(**{key: row[key] for key in _COLUMNS}) if row is not None else None

    def create_pending(self, *, company_id: str, org_id: str, agent_id: str, session_id: str, skill_key: str, skill_version: str,
                       title: str, content_type: str) -> ArtifactRecord:
        now = time.time()
        record = ArtifactRecord(
            artifact_id=uuid.uuid4().hex, company_id=company_id, org_id=org_id, agent_id=agent_id, session_id=session_id,
            skill_key=skill_key, skill_version=skill_version, title=title[:120], status="pending", error=None,
            content_type=content_type, storage=self.content.backend, storage_key=None, size_bytes=0, model=None,
            created_at=now, updated_at=now,
        )
        with self._lock, self._connect() as conn:
            conn.execute(f"INSERT INTO skill_artifacts ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' for _ in _COLUMNS)})",
                         tuple(getattr(record, key) for key in _COLUMNS))
        return record

    def complete(self, artifact_id: str, data: bytes, *, model: str | None, quality: dict[str, Any] | None = None) -> None:
        record = self.get(artifact_id)
        if record is None:
            return
        key = f"{record.company_id}/{artifact_id}.html"
        self.content.put(key, data, record.content_type)
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE skill_artifacts SET status='ready', error=NULL, storage_key=?, size_bytes=?, model=?, quality_json=?, updated_at=? "
                "WHERE artifact_id=?",
                (key, len(data), model, json.dumps(quality, ensure_ascii=False) if quality else None, time.time(), artifact_id),
            )

    def fail(self, artifact_id: str, error: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE skill_artifacts SET status='failed', error=?, updated_at=? WHERE artifact_id=?",
                         (error[:500], time.time(), artifact_id))

    def get(self, artifact_id: str) -> ArtifactRecord | None:
        if not ARTIFACT_ID_RE.match(artifact_id or ""):
            return None
        with self._connect() as conn:
            return self._row(conn.execute("SELECT * FROM skill_artifacts WHERE artifact_id=?", (artifact_id,)).fetchone())

    def read_content(self, record: ArtifactRecord) -> bytes | None:
        return self.content.get(record.storage_key) if record.storage_key else None

    def list_for_agent(self, company_id: str, agent_id: str, limit: int = 50) -> list[ArtifactRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM skill_artifacts WHERE company_id=? AND agent_id=? ORDER BY created_at DESC LIMIT ?",
                (company_id, agent_id, max(1, min(limit, 200))),
            ).fetchall()
        return [record for record in (self._row(row) for row in rows) if record is not None]

    def fail_stale_pending(self, older_than_seconds: float) -> int:
        """Al arrancar: lo que quedo 'pending' de un proceso anterior ya no se va a completar."""
        cutoff = time.time() - older_than_seconds
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "UPDATE skill_artifacts SET status='failed', error='Generacion interrumpida (reinicio del motor)', updated_at=? "
                "WHERE status='pending' AND updated_at < ?",
                (time.time(), cutoff),
            )
            return cursor.rowcount
