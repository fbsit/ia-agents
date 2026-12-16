"""Fase 24: WhatsApp Cloud API como conexion del tenant (Graph API simulada con httpx.MockTransport)."""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest

from test_fase18_agent_tools import _load_app15, _setup_agent, _tmp_db  # noqa: E402

from clasificacion_langchain.api.runtime import init_whatsapp_connections  # noqa: E402
from clasificacion_langchain.channels.whatsapp_connections import (  # noqa: E402
    IDEMPOTENCY_TTL_SECONDS, WhatsAppConnectionStore, get_service, signature_valid,
)

PHONE = "1020021667083027"
APP_SECRET = "app-secret-de-meta-123"


class MockGraph:
    def __init__(self, status: int = 200) -> None:
        self.requests: list[httpx.Request] = []
        self.status = status

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "Invalid OAuth access token.", "code": 190}})
        if request.method == "GET":
            return httpx.Response(200, json={"display_phone_number": "+56 9 1234 5678", "verified_name": "Tienda Demo",
                                             "quality_rating": "GREEN", "id": request.url.path.rsplit("/", 1)[-1]})
        if request.url.path.endswith("/media"):  # subida de un archivo (nota de voz)
            return httpx.Response(200, json={"id": "media.123"})
        return httpx.Response(200, json={"messaging_product": "whatsapp", "messages": [{"id": f"wamid.{len(self.requests)}"}]})


def _inbound(message_id: str, text: str = "Cual es el horario de soporte?", phone: str = PHONE) -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"id": "waba", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"display_phone_number": "56912345678", "phone_number_id": phone},
        "contacts": [{"wa_id": "56987654321", "profile": {"name": "Ana"}}],
        "messages": [{"from": "56987654321", "id": message_id, "timestamp": "1700000000", "type": "text", "text": {"body": text}}]}}]}]}


def _signed(body: bytes, secret: str = APP_SECRET) -> dict:
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), "Content-Type": "application/json"}


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("WHATSAPP_ACCESS_TOKEN", raising=False)
    client = _load_app15(monkeypatch, _tmp_db())
    headers, internal, agent_id, org_id = _setup_agent(client)
    graph = MockGraph()
    get_service().transport = graph.transport()
    return {"client": client, "internal": internal, "agent_id": agent_id, "org_id": org_id, "graph": graph,
            "runtime": client.app.state.runtime}


def _create(env, **extra):
    body = {"label": "WhatsApp ventas", "phone_number_id": PHONE, "business_account_id": "2233445566", "agent_id": env["agent_id"],
            "secrets": {"access_token": "EAAG-token-permanente-largo", "app_secret": APP_SECRET}, **extra}
    resp = env["client"].post("/internal/ai/connections/whatsapp", headers=env["internal"], json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_signature_helper() -> None:
    body = b'{"a":1}'
    assert signature_valid("s3cr3t", body, _signed(body, "s3cr3t")["X-Hub-Signature-256"])
    assert not signature_valid("s3cr3t", body, _signed(body, "otro")["X-Hub-Signature-256"])
    assert not signature_valid("s3cr3t", body, None) and not signature_valid("s3cr3t", body, "md5=abc")


def test_crud_secrets_never_returned_and_tenant_isolation(env) -> None:
    created = _create(env)
    dumped = json.dumps(created)
    assert "EAAG-token-permanente-largo" not in dumped and APP_SECRET not in dumped
    assert created["secret_hints"] == {"access_token": "...argo", "app_secret": "...-123"} and created["has_app_secret"]
    assert created["webhook_url"].endswith(f"/api/webhooks/whatsapp/{get_service().store.get(created['connection_id'])['app_key']}")
    assert len(created["verify_token"]) >= 8 and created["api_version"] == "v23.0" and created["status"]["configured"]
    listed = env["client"].get("/internal/ai/connections/whatsapp", headers=env["internal"]).json()
    assert [item["connection_id"] for item in listed["items"]] == [created["connection_id"]] and listed["agents"][0]["agent_id"] == env["agent_id"]
    assert "EAAG-token-permanente-largo" not in json.dumps(listed)
    kept = env["client"].put(f"/internal/ai/connections/whatsapp/{created['connection_id']}", headers=env["internal"],
                             json={"label": "Ventas", "secrets": {"access_token": ""}, "api_version": "v24.0",
                                   "public_base_url": "https://abc.trycloudflare.com"}).json()
    assert kept["secret_hints"]["access_token"] == "...argo" and kept["api_version"] == "v24.0"
    assert kept["webhook_url"].startswith("https://abc.trycloudflare.com/api/webhooks/whatsapp/")
    foreign = {**env["internal"], "X-Company-Id": "otra-empresa"}
    assert env["client"].get(f"/internal/ai/connections/whatsapp/{created['connection_id']}", headers=foreign).status_code == 404
    assert env["client"].get("/internal/ai/connections/whatsapp", headers=foreign).json()["items"] == []
    dup = env["client"].post("/internal/ai/connections/whatsapp", headers=foreign, json={"phone_number_id": PHONE})
    assert dup.status_code == 409 and "otro tenant" in dup.json()["detail"]
    bad_agent = env["client"].post("/internal/ai/connections/whatsapp", headers=env["internal"],
                                   json={"phone_number_id": "999888777666", "agent_id": "agente-ajeno"})
    assert bad_agent.status_code == 404
    assert env["client"].post("/internal/ai/connections/whatsapp", headers=env["internal"], json={"phone_number_id": "abc"}).status_code == 400
    assert env["client"].delete(f"/internal/ai/connections/whatsapp/{created['connection_id']}", headers=foreign).status_code == 404


def test_probe_and_send_test_use_tenant_token_and_api_version(env) -> None:
    created = _create(env, api_version="v22.0")
    probe = env["client"].post(f"/internal/ai/connections/whatsapp/{created['connection_id']}/test", headers=env["internal"]).json()
    assert probe["ok"] and "Tienda Demo" in probe["detail"] and "GREEN" in probe["detail"]
    request = env["graph"].requests[-1]
    assert request.url.path == f"/v22.0/{PHONE}" and request.headers["authorization"] == "Bearer EAAG-token-permanente-largo"
    assert request.url.params["fields"] == "display_phone_number,verified_name,quality_rating"
    sent = env["client"].post(f"/internal/ai/connections/whatsapp/{created['connection_id']}/send-test", headers=env["internal"],
                              json={"to": "+56 9 8765 4321", "text": "hola"}).json()
    assert sent["ok"] and json.loads(env["graph"].requests[-1].content)["to"] == "56987654321"
    env["graph"].status = 401
    failed = env["client"].post(f"/internal/ai/connections/whatsapp/{created['connection_id']}/send-test", headers=env["internal"],
                                json={"to": "56987654321"}).json()
    assert failed["ok"] is False and "codigo 190" in failed["error"]
    view = env["client"].get(f"/internal/ai/connections/whatsapp/{created['connection_id']}", headers=env["internal"]).json()
    assert view["status"]["last_send_error"] and view["status"]["last_test"]["ok"] is True and view["display_phone"] == "+56 9 1234 5678"


def test_webhook_verify_signature_routing_and_idempotency(env) -> None:
    created = _create(env)
    key = get_service().store.get(created["connection_id"])["app_key"]
    url = f"/webhooks/whatsapp/{key}"
    params = {"hub.mode": "subscribe", "hub.verify_token": created["verify_token"], "hub.challenge": "1234"}
    assert env["client"].get(url, params=params).text == "1234"
    assert env["client"].get(url, params={**params, "hub.verify_token": "otro"}).status_code == 403
    assert env["client"].get("/webhooks/whatsapp/no-existe", params=params).status_code == 404
    body = json.dumps(_inbound("wamid.in1")).encode()
    assert env["client"].post(url, content=body, headers=_signed(body, "malo")).status_code == 403
    assert env["client"].post(url, content=body, headers={"Content-Type": "application/json"}).status_code == 403  # sin firma
    ok = env["client"].post(url, content=body, headers=_signed(body)).json()
    assert ok == {"status": "ok", "processed": 1, "sent": 1, "queued": 0, "statuses": 0}
    reply = env["graph"].requests[-1]
    assert reply.url.path == f"/v23.0/{PHONE}/messages" and reply.headers["authorization"] == "Bearer EAAG-token-permanente-largo"
    assert "09:00" in json.loads(reply.content)["text"]["body"]
    assert env["client"].post(url, content=body, headers=_signed(body)).json()["processed"] == 0  # duplicado
    other_phone = json.dumps(_inbound("wamid.in2", phone="5555555555")).encode()
    assert env["client"].post(url, content=other_phone, headers=_signed(other_phone)).json()["processed"] == 0
    status = env["client"].get(f"/internal/ai/connections/whatsapp/{created['connection_id']}", headers=env["internal"]).json()["status"]
    assert status["verified_at"] and status["last_inbound_at"] and status["last_signature"] == "valida" and status["last_send_at"]


def test_missing_app_secret_accepts_and_flags_unverified(env) -> None:
    created = _create(env, secrets={"access_token": "EAAG-token-permanente-largo"})
    assert any("firma no verificada" in warning for warning in created["warnings"])
    key = get_service().store.get(created["connection_id"])["app_key"]
    body = json.dumps(_inbound("wamid.ns1")).encode()
    assert env["client"].post(f"/webhooks/whatsapp/{key}", content=body, headers={"Content-Type": "application/json"}).json()["processed"] == 1
    view = env["client"].get(f"/internal/ai/connections/whatsapp/{created['connection_id']}", headers=env["internal"]).json()
    assert view["status"]["last_signature"] == "no_verificada"


def test_persistent_idempotency_survives_restart_and_ttl() -> None:
    db = _tmp_db()
    store = WhatsAppConnectionStore(db)
    assert store.mark_message("wamid.x", "c1", now=1000) and not store.mark_message("wamid.x", "c1", now=1001)
    again = WhatsAppConnectionStore(db)  # "reinicio"
    assert not again.mark_message("wamid.x", "c1", now=1002)
    assert again.mark_message("wamid.x", "c1", now=1000 + IDEMPOTENCY_TTL_SECONDS + 1)


def test_auto_migration_from_legacy_file_is_idempotent_and_legacy_route_works(env, monkeypatch) -> None:
    runtime = env["runtime"]
    agent = runtime.agent_service.repository.get_agent(env["agent_id"])
    runtime.agent_service.update_whatsapp_channel_config(agent, PHONE, None, "verify-heredado-123")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "EAAG-token-global-del-env")
    init_whatsapp_connections(runtime)  # arranque del motor
    get_service().transport = env["graph"].transport()
    init_whatsapp_connections(runtime)  # segundo arranque: no duplica
    get_service().transport = env["graph"].transport()
    items = env["client"].get("/internal/ai/connections/whatsapp", headers=env["internal"]).json()["items"]
    assert len(items) == 1
    migrated = items[0]
    assert migrated["source"] == "migracion" and migrated["agent_id"] == env["agent_id"] and migrated["verify_token"] == "verify-heredado-123"
    assert migrated["business_account_id"] is None and migrated["has_access_token"] and not migrated["has_app_secret"]
    assert migrated["legacy_webhook_url"].endswith(f"/api/internal/ai/agents/{env['agent_id']}/channels/whatsapp/webhook")
    assert "EAAG-token-global-del-env" not in json.dumps(items)
    legacy = f"/internal/ai/agents/{env['agent_id']}/channels/whatsapp/webhook"
    assert env["client"].get(legacy, params={"hub.mode": "subscribe", "hub.verify_token": "verify-heredado-123", "hub.challenge": "77"}).text == "77"
    body = json.dumps(_inbound("wamid.legacy1")).encode()
    out = env["client"].post(legacy, content=body, headers={"Content-Type": "application/json"}).json()
    assert out == {"status": "ok", "processed": 1, "sent": 1, "queued": 0, "statuses": 0}
    assert env["graph"].requests[-1].headers["authorization"] == "Bearer EAAG-token-global-del-env"  # token migrado a la conexion
    assert env["client"].post(legacy, content=body, headers={"Content-Type": "application/json"}).json()["processed"] == 0
    # Con App Secret cargado en la conexion, la ruta antigua tambien exige la firma.
    env["client"].put(f"/internal/ai/connections/whatsapp/{migrated['connection_id']}", headers=env["internal"],
                      json={"secrets": {"app_secret": APP_SECRET}})
    body2 = json.dumps(_inbound("wamid.legacy2")).encode()
    assert env["client"].post(legacy, content=body2, headers={"Content-Type": "application/json"}).status_code == 403
    assert env["client"].post(legacy, content=body2, headers=_signed(body2)).json()["processed"] == 1


def test_setup_status_counts_the_tenant_whatsapp_connection(env) -> None:
    path = f"/internal/ai/agents/{env['agent_id']}/setup-status"
    before = env["client"].get(path, headers=env["internal"]).json()
    step = next(item for item in before["steps"] if item["id"] == "channel_whatsapp")
    assert step["ready"] is False
    _create(env)
    after = env["client"].get(path, headers=env["internal"]).json()
    assert next(item for item in after["steps"] if item["id"] == "channel_whatsapp")["ready"] is True


def test_audio_message_is_downloaded_transcribed_and_answered(env, monkeypatch) -> None:
    created = _create(env)
    key = get_service().store.get(created["connection_id"])["app_key"]
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == "lookaside.fbsbx.com":
            return httpx.Response(200, content=b"OggS-audio")
        if request.url.path.endswith("/media-77"):
            return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/whatsapp/media-77", "mime_type": "audio/ogg"})
        return httpx.Response(200, json={"messaging_product": "whatsapp", "messages": [{"id": "wamid.out"}]})

    get_service().transport = httpx.MockTransport(handle)
    heard: list = []
    from clasificacion_langchain.channels.voice import providers

    monkeypatch.setattr(providers, "transcribe", lambda audio, mime, api_key=None: heard.append((audio, mime)) or ("Cual es el horario de soporte?", "fake"))
    payload = {"object": "whatsapp_business_account", "entry": [{"id": "waba", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": PHONE},
        "messages": [{"from": "56987654321", "id": "wamid.audio1", "type": "audio", "audio": {"id": "media-77", "mime_type": "audio/ogg; codecs=opus"}}]}}]}]}
    body = json.dumps(payload).encode()
    out = env["client"].post(f"/webhooks/whatsapp/{key}", content=body, headers=_signed(body)).json()
    assert out["processed"] == 1 and out["sent"] == 1
    assert heard == [(b"OggS-audio", "audio/ogg; codecs=opus")]
    assert requests[1].headers["authorization"] == "Bearer EAAG-token-permanente-largo"  # la descarga usa el token de la conexion
    reply = json.loads(requests[-1].content)
    assert "09:00" in reply["text"]["body"]

    monkeypatch.setattr(providers, "transcribe", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stt caido")))
    payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"] = "wamid.audio2"
    body = json.dumps(payload).encode()
    env["client"].post(f"/webhooks/whatsapp/{key}", content=body, headers=_signed(body))
    assert "audio" in json.loads(requests[-1].content)["text"]["body"]  # aviso en vez de silencio
