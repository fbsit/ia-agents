"""Cache de prompts: marcas de Anthropic, registro de tokens cacheados y su precio en el tope de gasto."""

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

from clasificacion_langchain import llm_cache  # noqa: E402
from clasificacion_langchain.agents.tool_agent import AnthropicToolClient, build_system_prompt  # noqa: E402
from clasificacion_langchain.analytics.chat_telemetry import ChatTurnTelemetry, SqliteChatTelemetryStore  # noqa: E402
from clasificacion_langchain.analytics.llm_usage import record_llm_result, turn_usage  # noqa: E402
from clasificacion_langchain.usage.budget import BudgetService, BudgetStore, turn_cost  # noqa: E402


def test_anthropic_system_marks_only_the_fixed_part(monkeypatch) -> None:
    system = build_system_prompt(objective="Vender", tone="cercano", system_rules="", context_block="Horario 9 a 18", tools=[])
    blocks = llm_cache.anthropic_system(system)
    assert isinstance(blocks, list) and len(blocks) == 2
    assert blocks[0]["cache_control"] == {"type": "ephemeral"} and "Vender" in blocks[0]["text"]
    assert "cache_control" not in blocks[1] and blocks[1]["text"].startswith("Conocimiento recuperado:") and "Horario" in blocks[1]["text"]
    assert "".join(block["text"] for block in blocks) == system
    monkeypatch.setenv("LLM_PROMPT_CACHE", "false")
    assert llm_cache.anthropic_system(system) == system


def test_last_message_gets_a_breakpoint_without_mutating_history() -> None:
    history = [{"role": "user", "content": "hola"}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}]
    marked = llm_cache.anthropic_mark_last_message(history)
    assert marked[-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in history[-1]["content"][-1]
    assert llm_cache.anthropic_mark_last_message([{"role": "user", "content": "x"}])[0]["content"][0]["cache_control"]


def test_anthropic_tool_client_sends_cache_markers() -> None:
    import httpx

    seen: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        import json

        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"model": "claude-sonnet-4-6", "content": [{"type": "text", "text": "ok"}],
                                         "usage": {"input_tokens": 100, "output_tokens": 5, "cache_read_input_tokens": 2000}})

    client = AnthropicToolClient("k", "claude-sonnet-4-6", transport=httpx.MockTransport(handle))
    system = build_system_prompt(objective="x", tone="", system_rules="", context_block="", tools=[])
    with turn_usage() as usage:
        client.complete(system, [{"role": "user", "content": "hola"}], None)
    body = seen[0]
    assert body["system"][0]["cache_control"] and body["messages"][-1]["content"][0]["cache_control"]
    call = usage.llm_calls[0]
    assert call.prompt_tokens == 2100 and call.cached_tokens == 2000 and usage.cache_tokens() == (2000, 0)


def test_openai_cached_tokens_are_recorded() -> None:
    with turn_usage() as usage:
        record_llm_result(purpose="generation", provider="openai", requested_model="gpt-4o-mini", started_at=time.perf_counter(),
                          result={"model": "gpt-4o-mini", "usage": {"prompt_tokens": 3000, "completion_tokens": 10,
                                                                   "prompt_tokens_details": {"cached_tokens": 2048}}})
    assert usage.llm_calls[0].cached_tokens == 2048 and usage.cache_tokens() == (2048, 0)


def test_cached_tokens_are_cheaper_in_the_budget() -> None:
    # Anthropic: lectura 0.1x, escritura 1.25x. claude-sonnet-4-6 = 3 USD/M de entrada.
    assert turn_cost("claude-sonnet-4-6", 1_000_000, 0) == pytest.approx(3.0)
    assert turn_cost("claude-sonnet-4-6", 1_000_000, 0, cached=1_000_000) == pytest.approx(0.30)
    assert turn_cost("claude-sonnet-4-6", 1_000_000, 0, written=1_000_000) == pytest.approx(3.75)
    assert turn_cost("gpt-4o-mini", 1_000_000, 0, cached=1_000_000) == pytest.approx(0.075)
    assert turn_cost("modelo-sin-precio", 10, 10) is None

    tmp = Path(tempfile.gettempdir()) / f"cache_{uuid4().hex}"
    tmp.mkdir()
    telemetry = SqliteChatTelemetryStore(tmp / "db.sqlite")
    agent = SimpleNamespace(agent_id="a1", company_id="acme", org_id="o")
    telemetry.record(ChatTurnTelemetry(
        company_id="acme", org_id="o", agent_id="a1", session_id="s", channel="api", origin=None, latency_ms=10, retrieval_ms=None,
        generation_ms=None, route="tool_agent", response_mode="tools", provider="anthropic", model="claude-sonnet-4-6",
        prompt_tokens=1_000_000, completion_tokens=0, llm_calls=[], sources_count=0, top_k=4, error=False,
        cached_prompt_tokens=900_000, cache_write_tokens=0,
    ))
    status = BudgetService(BudgetStore(tmp / "db.sqlite"), telemetry).status(agent)
    assert status["spent_usd"] == pytest.approx(0.1 * 3.0 + 0.27, abs=1e-4)  # 100k a precio normal + 900k al 10%
