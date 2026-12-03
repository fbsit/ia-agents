"""Configuracion del canal de voz por agente (tabla `agent_voice_settings`)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .providers import DEFAULT_VOICE, EDGE_VOICE_IDS
from clasificacion_langchain.persistence import dbapi

# Rol con el que el agente responde por voz. La voz cambia la FORMA (breve, hablada); el rol, el QUE.
VOICE_ROLES = {"web_support_seller": "Soporte y venta", "personal_assistant": "Asistente personal", "whatsapp_seller": "Vendedor conversacional"}
DEFAULT_ROLE = "web_support_seller"
RATE_LIMITS = (-30, 30)
SPOKEN_LIMITS = (200, 1500)

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "role": DEFAULT_ROLE,
    "voice": DEFAULT_VOICE,
    "rate": 0,
    "max_spoken_chars": 600,
    "greeting": "",
}


class VoiceConfigError(ValueError):
    pass


def clean_config(raw: dict[str, Any]) -> dict[str, Any]:
    config = {**DEFAULT_CONFIG, **{k: v for k, v in (raw or {}).items() if k in DEFAULT_CONFIG}}
    role = str(config["role"] or DEFAULT_ROLE)
    if role not in VOICE_ROLES:
        raise VoiceConfigError(f"Rol de voz no soportado: {role}")
    voice = str(config["voice"] or DEFAULT_VOICE)
    if voice not in EDGE_VOICE_IDS:
        raise VoiceConfigError(f"Voz no disponible: {voice}")
    try:
        rate = int(config["rate"])
        spoken = int(config["max_spoken_chars"])
    except (TypeError, ValueError) as exc:
        raise VoiceConfigError("Velocidad y largo hablado deben ser numeros") from exc
    greeting = str(config["greeting"] or "").strip()
    if len(greeting) > 300:
        raise VoiceConfigError("El saludo no puede superar 300 caracteres")
    return {
        "enabled": bool(config["enabled"]),
        "role": role,
        "voice": voice,
        "rate": max(RATE_LIMITS[0], min(RATE_LIMITS[1], rate)),
        "max_spoken_chars": max(SPOKEN_LIMITS[0], min(SPOKEN_LIMITS[1], spoken)),
        "greeting": greeting,
    }


class VoiceSettingsStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_voice_settings (
                    agent_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    updated_by TEXT,
                    updated_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, agent: Any) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_voice_settings WHERE agent_id = ?", (agent.agent_id,)).fetchone()
        if row is None or row["company_id"] != agent.company_id:
            return {**DEFAULT_CONFIG, "updated_at": None, "updated_by": None}
        try:
            config = clean_config(json.loads(row["config_json"]))
        except (ValueError, VoiceConfigError):
            config = dict(DEFAULT_CONFIG)
        return {**config, "updated_at": row["updated_at"], "updated_by": row["updated_by"]}

    def save(self, agent: Any, raw: dict[str, Any], user_id: str | None) -> dict[str, Any]:
        config = clean_config(raw)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_voice_settings (agent_id, company_id, org_id, config_json, updated_by, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET company_id = excluded.company_id, org_id = excluded.org_id,
                    config_json = excluded.config_json, updated_by = excluded.updated_by, updated_at = excluded.updated_at
                """,
                (agent.agent_id, agent.company_id, getattr(agent, "org_id", "") or "", json.dumps(config), user_id, time.time()),
            )
        return self.get(agent)
