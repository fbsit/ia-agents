"""Fase 16: conectores nativos Gmail/Slack (OAuth, tokens cifrados, nodos, disparadores).

Todas las APIs de Google y Slack se simulan con httpx.MockTransport: no hay red.
"""

from __future__ import annotations

import base64
import email
import hashlib
import hmac
import json
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from clasificacion_langchain.connectors.crypto import TokenCipher, TokenCipherError  # noqa: E402
from clasificacion_langchain.connectors.errors import ConnectorConfigError  # noqa: E402
from clasificacion_langchain.connectors.service import ConnectionService  # noqa: E402
from clasificacion_langchain.connectors.slack_api import verify_signature  # noqa: E402
from clasificacion_langchain.connectors.store import ConnectorStore  # noqa: E402
from clasificacion_langchain.connectors.triggers import TriggerRuntime  # noqa: E402
from clasificacion_langchain.flows import FlowEngine, FlowServices  # noqa: E402

ORG, COMPANY, USER = "org-1", "comp-1", "user-1"
SLACK_SECRET = "slack-signing-secret-test"


def _tmp_db() -> str:
    return str(Path(tempfile.gettempdir()) / f"fase16_{uuid4().hex}.db")


class FakeApis:
    """Router de httpx.MockTransport que imita Google OAuth, Gmail y Slack."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.token_requests: list[dict[str, list[str]]] = []
        self.sent: list[dict] = []
        self.slack_posts: list[dict] = []
        self.access_counter = 0
        self.history: list[dict] = []
        self.history_id = "100"
        self.history_expired = False
        self.messages: dict[str, dict] = {}
        self.search_ids: list[str] | None = None
        self.gmail_status: int | None = None
        self.gmail_headers: dict[str, str] = {}
        self.slack_error: str | None = None
        self.unauthorized_once = False
        self.lock = threading.Lock()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.calls.append(request)
        url = request.url
        path = url.path
        if url.host == "oauth2.googleapis.com" and path == "/token":
            form = parse_qs(request.content.decode())
            with self.lock:
                self.token_requests.append(form)
                self.access_counter += 1
                counter = self.access_counter
            time.sleep(0.05)
            if form["grant_type"] == ["authorization_code"]:
                return httpx.Response(200, json={"access_token": f"ya29.access-{counter}", "refresh_token": "1//refresh-secret",
                                                 "expires_in": 3600, "scope": "openid email https://www.googleapis.com/auth/gmail.send"})
            return httpx.Response(200, json={"access_token": f"ya29.access-{counter}", "expires_in": 3600})
        if url.host == "oauth2.googleapis.com" and path == "/revoke":
            return httpx.Response(200, json={})
        if url.host == "gmail.googleapis.com":
            if self.unauthorized_once and request.headers.get("authorization", "").endswith("access-1"):
                return httpx.Response(401, json={"error": {"code": 401, "message": "Invalid Credentials"}})
            if self.gmail_status:
                return httpx.Response(self.gmail_status, headers=self.gmail_headers, json={"error": {"code": self.gmail_status, "message": "Request had insufficient authentication scopes."}})
            base = "/gmail/v1/users/me"
            if path == f"{base}/profile":
                return httpx.Response(200, json={"emailAddress": "ventas@empresa.cl", "historyId": self.history_id, "messagesTotal": 12})
            if path == f"{base}/messages/send":
                payload = json.loads(request.content)
                self.sent.append(payload)
                return httpx.Response(200, json={"id": "sent-1", "threadId": payload.get("threadId") or "th-new", "labelIds": ["SENT"]})
            if path == f"{base}/drafts":
                payload = json.loads(request.content)
                self.sent.append({"draft": True, **payload["message"]})
                return httpx.Response(200, json={"id": "draft-1", "message": {"id": "m-draft", "threadId": "th-1"}})
            if path == f"{base}/messages":
                ids = self.search_ids if self.search_ids is not None else list(self.messages)
                return httpx.Response(200, json={"messages": [{"id": item, "threadId": self.messages.get(item, {}).get("threadId", "t")} for item in ids], "resultSizeEstimate": len(ids)})
            if path.startswith(f"{base}/messages/") and path.endswith("/modify"):
                payload = json.loads(request.content)
                return httpx.Response(200, json={"id": path.split("/")[-2], "labelIds": payload["addLabelIds"]})
            if path.startswith(f"{base}/messages/"):
                message_id = path.rsplit("/", 1)[-1]
                if message_id not in self.messages:
                    return httpx.Response(404, json={"error": {"code": 404, "message": "Not Found"}})
                return httpx.Response(200, json=self.messages[message_id])
            if path == f"{base}/history":
                if self.history_expired:
                    return httpx.Response(404, json={"error": {"code": 404, "message": "Requested entity was not found."}})
                return httpx.Response(200, json={"history": self.history, "historyId": self.history_id})
            if path == f"{base}/labels":
                return httpx.Response(200, json={"labels": [{"id": "Label_7", "name": "Clientes"}]})
        if url.host == "slack.com":
            api = path.split("/api/")[-1]
            if self.slack_error:
                return httpx.Response(200, headers={"Retry-After": "7"}, json={"ok": False, "error": self.slack_error, "needed": "chat:write"})
            if api == "oauth.v2.access":
                return httpx.Response(200, json={"ok": True, "access_token": "xoxb-secret-bot", "scope": "chat:write,channels:read",
                                                 "bot_user_id": "UBOT", "team": {"id": "T123", "name": "Acme"}})
            if api == "auth.test":
                return httpx.Response(200, json={"ok": True, "team": "Acme", "user": "asistente", "team_id": "T123", "user_id": "UBOT"})
            if api == "chat.postMessage":
                payload = json.loads(request.content)
                self.slack_posts.append(payload)
                return httpx.Response(200, json={"ok": True, "channel": payload["channel"], "ts": "1700000000.000200", "message": {"text": payload["text"]}})
            if api == "conversations.list":
                return httpx.Response(200, json={"ok": True, "channels": [{"id": "C0SOPORTE1", "name": "soporte", "is_member": True}], "response_metadata": {"next_cursor": ""}})
            if api == "users.info":
                return httpx.Response(200, json={"ok": True, "user": {"id": "U1", "name": "ana", "real_name": "Ana", "profile": {"email": "ana@acme.cl"}}})
            if api == "auth.revoke":
                return httpx.Response(200, json={"ok": True, "revoked": True})
        return httpx.Response(599, json={"error": f"ruta no simulada {request.method} {url}"})


def _gmail_message(message_id: str, *, subject: str = "Pedido urgente", body: str = "Necesito el pedido hoy", labels=None) -> dict:
    return {
        "id": message_id,
        "threadId": f"th-{message_id}",
        "labelIds": labels or ["INBOX", "UNREAD"],
        "snippet": "Necesito el pedido &amp; factura",
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "From", "value": "Cliente <cliente@correo.cl>"},
                {"name": "To", "value": "ventas@empresa.cl"},
                {"name": "Cc", "value": "jefe@empresa.cl"},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": "Mon, 20 Nov 2026 10:00:00 -0300"},
                {"name": "Message-ID", "value": f"<{message_id}@mail.correo.cl>"},
                {"name": "References", "value": "<previo@mail.correo.cl>"},
            ],
            "parts": [
                {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")}},
                {"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(f"<p>{body}</p>".encode()).decode()}},
            ],
        },
    }


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "google-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "google-secret")
    monkeypatch.setenv("SLACK_CLIENT_ID", "slack-client")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "slack-secret")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SLACK_SECRET)
    monkeypatch.delenv("GOOGLE_PUBSUB_TOPIC", raising=False)


def _service(apis: FakeApis, db: str | None = None, clock=time.time) -> ConnectionService:
    store = ConnectorStore(db or _tmp_db())
    return ConnectionService(store, TokenCipher(b"k" * 32), transport=apis.transport(), clock=clock)


def _connect_gmail(service: ConnectionService) -> dict:
    url = service.authorization_url(provider="gmail", org_id=ORG, company_id=COMPANY, user_id=USER, state="st", nonce="n-g", redirect_uri="http://localhost:8081/connections/oauth/gmail/callback")
    assert "code_challenge" in url
    return service.exchange(provider="gmail", code="code-1", nonce="n-g", org_id=ORG, company_id=COMPANY, user_id=USER, redirect_uri="http://localhost:8081/connections/oauth/gmail/callback")


def _connect_slack(service: ConnectionService) -> dict:
    service.authorization_url(provider="slack", org_id=ORG, company_id=COMPANY, user_id=USER, state="st", nonce="n-s", redirect_uri="http://localhost:8081/connections/oauth/slack/callback")
    return service.exchange(provider="slack", code="code-s", nonce="n-s", org_id=ORG, company_id=COMPANY, user_id=USER, redirect_uri="http://localhost:8081/connections/oauth/slack/callback")


def _engine(service: ConnectionService) -> FlowEngine:
    return FlowEngine(FlowServices(company_id=COMPANY, org_id=ORG, user_id=USER, connections=service), sleep=lambda _: None)


def _node(node_id, node_type, x=0, **config):
    return {"id": node_id, "type": node_type, "name": node_id, "position": {"x": x, "y": 0}, "config": config}


# ------------------------------------------------------------------ cifrado


def test_token_cipher_roundtrip_and_tamper_detection() -> None:
    cipher = TokenCipher(b"x" * 32)
    token = cipher.encrypt("ya29.secreto-largo-" * 10)
    assert token.startswith("v1:") and "secreto" not in token
    assert cipher.decrypt(token) == "ya29.secreto-largo-" * 10
    assert cipher.encrypt("igual") != cipher.encrypt("igual")  # nonce aleatorio
    blob = bytearray(base64.urlsafe_b64decode(token[3:]))
    blob[20] ^= 1
    with pytest.raises(TokenCipherError):
        cipher.decrypt("v1:" + base64.urlsafe_b64encode(bytes(blob)).decode())
    with pytest.raises(TokenCipherError):
        TokenCipher(b"y" * 32).decrypt(token)


# --------------------------------------------------------------------- OAuth


def test_google_oauth_exchange_stores_encrypted_tokens_and_never_exposes_them(env) -> None:
    apis = FakeApis()
    db = _tmp_db()
    service = _service(apis, db)
    url = service.authorization_url(provider="gmail", org_id=ORG, company_id=COMPANY, user_id=USER, state="estado-firmado", nonce="nonce-1",
                                    redirect_uri="http://localhost:8081/connections/oauth/gmail/callback")
    query = parse_qs(urlparse(url).query)
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"] and query["state"] == ["estado-firmado"]
    assert "https://www.googleapis.com/auth/gmail.modify" in query["scope"][0] and query["code_challenge_method"] == ["S256"]

    with pytest.raises(Exception):  # otro tenant no puede canjear el nonce
        service.exchange(provider="gmail", code="c", nonce="nonce-1", org_id="otra", company_id=COMPANY, user_id=USER,
                         redirect_uri="http://localhost:8081/connections/oauth/gmail/callback")
    service.authorization_url(provider="gmail", org_id=ORG, company_id=COMPANY, user_id=USER, state="s", nonce="nonce-2",
                              redirect_uri="http://localhost:8081/connections/oauth/gmail/callback")
    view = service.exchange(provider="gmail", code="code-ok", nonce="nonce-2", org_id=ORG, company_id=COMPANY, user_id=USER,
                            redirect_uri="http://localhost:8081/connections/oauth/gmail/callback")
    token_form = apis.token_requests[0]
    assert token_form["code"] == ["code-ok"] and token_form["code_verifier"][0]
    assert view["account_email"] == "ventas@empresa.cl" and view["status"] == "active"
    assert not any("token" in key and key != "has_refresh_token" for key in view)
    from clasificacion_langchain.persistence import dbapi

    raw_conn = dbapi.connect(db)  # SQLite o Postgres segun el modo de la suite
    raw_rows = raw_conn.execute("SELECT access_token_enc, refresh_token_enc FROM connector_connections").fetchall()
    assert raw_rows and all(value.startswith("v1:") for value in raw_rows[0])
    if isinstance(raw_conn, sqlite3.Connection):
        dump = "\n".join(raw_conn.iterdump())
    else:
        dump = "\n".join(
            str(tuple(row))
            for table in ("connector_connections", "connector_oauth_pending")
            for row in raw_conn.execute(f"SELECT * FROM {table}").fetchall()
        )
    raw_conn.close()
    assert "ya29.access" not in dump and "1//refresh-secret" not in dump
    # El nonce es de un solo uso.
    with pytest.raises(Exception):
        service.exchange(provider="gmail", code="code-ok", nonce="nonce-2", org_id=ORG, company_id=COMPANY, user_id=USER,
                         redirect_uri="http://localhost:8081/connections/oauth/gmail/callback")


def test_unconfigured_provider_is_a_clear_409(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    service = _service(FakeApis())
    with pytest.raises(ConnectorConfigError) as info:
        service.authorization_url(provider="gmail", org_id=ORG, company_id=COMPANY, user_id=USER, state="s", nonce="n", redirect_uri="http://x")
    assert "GOOGLE_CLIENT_ID" in str(info.value) and info.value.status_code == 409


def test_google_refresh_on_expiry_is_serialized(env) -> None:
    apis = FakeApis()
    now = [1_000_000.0]
    service = _service(apis, clock=lambda: now[0])
    view = _connect_gmail(service)
    now[0] += 4000  # vencido
    row = service.store.get_connection(view["connection_id"])
    tokens: list[str] = []

    def worker() -> None:
        with service.client() as client:
            tokens.append(service.access_token(row, client))

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    refreshes = [form for form in apis.token_requests if form["grant_type"] == ["refresh_token"]]
    assert len(refreshes) == 1 and refreshes[0]["refresh_token"] == ["1//refresh-secret"]
    assert set(tokens) == {"ya29.access-2"}


def test_gmail_401_forces_one_refresh_and_retries(env) -> None:
    apis = FakeApis()
    service = _service(apis)
    view = _connect_gmail(service)
    apis.unauthorized_once = True
    result = service.test(view["connection_id"], company_id=COMPANY, org_id=ORG)
    assert result["ok"] is True and result["detail"]["email"] == "ventas@empresa.cl"
    assert sum(1 for form in apis.token_requests if form["grant_type"] == ["refresh_token"]) == 1


# --------------------------------------------------------------- nodos Gmail


def test_gmail_send_builds_mime_with_threading_headers(env) -> None:
    apis = FakeApis()
    apis.messages["m1"] = _gmail_message("m1", subject="Consulta factura")
    service = _service(apis)
    conn = _connect_gmail(service)["connection_id"]
    graph = {"nodes": [
        _node("t", "trigger.webhook"),
        _node("s", "gmail.send", x=200, connection_id=conn, to="{{ $input.para }}", cc="jefe@empresa.cl",
              subject="", body="Hola {{ $input.nombre }}, ya revisamos tu factura.", reply_to_message_id="m1"),
    ], "edges": [{"id": "e", "source": "t", "target": "s"}]}
    result = _engine(service).run(graph, {"para": "Cliente <cliente@correo.cl>", "nombre": "Ana"})
    assert result["status"] == "completed", result
    sent = apis.sent[0]
    assert sent["threadId"] == "th-m1"
    mime = email.message_from_bytes(base64.urlsafe_b64decode(sent["raw"] + "=" * (-len(sent["raw"]) % 4)))
    assert mime["To"] == "cliente@correo.cl" and mime["Cc"] == "jefe@empresa.cl"
    assert mime["Subject"] == "Re: Consulta factura"
    assert mime["In-Reply-To"] == "<m1@mail.correo.cl>"
    assert mime["References"] == "<previo@mail.correo.cl> <m1@mail.correo.cl>"
    assert "Hola Ana" in mime.get_payload(decode=True).decode()
    output = result["trace"][1]["output"]
    assert output["message_id"] == "sent-1" and output["mode"] == "send"


def test_gmail_send_rejects_header_injection_and_bad_addresses(env) -> None:
    apis = FakeApis()
    service = _service(apis)
    conn = _connect_gmail(service)["connection_id"]
    graph = {"nodes": [_node("s", "gmail.send", connection_id=conn, to="no-es-correo", subject="x", body="y")], "edges": []}
    result = _engine(service).run(graph, {})
    assert result["status"] == "failed" and "Direccion no valida" in result["trace"][0]["error"]
    graph["nodes"][0]["config"].update(to="a@b.cl", subject="Hola\r\nBcc: espia@x.cl", mode="draft")
    result = _engine(service).run(graph, {})
    assert result["status"] == "completed"
    draft = apis.sent[-1]
    mime = email.message_from_bytes(base64.urlsafe_b64decode(draft["raw"] + "=" * (-len(draft["raw"]) % 4)))
    assert mime["Bcc"] is None and "\n" not in mime["Subject"]


def test_gmail_search_parses_messages_and_caps_results(env) -> None:
    apis = FakeApis()
    apis.messages = {"a": _gmail_message("a"), "b": _gmail_message("b", subject="Otro")}
    service = _service(apis)
    conn = _connect_gmail(service)["connection_id"]
    graph = {"nodes": [_node("s", "gmail.search", connection_id=conn, query="is:unread", max_results=500, include_body=True, body_max_chars=200)], "edges": []}
    result = _engine(service).run(graph, {})
    output = result["trace"][0]["output"]
    assert output["count"] == 2
    first = output["messages"][0]
    assert {"id", "threadId", "from", "to", "subject", "snippet", "date", "labels", "body_text"} <= set(first)
    assert first["snippet"] == "Necesito el pedido & factura" and first["body_text"] == "Necesito el pedido hoy"
    list_call = next(req for req in apis.calls if req.url.path.endswith("/messages") and req.method == "GET")
    assert list_call.url.params["maxResults"] == "50" and list_call.url.params["q"] == "is:unread"


def test_gmail_label_resolves_names_and_marks_read(env) -> None:
    apis = FakeApis()
    service = _service(apis)
    conn = _connect_gmail(service)["connection_id"]
    graph = {"nodes": [_node("l", "gmail.label", connection_id=conn, message_id="m9", add_labels="Clientes, starred", mark_as="read")], "edges": []}
    output = _engine(service).run(graph, {})["trace"][0]["output"]
    assert output["added"] == ["Label_7", "STARRED"] and output["removed"] == ["UNREAD"]


# --------------------------------------------------------------- errores


def test_node_error_mapping_is_readable_and_retryable_when_it_should(env) -> None:
    apis = FakeApis()
    service = _service(apis)
    conn = _connect_gmail(service)["connection_id"]
    graph = {"nodes": [_node("g", "gmail.get", connection_id=conn, message_id="m1", retries=2)], "edges": []}
    apis.gmail_status = 403
    entry = _engine(service).run(graph, {})["trace"][0]
    # Un 403 no se reintenta y orienta a ampliar los permisos de la conexion.
    assert "no otorgo el permiso" in entry["error"] and "Ampliar permisos" in entry["error"] and entry["attempts"] == 1
    apis.gmail_status, apis.gmail_headers = 429, {"Retry-After": "12"}
    entry = _engine(service).run(graph, {})["trace"][0]
    assert entry["attempts"] == 3 and "reintenta en 12 s" in entry["error"] and entry["output"]["retry_after_s"] == 12
    apis.gmail_status, apis.gmail_headers = 401, {}
    entry = _engine(service).run(graph, {})["trace"][0]
    assert "expiro o fue revocada" in entry["error"]
    assert service.store.get_connection(conn)["status"] == "error"

    slack_conn = _connect_slack(service)["connection_id"]
    apis.slack_error = "not_in_channel"
    graph = {"nodes": [_node("p", "slack.post_message", connection_id=slack_conn, channel="C0SOPORTE1", text="hola")], "edges": []}
    entry = _engine(service).run(graph, {})["trace"][0]
    assert "invitalo con /invite" in entry["error"]
    apis.slack_error = "invalid_auth"
    entry = _engine(service).run(graph, {})["trace"][0]
    assert "Slack expiro o fue revocada" in entry["error"]
    other = FlowEngine(FlowServices(company_id="otra", org_id=ORG, user_id=USER, connections=service), sleep=lambda _: None)
    assert "no existe en esta organizacion" in other.run(graph, {})["trace"][0]["error"]


def test_slack_post_resolves_channel_name_and_threads(env) -> None:
    apis = FakeApis()
    service = _service(apis)
    conn = _connect_slack(service)["connection_id"]
    graph = {"nodes": [_node("p", "slack.reply_thread", connection_id=conn, channel="#soporte", text="Respuesta", thread_ts="1700.01",
                             blocks='[{"type":"section","text":{"type":"mrkdwn","text":"*hola*"}}]')], "edges": []}
    result = _engine(service).run(graph, {})
    assert result["status"] == "completed", result
    assert apis.slack_posts[0]["channel"] == "C0SOPORTE1" and apis.slack_posts[0]["thread_ts"] == "1700.01"
    assert apis.slack_posts[0]["blocks"][0]["type"] == "section"


# -------------------------------------------------------- Gmail incremental


def test_gmail_history_incremental_with_dedupe_and_expired_reset(env) -> None:
    apis = FakeApis()
    service = _service(apis)
    conn = _connect_gmail(service)["connection_id"]
    runs: list[tuple[str, dict]] = []
    runtime = TriggerRuntime(service, lambda reg, payload: runs.append((reg["flow_id"], payload)) or {"status": "completed"}, inline=True)
    graph = {"nodes": [_node("tg", "trigger.gmail", connection_id=conn, query="is:unread"),
                       _node("e", "logic.end", x=200, response={"asunto": "{{ $input.subject }}"})],
             "edges": [{"id": "x", "source": "tg", "target": "e"}]}
    sync = runtime.sync_flow(flow_id="f1", company_id=COMPANY, org_id=ORG, user_id=USER, version=3, graph=graph, skills={}, active=True)
    assert sync["active"] and sync["registered"][0]["provider"] == "gmail" and not sync["warnings"]
    assert service.store.get_connection(conn)["gmail_history_id"] == "100"  # linea base, sin backfill

    calls_before = len(apis.calls)
    assert runtime.poll_gmail_connection(conn) == 0  # sin cambios: una sola llamada barata
    assert len(apis.calls) - calls_before == 1

    apis.messages = {"m1": _gmail_message("m1"), "m2": _gmail_message("m2", labels=["SENT"])}
    apis.history = [{"id": "101", "messagesAdded": [{"message": {"id": "m1", "labelIds": ["INBOX", "UNREAD"]}}]},
                    {"id": "102", "messagesAdded": [{"message": {"id": "m2", "labelIds": ["SENT"]}}]}]
    apis.history_id = "102"
    apis.search_ids = ["m1"]
    assert runtime.poll_gmail_connection(conn) == 1
    assert runs[0][0] == "f1" and runs[0][1]["subject"] == "Pedido urgente" and runs[0][1]["message_id"] == "m1"
    assert set(runs[0][1]) == {"message_id", "thread_id", "from", "to", "subject", "snippet", "body_text", "date", "labels"}
    assert service.store.get_connection(conn)["gmail_history_id"] == "102"

    # El mismo mensaje reaparece en el historial: no se vuelve a ejecutar.
    service.store.update_connection(conn, gmail_history_id="100")
    assert runtime.poll_gmail_connection(conn) == 0 and len(runs) == 1

    apis.history_expired = True
    apis.history_id = "500"
    assert runtime.poll_gmail_connection(conn) == 0
    assert service.store.get_connection(conn)["gmail_history_id"] == "500"
    reg = service.store.list_registrations(flow_id="f1")[0]
    assert "expiro" in reg["last_error"]

    # Despublicar desactiva el registro: ya no hay llamadas.
    runtime.sync_flow(flow_id="f1", company_id=COMPANY, org_id=ORG, user_id=USER, version=3, graph=None, skills={}, active=False)
    calls_before = len(apis.calls)
    assert runtime.poll_all() == 0 and len(apis.calls) == calls_before


def test_trigger_sync_warns_on_missing_or_foreign_connection(env) -> None:
    service = _service(FakeApis())
    runtime = TriggerRuntime(service, lambda reg, payload: None, inline=True)
    graph = {"nodes": [_node("a", "trigger.slack"), _node("b", "trigger.gmail", connection_id="conn_inexistente")], "edges": []}
    sync = runtime.sync_flow(flow_id="f2", company_id=COMPANY, org_id=ORG, user_id=USER, version=1, graph=graph, skills={}, active=True)
    assert sync["active"] is False and len(sync["warnings"]) == 2


# -------------------------------------------------------------- Slack (API)


def _load_app(monkeypatch: pytest.MonkeyPatch, db_path: str):
    from fastapi.testclient import TestClient

    from clasificacion_langchain.api.app import create_app

    run_id = uuid4().hex
    temp_root = tempfile.gettempdir()
    monkeypatch.setenv("AUTH_SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("AI_ENGINE_ALLOW_UNSIGNED_INTERNAL", "true")  # rutas internas sin firma en tests
    monkeypatch.setenv("CHAT_AUTH_COMPAT_MODE", "false")
    monkeypatch.setenv("AGENTS_KNOWLEDGE_ROOT", f"{temp_root}/clasi_agents_knowledge_{run_id}")
    monkeypatch.setenv("AGENTS_INDEX_ROOT", f"{temp_root}/clasi_agents_index_{run_id}")
    monkeypatch.setenv("PERSISTENCE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)
    monkeypatch.setenv("AGENT_ORCHESTRATOR_USE_LLM", "false")
    monkeypatch.setenv("CONNECTOR_TRIGGERS_ENABLED", "0")
    for var in ("POSTGRES_DSN", "DATABASE_URL", "CHAT_SESSION_BACKEND", "DOC_STORAGE_BACKEND", "AI_ENGINE_SHARED_SECRET",
                "CHAT_AUDIT_BACKEND", "AGENT_FEEDBACK_BACKEND", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    app = create_app()
    return TestClient(app, base_url="http://testserver/api"), app.state.runtime


def _signed(body: bytes, ts: int | None = None, secret: str = SLACK_SECRET) -> dict[str, str]:
    stamp = str(int(time.time()) if ts is None else ts)
    signature = "v0=" + hmac.new(secret.encode(), b"v0:" + stamp.encode() + b":" + body, hashlib.sha256).hexdigest()
    return {"X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": signature, "Content-Type": "application/json"}


def test_slack_signature_verification_unit() -> None:
    body = b'{"type":"event_callback"}'
    headers = _signed(body, ts=1_700_000_000)
    ok, _ = verify_signature(signing_secret=SLACK_SECRET, timestamp=headers["X-Slack-Request-Timestamp"], body=body,
                             signature=headers["X-Slack-Signature"], now=1_700_000_100)
    assert ok
    ok, reason = verify_signature(signing_secret=SLACK_SECRET, timestamp=headers["X-Slack-Request-Timestamp"], body=body + b" ",
                                  signature=headers["X-Slack-Signature"], now=1_700_000_100)
    assert not ok and "invalida" in reason
    ok, reason = verify_signature(signing_secret=SLACK_SECRET, timestamp=headers["X-Slack-Request-Timestamp"], body=body,
                                  signature=headers["X-Slack-Signature"], now=1_700_000_000 + 301)
    assert not ok and "replay" in reason


def test_slack_events_endpoint_end_to_end(env, monkeypatch: pytest.MonkeyPatch) -> None:
    client, runtime = _load_app(monkeypatch, _tmp_db())
    apis = FakeApis()
    service = runtime.connection_service
    service.transport = apis.transport()
    from clasificacion_langchain.connectors.triggers import build_flow_runner

    runtime.trigger_runtime = TriggerRuntime(service, build_flow_runner(runtime), inline=True)
    internal = {"X-Company-Id": COMPANY, "X-Org-Id": ORG, "X-User-Id": USER, "X-Request-Id": "r1"}

    # Conexion real (OAuth simulado) via rutas internas.
    resp = client.post("/internal/ai/connections/slack/authorize-url", headers=internal,
                       json={"state": "s", "nonce": "nn", "redirect_uri": "http://localhost:8081/connections/oauth/slack/callback"})
    assert resp.status_code == 200 and resp.json()["authorization_url"].startswith("https://slack.com/oauth/v2/authorize")
    conn = client.post("/internal/ai/connections/slack/exchange", headers=internal,
                       json={"code": "c", "nonce": "nn", "redirect_uri": "http://localhost:8081/connections/oauth/slack/callback"}).json()
    listing = client.get("/internal/ai/connections", headers=internal).json()
    assert listing["items"][0]["account_label"] == "Acme · @asistente" and "access_token_enc" not in listing["items"][0]
    assert listing["providers"]["slack"]["configured"] is True
    other = dict(internal, **{"X-Company-Id": "otra"})
    assert client.get("/internal/ai/connections", headers=other).json()["items"] == []
    assert client.post(f"/internal/ai/connections/{conn['connection_id']}/test", headers=other).status_code == 404
    channels = client.get(f"/internal/ai/connections/{conn['connection_id']}/slack/channels", headers=internal).json()
    assert channels["channels"][0]["name"] == "soporte"

    graph = {"nodes": [_node("ts", "trigger.slack", connection_id=conn["connection_id"], events=["app_mention"]),
                       _node("e", "logic.end", x=200, response={"texto": "{{ $input.text_clean }}", "hilo": "{{ $input.reply_thread_ts }}"})],
             "edges": [{"id": "x", "source": "ts", "target": "e"}]}
    sync = client.put("/internal/ai/runtime/flows/flow-slack/triggers", headers=internal, json={"version": 2, "definition": json.dumps(graph), "skills": {}})
    assert sync.status_code == 200 and sync.json()["active"] is True

    # url_verification
    body = json.dumps({"type": "url_verification", "challenge": "abc123"}).encode()
    assert client.post("/webhooks/slack/events", content=body, headers=_signed(body)).json() == {"challenge": "abc123"}
    # firma invalida y replay
    assert client.post("/webhooks/slack/events", content=body, headers=_signed(body, secret="otra")).status_code == 401
    assert client.post("/webhooks/slack/events", content=body, headers=_signed(body, ts=int(time.time()) - 600)).status_code == 401

    event = {"type": "event_callback", "team_id": "T123", "event_id": "Ev1",
             "event": {"type": "app_mention", "user": "U1", "text": "<@UBOT> cual es el horario?", "channel": "C0SOPORTE1", "ts": "1700.5"}}
    body = json.dumps(event).encode()
    first = client.post("/webhooks/slack/events", content=body, headers=_signed(body)).json()
    assert first["handled"] is True
    retry = client.post("/webhooks/slack/events", content=body, headers={**_signed(body), "X-Slack-Retry-Num": "1"}).json()
    assert retry.get("duplicate") is True

    bot = {"type": "event_callback", "team_id": "T123", "event_id": "Ev2",
           "event": {"type": "app_mention", "user": "UBOT", "text": "<@UBOT> eco", "channel": "C0SOPORTE1", "ts": "1700.6"}}
    body = json.dumps(bot).encode()
    assert client.post("/webhooks/slack/events", content=body, headers=_signed(body)).json()["handled"] is False
    bot2 = dict(bot, event_id="Ev3", event={**bot["event"], "user": "U2", "bot_id": "B1", "ts": "1700.7"})
    body = json.dumps(bot2).encode()
    assert client.post("/webhooks/slack/events", content=body, headers=_signed(body)).json()["handled"] is False

    executions = client.get("/internal/ai/runtime/flows/flow-slack/executions", headers=internal).json()["items"]
    assert len(executions) == 1
    assert executions[0]["mode"] == "trigger" and executions[0]["origin"] == "trigger:slack" and executions[0]["version"] == 2
    detail = client.get(f"/internal/ai/runtime/flows/flow-slack/executions/{executions[0]['execution_id']}", headers=internal).json()
    assert detail["output"] == {"texto": "cual es el horario?", "hilo": "1700.5"}

    # Desconectar: revoca en Slack y marca revocada; el registro queda sin conexion valida.
    deleted = client.delete(f"/internal/ai/connections/{conn['connection_id']}", headers=internal).json()
    assert deleted["status"] == "revoked" and deleted["provider_revoked"] is True
    assert client.get("/internal/ai/connections", headers=internal).json()["items"] == []


def test_connection_routes_unconfigured_and_slack_without_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET", "SLACK_SIGNING_SECRET"):
        monkeypatch.delenv(var, raising=False)
    client, _runtime = _load_app(monkeypatch, _tmp_db())
    internal = {"X-Company-Id": COMPANY, "X-Org-Id": ORG, "X-User-Id": USER, "X-Request-Id": "r1"}
    resp = client.post("/internal/ai/connections/gmail/authorize-url", headers=internal, json={"state": "s", "nonce": "n", "redirect_uri": "http://x"})
    assert resp.status_code == 409 and "GOOGLE_CLIENT_ID" in resp.json()["detail"]
    providers = client.get("/internal/ai/connections", headers=internal).json()["providers"]
    assert providers["gmail"]["configured"] is False and providers["slack"]["missing_env"] == ["SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET"]
    assert client.post("/webhooks/slack/events", content=b"{}").status_code == 503


def test_slack_trigger_debug_uses_input_payload_as_event() -> None:
    graph = {"nodes": [_node("ts", "trigger.slack"), _node("e", "logic.end", x=200, response={"u": "{{ $input.user }}"})],
             "edges": [{"id": "x", "source": "ts", "target": "e"}]}
    engine = FlowEngine(FlowServices(company_id=COMPANY, org_id=ORG, user_id=USER), sleep=lambda _: None)
    result = engine.run(graph, {"event": {"type": "message", "channel_type": "im", "text": "hola", "user": "U9", "channel": "D1", "ts": "1.2"}})
    assert result["status"] == "completed" and result["output"] == {"u": "U9"}
    assert result["trace"][0]["output"]["event_kind"] == "direct_message"
    empty = engine.run(graph, {"text": "", "channel": ""})
    assert empty["status"] == "failed" and "text" in empty["error"]
