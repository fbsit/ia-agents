"""Tope de gasto mensual por agente: gasto desde la telemetria, estados, aviso unico, rutas y efecto en el chat."""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import pytest  # noqa: E402

from clasificacion_langchain.agents import service as service_module  # noqa: E402
from clasificacion_langchain.agents.repository import InMemoryAgentRepository  # noqa: E402
from clasificacion_langchain.agents.service import AgentService  # noqa: E402
from clasificacion_langchain.analytics.chat_telemetry import ChatTurnTelemetry, SqliteChatTelemetryStore  # noqa: E402
from clasificacion_langchain.rag.schemas import RAGAnswer  # noqa: E402
from clasificacion_langchain.usage import budget as budget_module  # noqa: E402
from clasificacion_langchain.usage.budget import BudgetService, BudgetSettings, BudgetStore, price_for  # noqa: E402


def _tmp() -> Path:
    path = Path(tempfile.gettempdir()) / f"budget_{uuid4().hex}"
    path.mkdir(parents=True)
    return path


def _agent(agent_id: str = "a1", company_id: str = "acme") -> SimpleNamespace:
    return SimpleNamespace(agent_id=agent_id, company_id=company_id, org_id="org-1")


def _turn(store: SqliteChatTelemetryStore, agent, *, model: str | None, prompt: int, completion: int, at_ms: int | None = None) -> None:
    store.record(ChatTurnTelemetry(
        company_id=agent.company_id, org_id=agent.org_id, agent_id=agent.agent_id, session_id="s", channel="api", origin=None,
        latency_ms=100, retrieval_ms=None, generation_ms=None, route="rag_llm", response_mode="llm",
        provider="openai" if model else None, model=model, prompt_tokens=prompt, completion_tokens=completion, llm_calls=[],
        sources_count=0, top_k=4, error=False, created_at_ms=at_ms,
    ))


def _services(tmp: Path) -> tuple[BudgetService, SqliteChatTelemetryStore]:
    telemetry = SqliteChatTelemetryStore(tmp / "db.sqlite")
    return BudgetService(BudgetStore(tmp / "db.sqlite"), telemetry), telemetry


def test_defaults_are_off_with_80_percent_warning_and_degrade() -> None:
    settings = BudgetSettings()
    assert (settings.enabled, settings.monthly_limit_usd, settings.warn_percent, settings.action) == (False, 50.0, 80, "degrade")
    service, _ = _services(_tmp())
    status = service.status(_agent())
    assert status["state"] == "ok" and status["spent_usd"] == 0 and status["settings"]["warn_percent"] == 80


def test_spend_is_priced_per_model_and_only_counts_this_month(monkeypatch) -> None:
    monkeypatch.delenv("LLM_PRICE_GPT_4O_MINI_IN", raising=False)
    service, telemetry = _services(_tmp())
    agent = _agent()
    _turn(telemetry, agent, model="gpt-4o-mini", prompt=1_000_000, completion=1_000_000)  # 0.15 + 0.60
    _turn(telemetry, agent, model="claude-sonnet-4-6-20250101", prompt=1_000_000, completion=0)  # snapshot con fecha: 3.00
    _turn(telemetry, agent, model=None, prompt=0, completion=0)  # extractivo: no suma
    _turn(telemetry, agent, model="modelo-raro", prompt=5_000, completion=5_000)  # sin precio
    _turn(telemetry, agent, model="gpt-4o-mini", prompt=9_000_000, completion=0, at_ms=int((time.time() - 40 * 86400) * 1000))  # otro mes
    _turn(telemetry, _agent(company_id="otra"), model="gpt-4o-mini", prompt=9_000_000, completion=0)  # otro tenant
    status = service.status(agent)
    assert status["spent_usd"] == pytest.approx(3.75)
    assert status["turns"] == 4 and status["llm_turns"] == 3
    assert status["unpriced_turns"] == 1 and status["unpriced_models"] == ["modelo-raro"]


def test_env_price_overrides_reference(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PRICE_GPT_4O_MINI_IN", "1")
    monkeypatch.setenv("LLM_PRICE_GPT_4O_MINI_OUT", "2")
    assert price_for("gpt-4o-mini") == (1.0, 2.0)
    monkeypatch.delenv("LLM_PRICE_GPT_4O_MINI_IN")
    assert price_for("gpt-4o-mini") == (0.15, 0.60)
    assert price_for("desconocido") is None


def test_states_and_single_notification_per_state(monkeypatch) -> None:
    events: list[tuple[str, str]] = []
    import clasificacion_langchain.operations.alerts as alerts

    monkeypatch.setattr(alerts, "record_event", lambda kind, detail=None: events.append((kind, detail or "")))
    service, telemetry = _services(_tmp())
    agent = _agent()
    service.save(agent, {"enabled": True, "monthly_limit_usd": 1.0})
    _turn(telemetry, agent, model="gpt-4o-mini", prompt=0, completion=1_400_000)  # 0.84 USD = 84%
    assert service.status(agent)["state"] == "warning"
    assert service.status(agent)["state"] == "warning"
    _turn(telemetry, agent, model="gpt-4o-mini", prompt=0, completion=500_000)  # 1.14 USD
    status = service.status(agent)
    assert status["state"] == "limit" and status["percent"] > 100
    service.status(agent)
    assert [kind for kind, _ in events] == ["budget_warning", "budget_limit"]
    service.save(agent, {"enabled": False})
    assert service.status(agent)["state"] == "ok"


def test_validation_and_partial_updates() -> None:
    service, _ = _services(_tmp())
    agent = _agent()
    for bad in ({"monthly_limit_usd": 0}, {"warn_percent": 100}, {"action": "borrar"}, {"block_message": "x" * 501}):
        with pytest.raises(ValueError):
            service.save(agent, bad)
    saved = service.save(agent, {"enabled": True, "monthly_limit_usd": 20})
    saved = service.save(agent, {"action": "block"})  # no pisa lo anterior
    assert saved["settings"]["monthly_limit_usd"] == 20 and saved["settings"]["enabled"] and saved["settings"]["action"] == "block"
    assert service.status(_agent(company_id="otra"))["settings"]["enabled"] is False  # mismo id, otro tenant


# ------------------------------------------------------------------ efecto en el chat


def _chat_service(tmp: Path, monkeypatch, budget_state: str, action: str):
    service = AgentService(repository=InMemoryAgentRepository(), knowledge_root=tmp / "knowledge", index_root=tmp / "index")
    agent = service.create_agent(org_id="org-1", company_id="acme", name="Agente", objective="Responder consultas de clientes",
                                 tone="cercano", description="", rag_backend="tfidf", generation_provider="auto",
                                 use_openai_generation=True, openai_model="gpt-4o-mini")
    service.budget_service = SimpleNamespace(check=lambda _agent: (budget_state, BudgetSettings(enabled=True, action=action)))
    seen: dict = {}
    monkeypatch.setattr(service_module, "build_remote_generator", lambda **kwargs: object())

    def fake_resolve(self, **kwargs):
        seen["use_openai"] = kwargs["use_openai"]
        return RAGAnswer(answer="respuesta", company_id="acme", sources=[], retrieved_chunks=[]), "stub"

    monkeypatch.setattr(AgentService, "_resolve_chat_response", fake_resolve)
    return service, agent, seen


def test_chat_uses_llm_below_the_limit(monkeypatch) -> None:
    service, agent, seen = _chat_service(_tmp(), monkeypatch, "warning", "degrade")
    service.chat(agent, "hola, ¿qué horario tienen?", company_id="acme", session_id="s1")
    assert seen["use_openai"] is True


def test_chat_degrades_to_no_llm_at_the_limit(monkeypatch) -> None:
    service, agent, seen = _chat_service(_tmp(), monkeypatch, "limit", "degrade")
    answer = service.chat(agent, "¿qué horario tienen?", company_id="acme", session_id="s1")
    assert seen["use_openai"] is False and answer.answer == "respuesta"


def test_chat_blocks_with_message_at_the_limit(monkeypatch) -> None:
    service, agent, seen = _chat_service(_tmp(), monkeypatch, "limit", "block")
    answer = service.chat(agent, "¿qué horario tienen?", company_id="acme", session_id="s1")
    assert seen == {} and answer.route == "budget_limit" and answer.answer == budget_module.DEFAULT_BLOCK_MESSAGE


# ---------------------------------------------------------------- gasto fuera del chat, pausa del LLM, limpieza
def _fake_call(model: str, prompt: int, completion: int, purpose: str = "generation") -> None:
    from clasificacion_langchain.analytics.llm_usage import record_llm_result

    record_llm_result(purpose=purpose, provider="openai", requested_model=model,
                      result={"model": model, "usage": {"prompt_tokens": prompt, "completion_tokens": completion}}, started_at=time.perf_counter())


def test_non_chat_spend_counts_in_the_budget() -> None:
    from clasificacion_langchain.analytics.llm_usage import record_embedding_result

    service, telemetry = _services(_tmp())
    budget_module.configure(service)
    try:
        agent = _agent()
        _turn(telemetry, agent, model="gpt-4o-mini", prompt=1_000_000, completion=0)  # 0.15 de chat
        with budget_module.agent_spend(agent, "reindex"):
            record_embedding_result(provider="openai", requested_model="text-embedding-3-small",
                                    result={"model": "text-embedding-3-small", "usage": {"prompt_tokens": 5_000_000}},
                                    started_at=time.perf_counter())  # 0.10
        with budget_module.agent_spend(agent, "evaluation"):
            _fake_call("gpt-4o", 100_000, 10_000)  # 0.25 + 0.10
        status = service.status(agent)
        assert status["chat_spent_usd"] == pytest.approx(0.15)
        assert status["other_spent_usd"] == {"evaluation": pytest.approx(0.35), "reindex": pytest.approx(0.10)}
        assert status["spent_usd"] == pytest.approx(0.60)
    finally:
        budget_module.configure(None)


def test_spend_scope_inside_a_chat_turn_does_not_double_count() -> None:
    from clasificacion_langchain.analytics.llm_usage import turn_usage

    service, _ = _services(_tmp())
    budget_module.configure(service)
    try:
        agent = _agent()
        with turn_usage() as chat_turn:
            with budget_module.agent_spend(agent, "memory"):
                _fake_call("gpt-4o-mini", 1000, 100)
        assert len(chat_turn.llm_calls) == 1  # lo cuenta el turno de chat
        assert service.status(agent)["other_spent_usd"] == {}
    finally:
        budget_module.configure(None)


def test_chat_inside_a_spend_scope_keeps_its_own_turn() -> None:
    from clasificacion_langchain.analytics.llm_usage import current_turn, turn_usage

    service, _ = _services(_tmp())
    budget_module.configure(service)
    try:
        agent = _agent()
        with budget_module.agent_spend(agent, "evaluation"):
            outer = current_turn()
            with turn_usage() as chat_turn:  # p. ej. una evaluacion que llama a chat()
                _fake_call("gpt-4o-mini", 1000, 100)
            assert chat_turn is not outer and outer.llm_calls == []
        assert service.status(agent)["other_spent_usd"] == {}
    finally:
        budget_module.configure(None)


def test_degraded_turn_pauses_commerce_and_intent_llm(monkeypatch) -> None:
    from clasificacion_langchain.commerce.infrastructure.llm_json import call_openai_json
    from clasificacion_langchain.settings.llm_keys import is_llm_paused

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    service, agent, seen = _chat_service(_tmp(), monkeypatch, "limit", "degrade")
    original = AgentService._resolve_chat_response

    def capture(self, **kwargs):
        seen["paused"] = is_llm_paused()
        seen["commerce_llm"] = call_openai_json(messages=[{"role": "user", "content": "x"}], temperature=0, timeout_seconds=1)
        return original(self, **kwargs)

    monkeypatch.setattr(AgentService, "_resolve_chat_response", capture)
    service.chat(agent, "quiero 2 cafes", company_id="acme", session_id="s1")
    assert seen["paused"] is True and seen["commerce_llm"] is None and seen["use_openai"] is False
    assert is_llm_paused() is False


def test_deleting_an_agent_removes_its_budget_and_spend() -> None:
    tmp = _tmp()
    store = BudgetStore(tmp / "db.sqlite")
    agent = _agent()
    store.save(agent, BudgetSettings(enabled=True))
    store.add_spend(agent, "reindex", [("text-embedding-3-small", 1, 100, 0)])
    service = AgentService(repository=InMemoryAgentRepository(), knowledge_root=tmp / "knowledge", index_root=tmp / "index")
    real = service.create_agent(org_id="org-1", company_id="acme", name="Agente", objective="Responder consultas de clientes",
                                tone="cercano", description="", rag_backend="tfidf", generation_provider="auto",
                                use_openai_generation=False, openai_model="gpt-4o-mini")
    store.save(real, BudgetSettings(enabled=True))
    store.add_spend(real, "reindex", [("text-embedding-3-small", 1, 100, 0)])
    service.agent_deleted_hooks = (store.delete_agent,)
    service.delete_agent(real)
    assert store.spend_rows(real, 0) == [] and store.get(real).enabled is False
    assert len(store.spend_rows(agent, 0)) == 1  # otro agente no se toca
