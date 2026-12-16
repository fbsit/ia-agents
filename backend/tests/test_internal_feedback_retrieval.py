"""Rutas internas (gateway Spring) de feedback y retrieval: mismo contrato que las rutas
autenticadas, tenant tomado de los headers firmados y aislamiento por company_id/org_id."""

from __future__ import annotations

import hashlib
import hmac
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))


def _load_app(monkeypatch: pytest.MonkeyPatch, *, shared_secret: str | None = None) -> TestClient:
    from clasificacion_langchain.api.app import create_app

    run_id = uuid4().hex
    temp_root = tempfile.gettempdir()
    monkeypatch.setenv("AUTH_SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("CHAT_AUTH_COMPAT_MODE", "false")
    monkeypatch.setenv("AGENTS_KNOWLEDGE_ROOT", f"{temp_root}/clasi_fb_knowledge_{run_id}")
    monkeypatch.setenv("AGENTS_INDEX_ROOT", f"{temp_root}/clasi_fb_index_{run_id}")
    monkeypatch.setenv("PERSISTENCE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(Path(temp_root) / f"internal_fb_{run_id}.db"))
    monkeypatch.setenv("AGENT_ORCHESTRATOR_USE_LLM", "false")
    for var in ("POSTGRES_DSN", "DATABASE_URL", "CHAT_SESSION_BACKEND", "DOC_STORAGE_BACKEND",
                "CHAT_AUDIT_BACKEND", "AGENT_FEEDBACK_BACKEND", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    if shared_secret:
        monkeypatch.setenv("AI_ENGINE_SHARED_SECRET", shared_secret)
        monkeypatch.delenv("AI_ENGINE_ALLOW_UNSIGNED_INTERNAL", raising=False)
    else:
        monkeypatch.delenv("AI_ENGINE_SHARED_SECRET", raising=False)
        monkeypatch.setenv("AI_ENGINE_ALLOW_UNSIGNED_INTERNAL", "true")
    return TestClient(create_app(), base_url="http://testserver/api")


def _setup_agent(client: TestClient) -> tuple[dict[str, str], str, str]:
    client.post("/auth/register", json={"email": "owner@fb.io", "password": "password123"})
    token = client.post("/auth/login", json={"email": "owner@fb.io", "password": "password123"}).json()["tokens"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    org = client.post("/orgs", headers=headers, json={"organization_name": "Org FB", "company_id": "org-fb"}).json()
    agent = client.post("/agents", headers=headers, json={
        "name": "Agente FB", "description": "prueba", "company_id": "org-fb", "rag_backend": "tfidf",
        "generation_provider": "auto", "use_openai_generation": False,
    }).json()
    internal = {"X-Company-Id": "org-fb", "X-Org-Id": org["org_id"], "X-User-Id": "u-test", "X-Request-Id": "r1"}
    return internal, agent["agent_id"], org["org_id"]


def test_internal_feedback_records_vote_and_returns_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _load_app(monkeypatch)
    internal, agent_id, _ = _setup_agent(client)

    body = {"rating": "up", "question": "horario?", "answer": "9 a 18", "sources": ["faq.md"], "comment": "bien"}
    response = client.post(f"/internal/ai/agents/{agent_id}/feedback", headers=internal, json=body)
    assert response.status_code == 200, response.text
    summary = response.json()
    assert summary["company_id"] == "org-fb"
    assert summary["agent_id"] == agent_id
    assert summary["feedback_total"] == 1
    assert summary["thumbs_up"] == 1
    assert summary["with_comment"] == 1

    down = client.post(f"/internal/ai/agents/{agent_id}/feedback", headers=internal,
                       json={"rating": "DOWN", "question": "q", "answer": "a", "expected_answer": "otra"})
    assert down.status_code == 200
    assert down.json()["thumbs_down"] == 1
    assert down.json()["with_expected_answer"] == 1

    # El resumen interno existente ve los mismos votos.
    summary = client.get(f"/internal/ai/agents/{agent_id}/feedback/summary", headers=internal).json()
    assert summary["feedback_total"] == 2

    invalid = client.post(f"/internal/ai/agents/{agent_id}/feedback", headers=internal,
                          json={"rating": "meh", "question": "q", "answer": "a"})
    assert invalid.status_code == 400


def test_internal_retrieval_compare_and_decisions(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _load_app(monkeypatch)
    internal, agent_id, _ = _setup_agent(client)

    compare = client.get(f"/internal/ai/agents/{agent_id}/retrieval/compare?since_days=7", headers=internal)
    assert compare.status_code == 200, compare.text
    payload = compare.json()
    assert payload["agent_id"] == agent_id
    assert payload["current_backend"] == "tfidf"
    assert payload["current"]["queries_total"] == 0

    assert client.get(f"/internal/ai/agents/{agent_id}/retrieval/decision-history", headers=internal).json() == []

    decision = {"decision": "mantener", "current_backend": "tfidf", "baseline_backend": "dense_openai",
                "reason": "TF-IDF responde con fuentes igual que dense", "score_delta": 0.02}
    saved = client.post(f"/internal/ai/agents/{agent_id}/retrieval/decision", headers=internal, json=decision)
    assert saved.status_code == 200, saved.text
    assert saved.json()["decision"] == "mantener"
    assert saved.json()["company_id"] == "org-fb"

    history = client.get(f"/internal/ai/agents/{agent_id}/retrieval/decision-history", headers=internal).json()
    assert [row["decision"] for row in history] == ["mantener"]

    bad = client.post(f"/internal/ai/agents/{agent_id}/retrieval/decision", headers=internal,
                      json={**decision, "current_backend": "inexistente"})
    assert bad.status_code == 400


def test_internal_feedback_and_retrieval_are_tenant_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _load_app(monkeypatch)
    internal, agent_id, _ = _setup_agent(client)
    other = {**internal, "X-Company-Id": "otra-empresa"}

    assert client.post(f"/internal/ai/agents/{agent_id}/feedback", headers=other,
                       json={"rating": "up", "question": "q", "answer": "a"}).status_code == 404
    assert client.get(f"/internal/ai/agents/{agent_id}/retrieval/compare", headers=other).status_code == 404
    assert client.get(f"/internal/ai/agents/{agent_id}/retrieval/decision-history", headers=other).status_code == 404
    assert client.post(f"/internal/ai/agents/{agent_id}/retrieval/decision", headers=other, json={
        "decision": "cambiar", "current_backend": "tfidf", "reason": "otro tenant no puede"}).status_code == 404


def test_internal_feedback_requires_gateway_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "s3cr3t-gateway"
    client = _load_app(monkeypatch, shared_secret=secret)
    internal, agent_id, org_id = _setup_agent(client)
    body = {"rating": "up", "question": "q", "answer": "a"}

    assert client.post(f"/internal/ai/agents/{agent_id}/feedback", headers=internal, json=body).status_code == 401

    timestamp = str(int(time.time()))
    canonical = "\n".join([timestamp, "org-fb", org_id, "u-test", "r1"])
    signed = {
        **internal,
        "X-Platform-Timestamp": timestamp,
        "X-Platform-Signature": hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest(),
    }
    assert client.post(f"/internal/ai/agents/{agent_id}/feedback", headers=signed, json=body).status_code == 200
