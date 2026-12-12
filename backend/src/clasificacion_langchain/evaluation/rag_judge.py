"""Juez LLM para la evaluacion RAG: usa el proveedor/modelo/clave del tenant o agente.

Llamadas JSON (OpenAI response_format=json_object; Anthropic con instruccion de
solo-JSON) y embeddings text-embedding-3-small cuando hay clave OpenAI. Si solo
hay Anthropic, Answer Relevance usa similitud lexical (se informa en la corrida).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib import error, request

from clasificacion_langchain.analytics.llm_usage import record_llm_result
from clasificacion_langchain.evaluation.rag_metrics import lexical_vectors
from clasificacion_langchain.rag.embeddings import OpenAIEmbeddingClient


class EvalConfigError(Exception):
    """No hay proveedor LLM utilizable para juzgar."""


_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def _parse_json_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        match = _JSON_BLOCK.search(raw)
        if not match:
            raise RuntimeError("El juez no devolvio JSON") from None
        parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise RuntimeError("El juez devolvio un JSON que no es objeto")
    return parsed


@dataclass
class LlmJudge:
    provider: str  # openai | anthropic
    model: str
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    embedding_model: str = "text-embedding-3-small"
    timeout_seconds: int = 60
    prompt_tokens: int = 0
    completion_tokens: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def embedding_method(self) -> str:
        return f"openai:{self.embedding_model}" if self.openai_api_key else "lexical"

    def _add_usage(self, prompt: int, completion: int) -> None:
        with self._lock:
            self.prompt_tokens += int(prompt or 0)
            self.completion_tokens += int(completion or 0)

    def _post(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        req = request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", **headers},
        )
        try:
            with request.urlopen(req, timeout=self.timeout_seconds) as response:
                return json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")[:300]
            raise RuntimeError(f"Error HTTP {exc.code} del proveedor LLM: {detail}") from exc
        except error.URLError as exc:
            raise RuntimeError(f"No se pudo conectar con el proveedor LLM: {exc.reason}") from exc

    def json(self, task: str, system: str, user: str) -> dict[str, Any]:
        started_at = time.perf_counter()
        if self.provider == "anthropic":
            result = self._post(
                "https://api.anthropic.com/v1/messages",
                {
                    "model": self.model,
                    "max_tokens": 1200,
                    "temperature": 0,
                    "system": system,
                    "messages": [{"role": "user", "content": user}],
                },
                {"x-api-key": self.anthropic_api_key or "", "anthropic-version": "2023-06-01"},
            )
            usage = result.get("usage") or {}
            self._add_usage(usage.get("input_tokens", 0), usage.get("output_tokens", 0))
            record_llm_result(purpose="evaluation", provider="anthropic", requested_model=self.model, result=result, started_at=started_at)
            text = "".join(
                str(block.get("text", ""))
                for block in result.get("content", [])
                if isinstance(block, dict) and block.get("type") == "text"
            )
            return _parse_json_object(text)

        result = self._post(
            "https://api.openai.com/v1/chat/completions",
            {
                "model": self.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            {"Authorization": f"Bearer {self.openai_api_key}"},
        )
        usage = result.get("usage") or {}
        self._add_usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        record_llm_result(purpose="evaluation", provider="openai", requested_model=self.model, result=result, started_at=started_at)
        choices = result.get("choices") or []
        if not choices:
            raise RuntimeError("El proveedor LLM no devolvio respuestas")
        content = (choices[0].get("message") or {}).get("content") or ""
        return _parse_json_object(str(content))

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.openai_api_key:
            return lexical_vectors(texts)
        client = OpenAIEmbeddingClient(model=self.embedding_model, api_key=self.openai_api_key)
        vectors = client.embed_texts(texts)
        return [list(map(float, row)) for row in vectors]

    def ping(self) -> None:
        """Llamada minima para validar clave/conectividad antes de lanzar una corrida."""
        self.json("ping", 'Responde {"ok": true}. Solo JSON.', "ping")


def build_judge_for_agent(agent_service: Any, agent: Any) -> LlmJudge:
    """Resuelve proveedor, modelo y claves igual que el chat del agente."""
    company_id = agent.company_id
    provider = agent_service._resolve_generation_provider(agent=agent, company_id=company_id, provider_override=None)
    openai_key = agent_service._tenant_openai_api_key(company_id) or None
    anthropic_key = agent_service._tenant_anthropic_api_key(company_id) or None
    openai_model = agent_service._resolve_openai_model(
        company_id=company_id, model_override=None, agent_openai_model=agent.openai_model or ""
    )
    anthropic_model = agent_service._resolve_anthropic_model(
        company_id=company_id, provider=provider, model_override=None
    )
    override_model = os.getenv("RAG_EVAL_JUDGE_MODEL", "").strip()

    if provider == "anthropic" or (provider == "auto" and not openai_key and anthropic_key):
        if not anthropic_key:
            raise EvalConfigError(
                "No hay clave de Anthropic configurada para este tenant. Configura el proveedor LLM en "
                "Configuracion para poder evaluar."
            )
        return LlmJudge(
            provider="anthropic",
            model=override_model or anthropic_model,
            openai_api_key=openai_key,
            anthropic_api_key=anthropic_key,
        )

    if not openai_key:
        raise EvalConfigError(
            "No hay proveedor LLM configurado (falta OPENAI_API_KEY o ANTHROPIC_API_KEY del tenant). "
            "La evaluacion RAG necesita un LLM juez: configuralo en Configuracion > Proveedor LLM."
        )
    return LlmJudge(
        provider="openai",
        model=override_model or openai_model,
        openai_api_key=openai_key,
        anthropic_api_key=anthropic_key,
    )
