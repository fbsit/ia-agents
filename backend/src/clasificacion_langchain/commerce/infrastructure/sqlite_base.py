"""Base SQLite comun de la infraestructura de comercio (tablas creadas al iniciar)."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from clasificacion_langchain.persistence import dbapi


class SqliteBase:
    SCHEMA = ""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(self.SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn
