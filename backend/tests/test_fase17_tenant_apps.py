"""Fase 17: credenciales OAuth propias por tenant (Gmail/Slack) y webhooks por app_key."""

from __future__ import annotations

import json
import sqlite3
import time
from urllib.parse import parse_qs, urlparse

import pytest

from test_fase16_connectors import (  # noqa: E402 - reutiliza el simulador de APIs
    FakeApis,
    _load_app,
    _node,
    _signed,
    _tmp_db,
)

from clasificacion_langchain.connectors.crypto import TokenCipher  # noqa: E402
from clasificacion_langchain.connectors.service import ConnectionService  # noqa: E402
from clasificacion_langchain.connectors.store import ConnectorStore  # noqa: E402
from clasificacion_langchain.connectors.triggers import TriggerRuntime, build_flow_runner  # noqa: E402

A = {"company": "comp-a", "org": "org-a"}
B = {"company": "comp-b", "org": "org-b"}
REDIRECT_G = "http://localhost:8081/connections/oauth/gmail/callback"
REDIRECT_S = "http://localhost:8081/connections/oauth/slack/callback"


@pytest.fixture()
def no_env(monkeypatch: pytest.MonkeyPatch):
    for var in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET", "SLACK_SIGNING_SECRET",
                "GOOGLE_PUBSUB_TOPIC", "GMAIL_PUSH_TOKEN"):
        monkeypatch.delenv(var, raising=False)


def _service(apis: FakeApis, db: str | None = None) -> ConnectionService:
    return ConnectionService(ConnectorStore(db or _tmp_db()), TokenCipher(b"k" * 32), transport=apis.transport())


def test_tenant_app_crud_never_returns_secrets(no_env) -> None:
    db = _tmp_db()
    service = _service(FakeApis(), db)
    with pytest.raises(Exception):
        service.save_app("gmail", company_id=A["company"], org_id=A["org"], user_id="u", payload={"client_id": "solo-id"})
    view = service.save_app("gmail", company_id=A["company"], org_id=A["org"], user_id="u",
                            payload={"client_id": "cliente-a.apps.googleusercontent.com", "client_secret": "GOCSPX-secreto-a-9f3a",
                                     "push_token": "token-push-a-77aa", "pubsub_topic": "projects/p/topics/t"})
    dumped = json.dumps(view)
    assert "GOCSPX-secreto-a-9f3a" not in dumped and "token-push-a-77aa" not in dumped
    assert view["client_secret_hint"] == "…9f3a" and view["push_token_hint"] == "…77aa" and view["app_key"]
    raw = "\n".join(sqlite3.connect(db).iterdump())
    assert "GOCSPX-secreto-a-9f3a" not in raw and "token-push-a-77aa" not in raw

    # Vacio = conservar; solo se rota el secreto.
    key_before = view["app_key"]
    view = service.save_app("gmail", company_id=A["company"], org_id=A["org"], user_id="u", payload={"client_id": "", "client_secret": "GOCSPX-nuevo-1234"})
    assert view["client_id"] == "cliente-a.apps.googleusercontent.com" and view["client_secret_hint"] == "…1234" and view["app_key"] == key_before
    view = service.save_app("gmail", company_id=A["company"], org_id=A["org"], user_id="u", payload={"rotate_app_key": True})
    assert view["app_key"] != key_before and view["warnings"]

    status = service.providers_status(A["company"], A["org"])
    assert status["gmail"]["source"] == "tenant" and status["gmail"]["configured"] is True
    assert status["gmail"]["push_path"].endswith(view["app_key"])
    assert "client_secret" not in json.dumps(status).replace("client_secret_hint", "")
    # Tenant B no ve ni usa la app de A.
    other = service.providers_status(B["company"], B["org"])
    assert other["gmail"]["source"] == "none" and other["gmail"]["app"]["has_tenant_app"] is False
    with pytest.raises(Exception) as info:
        service.authorization_url(provider="gmail", org_id=B["org"], company_id=B["company"], user_id="u", state="s", nonce="n", redirect_uri=REDIRECT_G)
    assert "Tenants > Conexiones" in str(info.value)


def test_authorize_exchange_and_refresh_use_tenant_credentials(no_env, monkeypatch: pytest.MonkeyPatch) -> None:
    apis = FakeApis()
    now = [1_000_000.0]
    service = ConnectionService(ConnectorStore(_tmp_db()), TokenCipher(b"k" * 32), transport=apis.transport(), clock=lambda: now[0])
    service.save_app("gmail", company_id=A["company"], org_id=A["org"], user_id="u", payload={"client_id": "id-tenant-a", "client_secret": "secreto-tenant-a"})
    url = service.authorization_url(provider="gmail", org_id=A["org"], company_id=A["company"], user_id="u", state="s", nonce="n1", redirect_uri=REDIRECT_G)
    assert parse_qs(urlparse(url).query)["client_id"] == ["id-tenant-a"]
    view = service.exchange(provider="gmail", code="c", nonce="n1", org_id=A["org"], company_id=A["company"], user_id="u", redirect_uri=REDIRECT_G)
    assert view["oauth_source"] == "tenant"
    assert apis.token_requests[0]["client_id"] == ["id-tenant-a"] and apis.token_requests[0]["client_secret"] == ["secreto-tenant-a"]
    now[0] += 4000
    service.test(view["connection_id"], company_id=A["company"], org_id=A["org"])
    refresh = [form for form in apis.token_requests if form["grant_type"] == ["refresh_token"]][0]
    assert refresh["client_id"] == ["id-tenant-a"] and refresh["client_secret"] == ["secreto-tenant-a"]

    # Si el tenant cambia de app OAuth, el refresh no se intenta con otro cliente: hay que reconectar.
    service.save_app("gmail", company_id=A["company"], org_id=A["org"], user_id="u", payload={"client_id": "otra-app", "client_secret": "x" * 12})
    now[0] += 4000
    result = service.test(view["connection_id"], company_id=A["company"], org_id=A["org"])
    assert result["ok"] is False and "otra app OAuth" in result["error"]


def test_env_fallback_when_tenant_has_no_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLACK_CLIENT_ID", "id-global")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "secreto-global")
    service = _service(FakeApis())
    status = service.provider_config("slack", A["company"], A["org"])
    assert status["source"] == "env" and status["events_path"] == "/api/webhooks/slack/events"
    url = service.authorization_url(provider="slack", org_id=A["org"], company_id=A["company"], user_id="u", state="s", nonce="n", redirect_uri=REDIRECT_S)
    assert "client_id=id-global" in url
    service.save_app("slack", company_id=A["company"], org_id=A["org"], user_id="u", payload={"client_id": "id-propio", "client_secret": "secreto-propio"})
    assert service.provider_config("slack", A["company"], A["org"])["source"] == "tenant"
    assert service.provider_config("slack", B["company"], B["org"])["source"] == "env"


def test_delete_app_requires_disconnecting_accounts_first(no_env) -> None:
    service = _service(FakeApis())
    service.save_app("slack", company_id=A["company"], org_id=A["org"], user_id="u", payload={"client_id": "id-a", "client_secret": "secreto-a-123"})
    service.authorization_url(provider="slack", org_id=A["org"], company_id=A["company"], user_id="u", state="s", nonce="n", redirect_uri=REDIRECT_S)
    conn = service.exchange(provider="slack", code="c", nonce="n", org_id=A["org"], company_id=A["company"], user_id="u", redirect_uri=REDIRECT_S)
    with pytest.raises(Exception) as info:
        service.delete_app("slack", company_id=A["company"], org_id=A["org"])
    assert getattr(info.value, "status_code", None) == 409 and "desconectalas primero" in str(info.value)
    service.revoke(conn["connection_id"], company_id=A["company"], org_id=A["org"])
    assert service.delete_app("slack", company_id=A["company"], org_id=A["org"])["deleted"] is True
    assert service.provider_config("slack", A["company"], A["org"])["source"] == "none"


def test_per_tenant_slack_events_with_app_key(no_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client, runtime = _load_app(monkeypatch, _tmp_db())
    apis = FakeApis()
    service = runtime.connection_service
    service.transport = apis.transport()
    runtime.trigger_runtime = TriggerRuntime(service, build_flow_runner(runtime), inline=True)
    headers = {
        "a": {"X-Company-Id": A["company"], "X-Org-Id": A["org"], "X-User-Id": "u", "X-Request-Id": "r"},
        "b": {"X-Company-Id": B["company"], "X-Org-Id": B["org"], "X-User-Id": "u", "X-Request-Id": "r"},
    }
    secrets_by = {"a": "signing-secret-tenant-a", "b": "signing-secret-tenant-b"}
    keys = {}
    for tenant in ("a", "b"):
        saved = client.put("/internal/ai/connections/apps/slack", headers=headers[tenant],
                           json={"client_id": f"id-{tenant}", "client_secret": f"secreto-{tenant}-xyz", "signing_secret": secrets_by[tenant]})
        assert saved.status_code == 200 and secrets_by[tenant] not in saved.text
        keys[tenant] = saved.json()["app_key"]
    listing = client.get("/internal/ai/connections/apps", headers=headers["a"]).json()["providers"]["slack"]
    assert listing["source"] == "tenant" and listing["events_path"] == f"/api/webhooks/slack/events/{keys['a']}"
    assert listing["app"]["signing_secret_hint"] == "…nt-a" and "signing-secret" not in json.dumps(listing)

    # Ambos tenants conectan el mismo workspace (team T123) con su propia app.
    conns = {}
    for tenant in ("a", "b"):
        client.post("/internal/ai/connections/slack/authorize-url", headers=headers[tenant], json={"state": "s", "nonce": f"n{tenant}", "redirect_uri": REDIRECT_S})
        conns[tenant] = client.post("/internal/ai/connections/slack/exchange", headers=headers[tenant],
                                    json={"code": "c", "nonce": f"n{tenant}", "redirect_uri": REDIRECT_S}).json()["connection_id"]
        graph = {"nodes": [_node("ts", "trigger.slack", connection_id=conns[tenant], events=["app_mention"]),
                           _node("e", "logic.end", x=200, response={"t": "{{ $input.text_clean }}"})],
                 "edges": [{"id": "x", "source": "ts", "target": "e"}]}
        assert client.put(f"/internal/ai/runtime/flows/flow-{tenant}/triggers", headers=headers[tenant],
                          json={"version": 1, "definition": graph}).json()["active"] is True

    event = {"type": "event_callback", "team_id": "T123", "event_id": "EvA",
             "event": {"type": "app_mention", "user": "U1", "text": "<@UBOT> hola", "channel": "C1", "ts": "1.1"}}
    body = json.dumps(event).encode()
    # Firma con el secreto de B hacia la URL de A: rechazada.
    assert client.post(f"/webhooks/slack/events/{keys['a']}", content=body, headers=_signed(body, secret=secrets_by["b"])).status_code == 401
    assert client.post("/webhooks/slack/events/clave-inexistente", content=body, headers=_signed(body, secret=secrets_by["a"])).status_code == 404
    # La URL global (sin SLACK_SIGNING_SECRET) no esta disponible.
    assert client.post("/webhooks/slack/events", content=body, headers=_signed(body, secret=secrets_by["a"])).status_code == 503
    ok = client.post(f"/webhooks/slack/events/{keys['a']}", content=body, headers=_signed(body, secret=secrets_by["a"])).json()
    assert ok["handled"] is True and ok["flows"] == ["flow-a"]  # solo el tenant dueno de la app
    challenge = json.dumps({"type": "url_verification", "challenge": "zz"}).encode()
    assert client.post(f"/webhooks/slack/events/{keys['b']}", content=challenge, headers=_signed(challenge, secret=secrets_by["b"])).json() == {"challenge": "zz"}
    assert len(client.get("/internal/ai/runtime/flows/flow-a/executions", headers=headers["a"]).json()["items"]) == 1
    assert client.get("/internal/ai/runtime/flows/flow-b/executions", headers=headers["b"]).json()["items"] == []

    # Borrar la app con cuentas activas: 409.
    deleted = client.delete("/internal/ai/connections/apps/slack", headers=headers["a"])
    assert deleted.status_code == 409


def test_per_tenant_gmail_push_token(no_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client, runtime = _load_app(monkeypatch, _tmp_db())
    service = runtime.connection_service
    service.transport = FakeApis().transport()
    headers = {"X-Company-Id": A["company"], "X-Org-Id": A["org"], "X-User-Id": "u", "X-Request-Id": "r"}
    key = client.put("/internal/ai/connections/apps/gmail", headers=headers,
                     json={"client_id": "id-g", "client_secret": "secreto-g-1", "push_token": "push-token-a-1"}).json()["app_key"]
    import base64

    data = base64.b64encode(json.dumps({"emailAddress": "ventas@empresa.cl", "historyId": "9"}).encode()).decode()
    envelope = {"message": {"data": data}}
    assert client.post(f"/webhooks/gmail/push/{key}?token=otro", json=envelope).status_code == 401
    assert client.post(f"/webhooks/gmail/push/{key}?token=push-token-a-1", json=envelope).json() == {"received": True, "connections": 0}
    assert client.put("/internal/ai/connections/apps/gmail", headers=headers, json={"pubsub_topic": "no-valido"}).status_code == 400
    assert time.time() > 0
