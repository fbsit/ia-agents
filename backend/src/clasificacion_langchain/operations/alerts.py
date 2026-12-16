"""Senales operativas y alertas: enterarse de una falla antes que el cliente.

Eventos (`ops_events`, sobre dbapi, compartidos entre motor y worker):

- `http_5xx`: cualquier respuesta 5xx del motor (middleware ASGI `Http5xxRecorder`).
- `llm_fallback`: el LLM remoto fallo y se respondio en modo extractivo (`rag/pipeline.py`).
- `index_fallback`: un reindexado dense/hybrid cayo a TF-IDF en modo `auto`.
- `prompt_injection_suspected`: contenido externo (documento, correo, resultado de herramienta) con instrucciones
  escondidas (`agents/injection.py`).
- `whatsapp_send_failed`: una respuesta de WhatsApp fallo definitivamente; y la tasa de entrega de la bandeja de
  salida (`whatsapp_outbox`) en ALERT_WHATSAPP_WINDOW_SECONDS (24 h) bajo ALERT_WHATSAPP_DELIVERY_MIN (0.99).
- `backup_ok` / `backup_failed`: los escribe el servicio `backup` (deploy/backup_offsite.py). Un fallo avisa; con
  ALERT_BACKUP_EXPECTED (el compose lo llena con BACKUP_S3_BUCKET) tambien avisa si pasan ALERT_BACKUP_MAX_AGE_HOURS
  (26) sin un respaldo exitoso.
- `budget_warning` / `budget_limit`: un agente llego al aviso o al tope de gasto del mes (`usage/budget.py`, una vez
  por estado y mes). Cada uno se publica una sola vez (la regla lleva el detalle, asi un agente no tapa a otro).

Ademas se leen la cola (`background_jobs`: fallidos y atascados) y la telemetria de turnos (`chat_turn_telemetry`).
`alert_loop` (corre en el worker) evalua las reglas cada `ALERT_CHECK_SECONDS`, escribe `ops_alert ...` en el log y,
si hay `ALERT_WEBHOOK_URL`, publica el aviso (JSON `{"text": ...}`, compatible con webhooks entrantes de Slack,
Google Chat y Discord via `/slack`). Cada regla tiene enfriamiento (`ALERT_COOLDOWN_SECONDS`) para no repetir.

Umbrales por ventana (`ALERT_WINDOW_SECONDS`, default 900 s):
    ALERT_5XX_MAX=5  ALERT_JOBS_FAILED_MAX=0  ALERT_QUEUE_STUCK_MAX=20
    ALERT_FALLBACK_RATE_MAX=0.3  ALERT_CHAT_ERROR_RATE_MAX=0.1  ALERT_MIN_TURNS=20
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib import request as urllib_request

from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

_STORE: "OpsEventStore | None" = None


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default


class OpsEventStore:
    def __init__(self, db_path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ops_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    detail TEXT,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ops_events_kind_created ON ops_events (kind, created_at)")

    def _connect(self):
        conn = dbapi.connect(self.db_path, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def record(self, kind: str, detail: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO ops_events (kind, detail, created_at) VALUES (?, ?, ?)",
                         (kind, (detail or "")[:300] or None, self.clock()))

    def count_since(self, kind: str, since: float) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS total FROM ops_events WHERE kind = ? AND created_at >= ?", (kind, since)).fetchone()
        return int(row["total"] or 0)

    def last_details(self, kind: str, since: float, limit: int = 3) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT detail FROM ops_events WHERE kind = ? AND created_at >= ? AND detail IS NOT NULL ORDER BY created_at DESC LIMIT ?",
                (kind, since, limit),
            ).fetchall()
        return [str(row["detail"]) for row in rows]

    def list_since(self, kind: str, since: float, limit: int = 20) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT detail FROM ops_events WHERE kind = ? AND created_at >= ? ORDER BY created_at LIMIT ?", (kind, since, limit)
            ).fetchall()
        return [str(row["detail"] or "") for row in rows]

    def last_time(self, kind: str) -> float | None:
        with self._connect() as conn:
            row = conn.execute("SELECT MAX(created_at) AS last FROM ops_events WHERE kind = ?", (kind,)).fetchone()
        return float(row["last"]) if row is not None and row["last"] is not None else None

    def purge(self, older_than: float) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM ops_events WHERE created_at < ?", (self.clock() - older_than,)).rowcount


def configure(store: OpsEventStore | None) -> None:
    global _STORE
    _STORE = store


def record_event(kind: str, detail: str | None = None) -> None:
    """Registra un evento operativo. Nunca rompe el request que lo produce."""
    store = _STORE
    if store is None:
        return
    try:
        store.record(kind, detail)
    except Exception as exc:  # noqa: BLE001
        logger.warning("ops_event_record_failed kind=%s detail=%s", kind, exc)


class Http5xxRecorder:
    """Middleware ASGI puro (no rompe streaming/SSE): registra cada respuesta 5xx o excepcion no manejada."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        status_holder: dict[str, int] = {}

        async def send_wrapper(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                status_holder["status"] = int(message.get("status") or 0)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            self._record(scope, 500)
            raise
        status = status_holder.get("status", 0)
        if status >= 500:
            self._record(scope, status)

    @staticmethod
    def _record(scope: dict[str, Any], status: int) -> None:
        route = scope.get("route")
        path = getattr(route, "path", None) or scope.get("path") or ""
        record_event("http_5xx", f"{status} {scope.get('method', '')} {path}")


# ------------------------------------------------------------------- reglas


@dataclass(slots=True)
class Thresholds:
    window_seconds: float = 900.0
    http_5xx_max: float = 5
    jobs_failed_max: float = 0
    queue_stuck_max: float = 20
    queue_stuck_after_seconds: float = 300.0
    fallback_rate_max: float = 0.3
    chat_error_rate_max: float = 0.1
    min_turns: float = 20

    @classmethod
    def from_env(cls) -> "Thresholds":
        return cls(
            window_seconds=_env_float("ALERT_WINDOW_SECONDS", 900.0),
            http_5xx_max=_env_float("ALERT_5XX_MAX", 5),
            jobs_failed_max=_env_float("ALERT_JOBS_FAILED_MAX", 0),
            queue_stuck_max=_env_float("ALERT_QUEUE_STUCK_MAX", 20),
            fallback_rate_max=_env_float("ALERT_FALLBACK_RATE_MAX", 0.3),
            chat_error_rate_max=_env_float("ALERT_CHAT_ERROR_RATE_MAX", 0.1),
            min_turns=_env_float("ALERT_MIN_TURNS", 20),
        )


def _scalar(db_path: str | Path, sql: str, params: tuple[Any, ...]) -> int:
    # Conexion propia por consulta: en Postgres una tabla inexistente aborta la transaccion entera.
    try:
        with dbapi.connect(str(db_path), timeout=15, check_same_thread=False) as conn:
            row = conn.execute(sql, params).fetchone()
    except Exception:  # noqa: BLE001 - la tabla puede no existir todavia (servicio sin uso)
        return 0
    return int(row[0] or 0) if row is not None else 0


def collect_signals(db_path: str | Path, thresholds: Thresholds, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    since = now - thresholds.window_seconds
    since_ms = int(since * 1000)
    events = OpsEventStore(db_path, clock=lambda: now)
    return {
        "window_seconds": thresholds.window_seconds,
        "http_5xx": events.count_since("http_5xx", since),
        "http_5xx_examples": events.last_details("http_5xx", since),
        "llm_fallbacks": events.count_since("llm_fallback", since),
        "index_fallbacks": events.count_since("index_fallback", since),
        "jobs_failed": _scalar(db_path, "SELECT COUNT(*) FROM background_jobs WHERE status = 'failed' AND updated_at >= ?", (since,)),
        "queue_stuck": _scalar(db_path, "SELECT COUNT(*) FROM background_jobs WHERE status = 'queued' AND updated_at < ?",
                               (now - thresholds.queue_stuck_after_seconds,)),
        "turns": _scalar(db_path, "SELECT COUNT(*) FROM chat_turn_telemetry WHERE created_at_ms >= ?", (since_ms,)),
        "turn_errors": _scalar(db_path, "SELECT COUNT(*) FROM chat_turn_telemetry WHERE created_at_ms >= ? AND error = 1", (since_ms,)),
        "backup_failed": events.last_details("backup_failed", since),
        "backup_last_ok": events.last_time("backup_ok"),
        "now": now,
        "whatsapp_failed": events.count_since("whatsapp_send_failed", since),
        "whatsapp_delivery": _whatsapp_delivery(db_path, now),
        "prompt_injections": events.count_since("prompt_injection_suspected", since),
        "prompt_injection_examples": events.last_details("prompt_injection_suspected", since),
        "budget_warnings": events.list_since("budget_warning", since),
        "budget_limits": events.list_since("budget_limit", since),
    }


def _whatsapp_delivery(db_path: str | Path, now: float) -> dict[str, Any] | None:
    window = _env_float("ALERT_WHATSAPP_WINDOW_SECONDS", 86400.0)
    try:
        from clasificacion_langchain.channels.whatsapp_delivery import WhatsAppOutboxStore, delivery_stats

        return delivery_stats(WhatsAppOutboxStore(db_path, clock=lambda: now).counts(None, now - window))
    except Exception:  # noqa: BLE001 - sin tabla todavia
        return None


def evaluate(signals: dict[str, Any], thresholds: Thresholds) -> dict[str, str]:
    """Reglas que se cumplen -> mensaje en espanol. La clave es la regla (para el enfriamiento)."""
    minutes = int(thresholds.window_seconds // 60)
    alerts: dict[str, str] = {}
    if signals["http_5xx"] > thresholds.http_5xx_max:
        examples = "; ".join(signals.get("http_5xx_examples") or [])
        alerts["http_5xx"] = f"{signals['http_5xx']} respuestas 5xx del motor en {minutes} min" + (f" (ej.: {examples})" if examples else "")
    if signals["jobs_failed"] > thresholds.jobs_failed_max:
        alerts["jobs_failed"] = f"{signals['jobs_failed']} trabajos de la cola fallaron definitivamente en {minutes} min"
    if signals["queue_stuck"] > thresholds.queue_stuck_max:
        alerts["queue_stuck"] = f"{signals['queue_stuck']} trabajos esperan en la cola hace mas de 5 min: revisa el worker"
    turns = signals["turns"]
    if turns >= thresholds.min_turns:
        fallback_rate = signals["llm_fallbacks"] / turns
        if fallback_rate > thresholds.fallback_rate_max:
            alerts["llm_fallback"] = f"El {fallback_rate:.0%} de los turnos cayo a respuesta extractiva (LLM no disponible) en {minutes} min"
        error_rate = signals["turn_errors"] / turns
        if error_rate > thresholds.chat_error_rate_max:
            alerts["chat_errors"] = f"El {error_rate:.0%} de los turnos de chat termino con error en {minutes} min"
    if signals.get("backup_failed"):
        alerts["backup_failed"] = "El respaldo diario fallo: " + signals["backup_failed"][0]
    if os.getenv("ALERT_BACKUP_EXPECTED", "").strip():
        max_age = _env_float("ALERT_BACKUP_MAX_AGE_HOURS", 26.0) * 3600
        last_ok = signals.get("backup_last_ok")
        if last_ok is None or float(signals.get("now") or time.time()) - last_ok > max_age:
            alerts["backup_missing"] = ("No hay respaldo exitoso en las ultimas " f"{int(max_age // 3600)} h"
                                        + ("" if last_ok is None else f" (el ultimo fue hace {int((float(signals.get('now') or time.time()) - last_ok) // 3600)} h)")
                                        + ": revisa el servicio backup")
    if signals.get("whatsapp_failed", 0) > 0:
        alerts["whatsapp_failed"] = f"{signals['whatsapp_failed']} respuesta(s) de WhatsApp no se pudieron entregar en {minutes} min"
    delivery = signals.get("whatsapp_delivery") or {}
    settled = int(delivery.get("delivered") or 0) + int(delivery.get("failed") or 0) + int(delivery.get("unacknowledged") or 0)
    rate = delivery.get("delivery_rate")
    if rate is not None and settled >= _env_float("ALERT_WHATSAPP_MIN_MESSAGES", 20) and rate < _env_float("ALERT_WHATSAPP_DELIVERY_MIN", 0.99):
        alerts["whatsapp_delivery"] = (f"Entrega de WhatsApp en {rate:.1%} (objetivo 99%): {delivery.get('failed', 0)} fallidos y "
                                       f"{delivery.get('unacknowledged', 0)} sin acuse de Meta de {settled} mensajes")
    if signals.get("prompt_injections", 0) > 0:
        examples = "; ".join(signals.get("prompt_injection_examples") or [])
        alerts["prompt_injection"] = (f"{signals['prompt_injections']} contenido(s) con instrucciones escondidas leidos por agentes en {minutes} min"
                                      + (f" (ej.: {examples})" if examples else "") + ". Las acciones que siguieron piden confirmacion con boton.")
    for detail in signals.get("budget_warnings") or []:
        alerts[f"budget_warning:{detail}"] = f"Aviso de tope de gasto: {detail}"
    for detail in signals.get("budget_limits") or []:
        alerts[f"budget_limit:{detail}"] = f"Tope de gasto alcanzado, el agente quedo limitado: {detail}"
    if signals["index_fallbacks"] > 0:
        alerts["index_fallback"] = f"{signals['index_fallbacks']} reindexado(s) cayeron a TF-IDF por falla de embeddings en {minutes} min"
    return alerts


class AlertNotifier:
    def __init__(self, webhook_url: str | None, cooldown_seconds: float = 3600.0,
                 post: Callable[[str, dict[str, Any]], None] | None = None, clock: Callable[[], float] = time.time) -> None:
        self.webhook_url = (webhook_url or "").strip() or None
        self.cooldown_seconds = cooldown_seconds
        self.post = post or _post_json
        self.clock = clock
        self._last: dict[str, float] = {}

    def notify(self, alerts: dict[str, str]) -> list[str]:
        sent: list[str] = []
        now = self.clock()
        for rule, message in alerts.items():
            if now - self._last.get(rule, -1e18) < self.cooldown_seconds:
                continue
            self._last[rule] = now
            logger.warning("ops_alert rule=%s message=%s", rule, message)
            if self.webhook_url:
                try:
                    self.post(self.webhook_url, {"text": f":rotating_light: Agentes IA — {message}"})
                except Exception as exc:  # noqa: BLE001
                    logger.warning("ops_alert_webhook_failed rule=%s detail=%s", rule, exc)
            sent.append(rule)
        return sent


def _post_json(url: str, payload: dict[str, Any]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib_request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib_request.urlopen(req, timeout=10) as response:  # noqa: S310 - URL configurada por el operador
        response.read()


def alert_loop(db_path: str | Path, stop: threading.Event | None = None) -> None:
    stop = stop or threading.Event()
    thresholds = Thresholds.from_env()
    notifier = AlertNotifier(os.getenv("ALERT_WEBHOOK_URL"), cooldown_seconds=_env_float("ALERT_COOLDOWN_SECONDS", 3600.0))
    every = max(30.0, _env_float("ALERT_CHECK_SECONDS", 300.0))
    events = OpsEventStore(db_path)
    logger.info("ops_alerts_started every=%ss webhook=%s", int(every), bool(notifier.webhook_url))
    while not stop.wait(every):
        try:
            notifier.notify(evaluate(collect_signals(db_path, thresholds), thresholds))
            events.purge(older_than=14 * 86400)
        except Exception as exc:  # noqa: BLE001 - el loop de alertas no muere
            logger.warning("ops_alerts_cycle_failed detail=%s", exc)
