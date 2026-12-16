"""Alertas operativas: eventos (5xx, fallbacks), senales de la cola y la telemetria, reglas y enfriamiento."""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from clasificacion_langchain.operations import alerts  # noqa: E402
from clasificacion_langchain.operations.alerts import (  # noqa: E402
    AlertNotifier,
    Http5xxRecorder,
    OpsEventStore,
    Thresholds,
    collect_signals,
    evaluate,
)
from clasificacion_langchain.operations.background_jobs import BackgroundJobStore  # noqa: E402


def _db() -> str:
    return str(Path(tempfile.mkdtemp()) / f"ops-{uuid4().hex}.db")


def test_middleware_records_5xx_and_unhandled_errors() -> None:
    db = _db()
    store = OpsEventStore(db)
    alerts.configure(store)
    try:
        app = FastAPI()
        app.add_middleware(Http5xxRecorder)

        @app.get("/ok")
        def ok() -> dict:
            return {"ok": True}

        @app.get("/agents/{agent_id}/caida")
        def caida(agent_id: str) -> dict:
            raise RuntimeError("boom")

        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/ok").status_code == 200
        assert client.get("/agents/ag_1/caida").status_code == 500
        since = time.time() - 60
        assert store.count_since("http_5xx", since) == 1
        assert store.last_details("http_5xx", since) == ["500 GET /agents/{agent_id}/caida"]  # ruta, no ids
    finally:
        alerts.configure(None)


def test_signals_and_rules() -> None:
    db = _db()
    now = time.time()
    events = OpsEventStore(db, clock=lambda: now)
    for _ in range(6):
        events.record("http_5xx", "502 POST /api/internal/ai/agents/{agent_id}/chat")
    for _ in range(10):
        events.record("llm_fallback", "gpt: timeout")
    jobs = BackgroundJobStore(db, clock=lambda: now)
    failed = jobs.create("memory_extract", "acme", "ag_1", {})
    jobs.fail(failed.job_id, "boom", retry=False)

    thresholds = Thresholds(min_turns=20)
    signals = collect_signals(db, thresholds, now=now)
    assert signals["http_5xx"] == 6 and signals["llm_fallbacks"] == 10 and signals["jobs_failed"] == 1
    assert signals["turns"] == 0  # sin tabla de telemetria: 0, no error

    rules = evaluate(signals, thresholds)
    assert set(rules) == {"http_5xx", "jobs_failed"}  # fallback sin turnos suficientes no alerta
    assert "6 respuestas 5xx" in rules["http_5xx"]

    signals.update(turns=25, turn_errors=5)
    rules = evaluate(signals, thresholds)
    assert "llm_fallback" in rules and "40%" in rules["llm_fallback"]
    assert "chat_errors" in rules and "20%" in rules["chat_errors"]


def test_notifier_cooldown_and_webhook() -> None:
    posted: list[tuple[str, dict]] = []
    clock = {"t": 1000.0}
    notifier = AlertNotifier("https://hooks.example/x", cooldown_seconds=600, post=lambda url, body: posted.append((url, body)),
                             clock=lambda: clock["t"])
    assert notifier.notify({"http_5xx": "6 respuestas 5xx"}) == ["http_5xx"]
    assert notifier.notify({"http_5xx": "7 respuestas 5xx"}) == []  # enfriamiento
    clock["t"] += 601
    assert notifier.notify({"http_5xx": "8 respuestas 5xx"}) == ["http_5xx"]
    assert len(posted) == 2 and "8 respuestas 5xx" in posted[1][1]["text"]

    silent = AlertNotifier(None, post=lambda url, body: (_ for _ in ()).throw(AssertionError("no debe postear")))
    assert silent.notify({"jobs_failed": "x"}) == ["jobs_failed"]  # solo log


def test_record_event_without_store_is_noop() -> None:
    alerts.configure(None)
    alerts.record_event("http_5xx", "nada")  # no lanza


def test_budget_events_reach_the_webhook_once_per_agent() -> None:
    db = _db()
    now = time.time()
    events = OpsEventStore(db, clock=lambda: now)
    events.record("budget_warning", "Ventas [ag_1] (acme): 41.00 de 50.00 USD (82.0%) en 2026-12")
    events.record("budget_limit", "Soporte [ag_2] (acme): 50.10 de 50.00 USD (100.2%) en 2026-12")
    thresholds = Thresholds()
    rules = evaluate(collect_signals(db, thresholds, now=now), thresholds)
    assert len([rule for rule in rules if rule.startswith("budget_")]) == 2
    assert any("Aviso de tope de gasto: Ventas [ag_1]" in message for message in rules.values())
    assert any("Tope de gasto alcanzado" in message and "Soporte [ag_2]" in message for message in rules.values())

    posted: list[dict] = []
    notifier = AlertNotifier("https://hooks.example/x", cooldown_seconds=3600, post=lambda url, body: posted.append(body), clock=lambda: now)
    notifier.notify(rules)
    notifier.notify(evaluate(collect_signals(db, thresholds, now=now), thresholds))  # siguiente ciclo: no repite
    assert len([body for body in posted if "tope de gasto" in body["text"].lower()]) == 2


def test_backup_alerts(monkeypatch) -> None:
    db = _db()
    now = time.time()
    events = OpsEventStore(db, clock=lambda: now)
    thresholds = Thresholds()
    assert not any(rule.startswith("backup") for rule in evaluate(collect_signals(db, thresholds, now=now), thresholds))
    monkeypatch.setenv("ALERT_BACKUP_EXPECTED", "mi-bucket-de-respaldo")
    assert "backup_missing" in evaluate(collect_signals(db, thresholds, now=now), thresholds)  # nunca hubo respaldo
    OpsEventStore(db, clock=lambda: now - 3600).record("backup_ok", "agentes-respaldos/x.tar.enc (1.0 MB)")
    assert "backup_missing" not in evaluate(collect_signals(db, thresholds, now=now), thresholds)
    later = now + 30 * 3600
    rules = evaluate(collect_signals(db, thresholds, now=later), thresholds)
    assert "backup_missing" in rules and "hace 31 h" in rules["backup_missing"]
    events.record("backup_failed", "ClientError: AccessDenied")
    assert "AccessDenied" in evaluate(collect_signals(db, thresholds, now=now), thresholds)["backup_failed"]
