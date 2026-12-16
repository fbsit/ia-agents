"""Entrega de WhatsApp: bandeja de salida, reintentos, acuses de Meta, tasa de entrega, alerta y cola de entrada."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from clasificacion_langchain.channels.whatsapp_connections import WhatsAppConnectionError  # noqa: E402
from clasificacion_langchain.channels.whatsapp_delivery import (  # noqa: E402
    WhatsAppDelivery,
    WhatsAppOutboxStore,
    classify_error,
)
from clasificacion_langchain.channels.whatsapp_inbound import INBOUND_JOB_KIND, handle_webhook_payload  # noqa: E402
from clasificacion_langchain.operations import alerts  # noqa: E402

ROW = {"connection_id": "wa_1", "company_id": "acme", "phone_number_id": "123456789"}


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


class FakeConnections:
    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.sent: list[tuple[str, str]] = []
        self.store = SimpleNamespace(get=lambda connection_id: ROW if connection_id == "wa_1" else None)

    def send(self, row, to, text):
        step = self.script.pop(0) if self.script else "ok"
        if step != "ok":
            raise WhatsAppConnectionError(step, 502)
        self.sent.append((to, text))
        return f"wamid.{len(self.sent)}"


def _delivery(script: list) -> tuple[WhatsAppDelivery, FakeConnections, Clock, Path]:
    tmp = Path(tempfile.gettempdir()) / f"wa_{uuid4().hex}"
    tmp.mkdir()
    clock = Clock()
    connections = FakeConnections(script)
    return WhatsAppDelivery(WhatsAppOutboxStore(tmp / "db.sqlite", clock=clock), connections, sleep=lambda _s: None), connections, clock, tmp


def test_error_classification() -> None:
    assert classify_error("Meta respondio 400 (codigo 131047): Re-engagement message") == ("131047", False)
    assert classify_error("Meta respondio 401 (codigo 190): Invalid OAuth access token.") == ("190", False)
    assert classify_error("Meta respondio 429 (codigo 130429): Rate limit hit") == ("130429", True)
    assert classify_error("Meta respondio 503: Service Unavailable") == (None, True)
    assert classify_error("No se pudo conectar con Meta (ConnectTimeout)") == (None, True)
    assert classify_error("La conexion de WhatsApp no tiene access token") == (None, False)


def test_transient_error_is_retried_until_accepted() -> None:
    delivery, connections, clock, _ = _delivery(["Meta respondio 503: caido", "Meta respondio 429 (codigo 130429): limite"])
    first = delivery.send(ROW, "5691", "hola", agent_id="ag", session_id="5691")
    assert first["status"] == "retrying" and first["attempts"] == 1 and connections.sent == []
    assert delivery.retry_due() == 0  # todavia no vence
    clock.now += 20
    delivery.retry_due()
    assert delivery.store.get(first["outbox_id"])["status"] == "retrying"  # segundo error temporal
    clock.now += 120
    delivery.retry_due()
    row = delivery.store.get(first["outbox_id"])
    assert row["status"] == "accepted" and row["attempts"] == 3 and row["wamid"] == "wamid.1" and connections.sent == [("5691", "hola")]


def test_network_error_gets_a_quick_inline_retry() -> None:
    delivery, connections, _, _ = _delivery(["No se pudo conectar con Meta (ConnectError)"])
    result = delivery.send(ROW, "5691", "hola")
    assert result["status"] == "accepted" and result["attempts"] == 2


def test_permanent_error_fails_without_retry_and_records_event() -> None:
    delivery, connections, clock, tmp = _delivery(["Meta respondio 400 (codigo 131047): fuera de la ventana de 24 h"])
    store = alerts.OpsEventStore(tmp / "ops.db")
    alerts.configure(store)
    try:
        result = delivery.send(ROW, "5691", "hola")
        assert result["status"] == "failed"
        clock.now += 10_000
        assert delivery.retry_due() == 0 and connections.sent == []
        assert store.count_since("whatsapp_send_failed", 0) == 1
    finally:
        alerts.configure(None)


def test_retries_stop_after_max_attempts(monkeypatch) -> None:
    monkeypatch.setenv("WHATSAPP_MAX_ATTEMPTS", "2")
    delivery, _, clock, _ = _delivery(["Meta respondio 500: x", "Meta respondio 500: x"])
    result = delivery.send(ROW, "5691", "hola")
    clock.now += 100
    delivery.retry_due()
    assert delivery.store.get(result["outbox_id"])["status"] == "failed"


def _status_payload(*statuses: tuple[str, str]) -> dict:
    return {"entry": [{"changes": [{"value": {"statuses": [
        {"id": wamid, "status": status, "timestamp": "1000100", "recipient_id": "5691",
         **({"errors": [{"code": 131026, "title": "Message undeliverable"}]} if status == "failed" else {})}
        for wamid, status in statuses
    ]}}]}]}


def test_meta_statuses_drive_the_delivery_rate() -> None:
    delivery, _, clock, _ = _delivery([])
    ids = [delivery.send(ROW, f"56{i}", "hola")["outbox_id"] for i in range(4)]
    applied = delivery.apply_statuses(_status_payload(("wamid.1", "sent"), ("wamid.1", "delivered"), ("wamid.2", "read"),
                                                      ("wamid.3", "failed"), ("wamid.nada", "delivered")))
    assert applied == 4
    assert delivery.store.get(ids[1])["delivered_at"] is not None  # leido implica entregado
    stats = delivery.stats("wa_1")
    assert stats["delivered"] == 2 and stats["failed"] == 1 and stats["in_flight"] == 1 and stats["delivery_rate"] == round(2 / 3, 4)
    clock.now += 3600  # el 4to sigue sin acuse pasada la gracia: cuenta como no entregado
    assert delivery.stats("wa_1")["unacknowledged"] == 1 and delivery.stats("wa_1")["delivery_rate"] == 0.5
    # Un 'delivered' tardio despues de 'read' no retrocede el estado.
    delivery.apply_statuses(_status_payload(("wamid.2", "delivered")))
    assert delivery.store.get(ids[1])["status"] == "read"


def test_stuck_sends_are_recovered() -> None:
    delivery, connections, clock, _ = _delivery([])
    outbox_id = delivery.store.create(connection_id="wa_1", company_id="acme", agent_id=None, session_id=None, to_number="5691", body="hola")
    clock.now += 400  # el proceso murio antes del primer intento
    assert delivery.retry_due() == 1 and delivery.store.get(outbox_id)["status"] == "accepted"


def test_low_delivery_rate_raises_an_alert(monkeypatch) -> None:
    monkeypatch.setenv("ALERT_WHATSAPP_MIN_MESSAGES", "3")
    delivery, _, clock, tmp = _delivery([])
    for i in range(4):
        delivery.send(ROW, f"56{i}", "hola")
    delivery.apply_statuses(_status_payload(("wamid.1", "delivered"), ("wamid.2", "delivered"), ("wamid.3", "failed"), ("wamid.4", "failed")))
    signals = alerts.collect_signals(tmp / "db.sqlite", alerts.Thresholds(), now=clock.now)
    rules = alerts.evaluate(signals, alerts.Thresholds())
    assert "whatsapp_delivery" in rules and "50.0%" in rules["whatsapp_delivery"]


def _inbound(message_id: str) -> dict:
    return {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "123456789"}, "messages": [
        {"from": "5691", "id": message_id, "type": "text", "text": {"body": "hola"}}]}}]}]}


def test_inbound_messages_go_to_the_durable_queue() -> None:
    submitted: list = []
    jobs = SimpleNamespace(durable=True, handlers={INBOUND_JOB_KIND: object()},
                           submit=lambda kind, **kwargs: submitted.append((kind, kwargs)) or "job_1")
    runtime = SimpleNamespace(background_jobs=jobs)
    agent = SimpleNamespace(agent_id="ag_1", company_id="acme")
    store = SimpleNamespace(update=lambda *a, **k: None)
    seen: set = set()

    def is_new(message_id, _connection):
        if message_id in seen:
            return False
        seen.add(message_id)
        return True

    out = handle_webhook_payload(runtime, agent, _inbound("m1"), "123456789", SimpleNamespace(store=store), ROW, is_new=is_new)
    assert out["queued"] == 1 and out["sent"] == 0
    kind, kwargs = submitted[0]
    assert kind == INBOUND_JOB_KIND and kwargs["payload"]["incoming"]["text"] == "hola" and kwargs["payload"]["agent_id"] == "ag_1"
    again = handle_webhook_payload(runtime, agent, _inbound("m1"), "123456789", SimpleNamespace(store=store), ROW, is_new=is_new)
    assert again["processed"] == 0 and len(submitted) == 1  # Meta reenvia: no se duplica
