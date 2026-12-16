from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import pytest  # noqa: E402

from clasificacion_langchain.api.support.presenters import settings_payload  # noqa: E402
from clasificacion_langchain.rag.embeddings import OpenAIEmbeddingClient  # noqa: E402
from clasificacion_langchain.rag.generation import build_remote_generator  # noqa: E402
from clasificacion_langchain.settings.llm_keys import (  # noqa: E402
    env_key,
    key_source,
    platform_key_allowed,
    resolve_api_key,
    tenant_scope,
)
from clasificacion_langchain.settings.service import TenantLlmSettings  # noqa: E402


@pytest.fixture(autouse=True)
def _platform_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-plataforma")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-plataforma")
    monkeypatch.delenv("LLM_PLATFORM_KEY_FALLBACK", raising=False)


@pytest.mark.parametrize(
    ("value", "company", "expected"),
    [
        (None, "acme", False),
        ("false", "acme", False),
        ("true", "acme", True),
        ("*", "otra", True),
        ("acme, mia", "mia", True),
        ("acme,mia", "otra", False),
        ("acme", "", False),
    ],
)
def test_platform_key_allowed(monkeypatch, value, company, expected):
    if value is not None:
        monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", value)
    assert platform_key_allowed(company) is expected


def test_tenant_key_always_wins_and_platform_key_needs_permission(monkeypatch):
    assert resolve_api_key("openai", "sk-tenant", "acme") == "sk-tenant"
    assert resolve_api_key("openai", None, "acme") is None
    assert key_source("openai", None, "acme") == "none"
    monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", "acme")
    assert resolve_api_key("openai", None, "acme") == "sk-plataforma"
    assert resolve_api_key("anthropic", "", "otra") is None
    assert key_source("openai", None, "acme") == "env"


def test_low_level_env_fallback_is_blocked_inside_a_tenant_turn(monkeypatch):
    # Fuera de un turno (CLI, scripts) la clave del entorno sigue disponible.
    assert env_key("openai") == "sk-plataforma"
    with tenant_scope("acme"):
        assert env_key("openai") == ""
        assert build_remote_generator(model="gpt-4o-mini") is None
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            OpenAIEmbeddingClient(model="text-embedding-3-small").embed_texts(["hola"])
    monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", "acme")
    with tenant_scope("acme"):
        assert env_key("anthropic") == "sk-ant-plataforma"
        assert build_remote_generator(model="gpt-4o-mini") is not None
    with tenant_scope("otra"):
        assert env_key("openai") == ""
    assert env_key("openai") == "sk-plataforma"


def test_settings_payload_hides_platform_key_unless_allowed(monkeypatch):
    settings = TenantLlmSettings(
        company_id="acme",
        generation_provider="auto",
        openai_model="gpt-4o-mini",
        anthropic_model="claude-sonnet-4-6",
        openai_api_key="",
        anthropic_api_key="",
        updated_at=datetime.now(UTC),
    )
    payload = settings_payload(settings)
    assert payload.has_openai_api_key is False
    assert payload.openai_key_source == "none"
    assert payload.openai_api_key_masked is None

    monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", "acme")
    payload = settings_payload(settings)
    assert payload.has_openai_api_key is True
    assert payload.openai_key_source == "env"
