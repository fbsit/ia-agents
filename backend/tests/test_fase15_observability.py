"""Fase 15: auditoria de chat persistente, feedback persistente, telemetria real por turno
(uso de LLM leido del campo `usage` del proveedor) e historial persistente de flujos."""

from __future__ import annotations

import io
import json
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

from clasificacion_langchain.analytics import llm_usage  # noqa: E402
from clasificacion_langchain.analytics.chat_audit import (  # noqa: E402
    ChatAuditRecord,
    build_chat_audit_service_from_env,
)
from clasificacion_langchain.analytics.chat_telemetry import (  # noqa: E402
    ChatTurnTelemetry,
    SqliteChatTelemetryStore,
    aggregate_turns,
    model_prices,
)
from clasificacion_langchain.analytics.feedback_audit import (  # noqa: E402
    AgentFeedbackRecord,
    SqliteAgentFeedbackStore,
    build_agent_feedback_service_from_env,
)
from clasificacion_langchain.analytics.sqlite_chat_audit import SqliteChatAuditStore  # noqa: E402
from clasificacion_langchain.flows.execution_store import SqliteFlowExecutionStore, truncate_trace  # noqa: E402


def _tmp_db() -> str:
    return str(Path(tempfile.gettempdir()) / f"fase15_{uuid4().hex}.db")


# ---------------------------------------------------------------- uso de LLM


class _FakeHttpResponse(io.BytesIO):
    """Imita el objeto que devuelve urllib.request.urlopen (context manager con read())."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_openai_usage_is_read_from_provider_response() -> None:
    fake = {"model": "gpt-4o-mini-2024-07-18", "usage": {"prompt_tokens": 812, "completion_tokens": 96, "total_tokens": 908}}
    assert llm_usage.openai_usage(fake) == (812, 96)
    assert llm_usage.response_model(fake, "gpt-4o-mini") == "gpt-4o-mini-2024-07-18"
    # Sin usage: None, nunca una estimacion.
    assert llm_usage.openai_usage({"choices": []}) == (None, None)
    assert llm_usage.response_model({}, "gpt-4o-mini") == "gpt-4o-mini"


def test_anthropic_usage_includes_cache_tokens() -> None:
    fake = {"usage": {"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 20}}
    assert llm_usage.anthropic_usage(fake) == (120, 40)
    assert llm_usage.anthropic_usage({"usage": {"output_tokens": 5}}) == (None, 5)


def test_openai_generator_records_real_model_and_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    from clasificacion_langchain.rag import generation

    body = {
        "model": "gpt-4o-mini-2024-07-18",
        "choices": [{"message": {"content": "Hola desde OpenAI"}}],
        "usage": {"prompt_tokens": 321, "completion_tokens": 45},
    }
    monkeypatch.setattr(generation.request, "urlopen", lambda req, timeout=0: _FakeHttpResponse(json.dumps(body).encode()))
    generator = generation.OpenAIAnswerGenerator(model="gpt-4o-mini", api_key="sk-test")
    with llm_usage.turn_usage() as usage:
        text = generator.generate(query="hola", chunks=[])
    assert "Hola desde OpenAI" in text
    call = usage.generation_call()
    assert call is not None
    assert (call.provider, call.model, call.prompt_tokens, call.completion_tokens) == ("openai", "gpt-4o-mini-2024-07-18", 321, 45)
    assert usage.tokens() == (321, 45)


def test_anthropic_generator_records_usage_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    from clasificacion_langchain.rag import generation

    body = {
        "model": "claude-sonnet-4-6",
        "content": [{"type": "text", "text": "Respuesta Claude"}],
        "usage": {"input_tokens": 210, "output_tokens": 33},
    }
    monkeypatch.setattr(generation.request, "urlopen", lambda req, timeout=0: _FakeHttpResponse(json.dumps(body).encode()))
    generator = generation.AnthropicAnswerGenerator(model="claude-sonnet-4-6", api_key="k")
    with llm_usage.turn_usage() as usage:
        generator.generate(query="hola", chunks=[])
    assert usage.generation_call().provider == "anthropic"
    assert usage.tokens() == (210, 33)

    def _boom(req, timeout=0):
        raise generation.error.URLError("sin red")

    monkeypatch.setattr(generation.request, "urlopen", _boom)
    with llm_usage.turn_usage() as usage:
        with pytest.raises(RuntimeError):
            generator.generate(query="hola", chunks=[])
    # La llamada fallida queda registrada pero no cuenta como modelo usado ni tokens.
    assert usage.llm_calls and usage.llm_calls[0].ok is False
    assert usage.generation_call() is None
    assert usage.tokens() == (None, None)


def test_usage_outside_turn_is_ignored() -> None:
    llm_usage.record_llm_result(purpose="generation", provider="openai", requested_model="m", result={}, started_at=time.perf_counter())
    assert llm_usage.current_turn() is None


# ------------------------------------------------- auditoria y feedback SQLite


def test_sqlite_chat_audit_survives_restart_with_handoff_and_human_reply() -> None:
    path = _tmp_db()
    store = SqliteChatAuditStore(path)
    base = dict(company_id="acme", agent_id="ag1", session_id="s-1", channel="widget", intent_label="faq",
                route="rag", response_mode="answer", sources_count=2, used_llm=False, cached_response=False, latency_ms=120)
    store.record(ChatAuditRecord(user_message="hola", assistant_message="buenas", **base))
    store.record(ChatAuditRecord(user_message="quiero un humano", assistant_message="te derivo",
                                 workflow_action_type="human_handoff", **base))

    reopened = SqliteChatAuditStore(path)  # simula reinicio del proceso
    conversations = reopened.list_conversations(company_id="acme", agent_id="ag1")
    assert len(conversations) == 1
    assert conversations[0].status == "needs_human"
    assert conversations[0].message_count == 4
    assert reopened.add_human_message(company_id="acme", agent_id="ag1", session_id="s-1", message_text="hola, soy Ana") == "widget"
    assert reopened.set_conversation_status(company_id="acme", agent_id="ag1", session_id="s-1", status="human_active")

    again = SqliteChatAuditStore(path)
    messages = again.list_messages(company_id="acme", agent_id="ag1", session_id="s-1")
    assert [m.role for m in messages] == ["user", "assistant", "user", "assistant", "human_agent"]
    assert again.get_conversation_status(company_id="acme", agent_id="ag1", session_id="s-1") == "human_active"
    summary = again.summary(company_id="acme")
    assert summary[0].assistant_messages == 2


def test_default_backends_are_sqlite_when_persistence_is_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSISTENCE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", _tmp_db())
    monkeypatch.delenv("CHAT_AUDIT_BACKEND", raising=False)
    monkeypatch.delenv("AGENT_FEEDBACK_BACKEND", raising=False)
    assert isinstance(build_chat_audit_service_from_env().store, SqliteChatAuditStore)
    assert isinstance(build_agent_feedback_service_from_env().store, SqliteAgentFeedbackStore)
    monkeypatch.setenv("CHAT_AUDIT_BACKEND", "memory")
    assert type(build_chat_audit_service_from_env().store).__name__ == "InMemoryChatAuditStore"


def test_sqlite_feedback_survives_restart() -> None:
    path = _tmp_db()
    store = SqliteAgentFeedbackStore(path)
    store.record(AgentFeedbackRecord(company_id="acme", agent_id="ag1", rating="up", question="q", answer="a", sources=["x.md"]))
    store.record(AgentFeedbackRecord(company_id="acme", agent_id="ag1", rating="down", question="q2", answer="a2",
                                     sources=[], comment="falta detalle"))
    summary = SqliteAgentFeedbackStore(path).summary("acme", "ag1", since_days=1)
    assert (summary.feedback_total, summary.thumbs_up, summary.thumbs_down, summary.with_comment) == (2, 1, 1, 1)


# ---------------------------------------------------------------- telemetria


def _turn(**overrides) -> ChatTurnTelemetry:
    base = dict(company_id="acme", org_id="o1", agent_id="ag1", session_id="s", channel="widget", origin=None,
                latency_ms=100, retrieval_ms=5, generation_ms=None, route="rag", response_mode="answer",
                provider=None, model=None, prompt_tokens=None, completion_tokens=None, llm_calls=[],
                sources_count=2, top_k=4, error=False)
    base.update(overrides)
    return ChatTurnTelemetry(**base)


def test_telemetry_percentiles_mix_and_honest_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in [k for k in list(__import__("os").environ) if k.startswith("LLM_PRICE_")]:
        monkeypatch.delenv(key, raising=False)
    store = SqliteChatTelemetryStore(_tmp_db())
    now = int(time.time() * 1000)
    for i, latency in enumerate([100, 200, 300, 400, 1000]):
        store.record(_turn(latency_ms=latency, created_at_ms=now - 1000 * (i + 1)))
    store.record(_turn(latency_ms=50, error=True, error_type="RuntimeError", route=None, created_at_ms=now - 500))
    rows = store.fetch(company_id="acme", agent_id=None, since_ms=now - 3_600_000, until_ms=now + 1)
    result = aggregate_turns(rows, since_ms=now - 3_600_000, until_ms=now + 1, buckets=6, by_agent=True)
    assert result["count"] == 6 and result["errors"] == 1
    assert result["latency_ms"]["p50"] == 200 and result["latency_ms"]["p95"] == 1000
    # Extractivo: sin proveedor ni tokens -> None, no cero.
    assert result["tokens"] == {"prompt": None, "completion": None, "turns_with_usage": 0}
    assert result["llm_turns"] == 0 and result["cost"] is None
    assert sum(bucket["count"] for bucket in result["series"]) == 6
    assert result["by_agent"][0]["count"] == 6


def test_telemetry_cost_only_with_price_table(monkeypatch: pytest.MonkeyPatch) -> None:
    store = SqliteChatTelemetryStore(_tmp_db())
    now = int(time.time() * 1000)
    store.record(_turn(provider="openai", model="gpt-4o-mini-2024-07-18", prompt_tokens=1_000_000, completion_tokens=500_000,
                       created_at_ms=now - 10))
    monkeypatch.setenv("LLM_PRICE_GPT_4O_MINI_IN", "0.15")
    monkeypatch.setenv("LLM_PRICE_GPT_4O_MINI_OUT", "0.60")
    assert model_prices("gpt-4o-mini-2024-07-18") == (0.15, 0.60)
    rows = store.fetch(company_id="acme", agent_id="ag1", since_ms=now - 60_000, until_ms=now + 1)
    result = aggregate_turns(rows, since_ms=now - 60_000, until_ms=now + 1, buckets=1, by_agent=False)
    assert result["cost"]["total"] == pytest.approx(0.45)
    assert result["model_mix"][0]["model"] == "gpt-4o-mini-2024-07-18"
    assert result["tokens"]["prompt"] == 1_000_000


# ---------------------------------------------------------- historial de flujos


def test_flow_execution_store_persists_and_truncates() -> None:
    path = _tmp_db()
    store = SqliteFlowExecutionStore(path)
    big = "x" * 10_000
    result = {
        "execution_id": "exec_1", "status": "completed", "duration_ms": 42, "started_at": "2026-11-22T10:00:00Z",
        "output": {"answer": "ok"}, "order": ["t", "a"], "pending_node_ids": [], "error": None,
        "trace": [{"node_id": "t", "status": "success", "output": {"message": big}, "duration_ms": 1}],
    }
    store.record(company_id="acme", org_id="o1", flow_id="f1", version=0, mode="debug", result=result,
                 input_payload={"message": "hola"}, actor_user_id="u1", actor_email="demo@x.io", stop_after_node_id=None)
    reopened = SqliteFlowExecutionStore(path)
    items = reopened.list(company_id="acme", flow_id="f1")
    assert items[0]["version_label"] == "draft" and items[0]["actor_email"] == "demo@x.io"
    detail = reopened.get(company_id="acme", flow_id="f1", execution_id="exec_1")
    assert detail["trace_truncated"] is True
    assert len(detail["trace"][0]["output"]["message"]) < 2100
    assert reopened.get(company_id="otra", flow_id="f1", execution_id="exec_1") is None
    trace, cut = truncate_trace([{"node_id": "a", "status": "success"}])
    assert cut is False and trace[0]["node_id"] == "a"


# ------------------------------------------------- extremo a extremo (API real)


def _load_app(monkeypatch: pytest.MonkeyPatch, db_path: str):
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
    for var in ("POSTGRES_DSN", "DATABASE_URL", "CHAT_SESSION_BACKEND", "DOC_STORAGE_BACKEND", "AI_ENGINE_SHARED_SECRET",
                "CHAT_AUDIT_BACKEND", "AGENT_FEEDBACK_BACKEND", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return TestClient(create_app(), base_url="http://testserver/api")


def _setup_agent(client: TestClient, provider: str = "auto", use_llm: bool = False):
    client.post("/auth/register", json={"email": "owner@fase15.io", "password": "password123"})
    token = client.post("/auth/login", json={"email": "owner@fase15.io", "password": "password123"}).json()["tokens"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    org = client.post("/orgs", headers=headers, json={"organization_name": "Org F15", "company_id": "org-f15"}).json()
    agent = client.post("/agents", headers=headers, json={
        "name": "Agente F15", "description": "prueba", "company_id": "org-f15", "rag_backend": "tfidf",
        "generation_provider": provider, "use_openai_generation": use_llm,
    }).json()
    files = {"file": ("faq.md", b"Horario de soporte: lunes a viernes de 09:00 a 18:00.", "text/markdown")}
    assert client.post(f"/agents/{agent['agent_id']}/documents", headers=headers, files=files).status_code == 200
    internal = {"X-Company-Id": "org-f15", "X-Org-Id": org["org_id"], "X-User-Id": "u-test", "X-Request-Id": "r1"}
    return headers, internal, agent["agent_id"], org["org_id"]


def test_e2e_chat_persists_conversation_and_extractive_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _tmp_db()
    client = _load_app(monkeypatch, db_path)
    _headers, internal, agent_id, _org_id = _setup_agent(client)
    response = client.post(f"/internal/ai/agents/{agent_id}/chat", headers=internal,
                           json={"message": "Cual es el horario de soporte?", "top_k": 3, "session_id": "sess-e2e", "channel": "api"})
    assert response.status_code == 200, response.text

    summary = client.get(f"/internal/ai/agents/{agent_id}/telemetry/summary?days=1&buckets=4", headers=internal).json()
    assert summary["count"] == 1 and summary["errors"] == 0
    assert summary["llm_turns"] == 0 and summary["tokens"]["prompt"] is None
    assert summary["model_mix"][0]["provider"] is None
    assert summary["latency_ms"]["p50"] is not None
    tenant = client.get("/internal/ai/telemetry/summary?days=1", headers=internal).json()
    assert tenant["by_agent"][0]["agent_id"] == agent_id

    # "Reinicio": una app nueva sobre la misma base ve la conversacion y la telemetria.
    client2 = _load_app(monkeypatch, db_path)
    conversations = client2.get(f"/internal/ai/agents/{agent_id}/conversations", headers=internal).json()
    assert [c["session_id"] for c in conversations] == ["sess-e2e"]
    again = client2.get(f"/internal/ai/agents/{agent_id}/telemetry/summary?days=1", headers=internal).json()
    assert again["count"] == 1


def test_e2e_chat_with_llm_records_provider_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = _tmp_db()
    client = _load_app(monkeypatch, db_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k-test")
    monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", "true")  # instalacion de prueba: usa la clave de plataforma
    monkeypatch.setenv("RAG_GENERATION_PROVIDER", "anthropic")
    from clasificacion_langchain.rag import generation

    body = {"model": "claude-sonnet-4-6", "content": [{"type": "text", "text": "Soporte de 09:00 a 18:00."}],
            "usage": {"input_tokens": 400, "output_tokens": 20}}
    monkeypatch.setattr(generation.request, "urlopen", lambda req, timeout=0: _FakeHttpResponse(json.dumps(body).encode()))
    _headers, internal, agent_id, _org_id = _setup_agent(client, provider="anthropic", use_llm=True)
    response = client.post(f"/internal/ai/agents/{agent_id}/chat", headers=internal,
                           json={"message": "Cual es el horario de soporte?", "session_id": "sess-llm", "use_openai_generation": True})
    assert response.status_code == 200, response.text
    summary = client.get(f"/internal/ai/agents/{agent_id}/telemetry/summary?days=1", headers=internal).json()
    assert summary["llm_turns"] == 1
    assert summary["tokens"]["prompt"] == 400 and summary["tokens"]["completion"] == 20
    assert summary["model_mix"][0]["provider"] == "anthropic"
    assert summary["model_mix"][0]["model"] == "claude-sonnet-4-6"


def test_e2e_flow_debug_is_persisted_in_history(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _load_app(monkeypatch, _tmp_db())
    _headers, internal, _agent_id, _org_id = _setup_agent(client)
    graph = {
        "nodes": [
            {"id": "t", "type": "trigger.chat", "name": "Chat", "position": {"x": 0, "y": 0}, "config": {}},
            {"id": "e", "type": "logic.end", "name": "Fin", "position": {"x": 200, "y": 0},
             "config": {"response": {"answer": "{{ $input.message }}"}}},
        ],
        "edges": [{"id": "t-e", "source": "t", "target": "e"}],
    }
    run = client.post("/internal/ai/runtime/flows/debug", headers=internal,
                      json={"graph": graph, "input": {"message": "hola"}, "flow_id": "flow-x", "actor_email": "owner@fase15.io"})
    assert run.status_code == 200, run.text
    execution_id = run.json()["execution_id"]
    listing = client.get("/internal/ai/runtime/flows/flow-x/executions", headers=internal).json()
    assert listing["persisted"] is True
    assert listing["items"][0]["execution_id"] == execution_id
    assert listing["items"][0]["actor_email"] == "owner@fase15.io"
    detail = client.get(f"/internal/ai/runtime/flows/flow-x/executions/{execution_id}", headers=internal).json()
    assert detail["status"] == run.json()["status"]
    assert [entry["node_id"] for entry in detail["trace"]] == [entry["node_id"] for entry in run.json()["trace"]]
    other = dict(internal, **{"X-Company-Id": "otra-empresa"})
    assert client.get(f"/internal/ai/runtime/flows/flow-x/executions/{execution_id}", headers=other).status_code == 404
