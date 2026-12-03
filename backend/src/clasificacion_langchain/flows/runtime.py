"""Conexion del motor de flujos con los servicios reales del AI engine."""

from __future__ import annotations

import json
import os
from typing import Any

from .engine import FlowServices
from clasificacion_langchain.settings.llm_keys import tenant_scope


class FlowRuntimeError(ValueError):
    pass


def normalize_skills(raw: Any) -> dict[str, dict[str, Any]]:
    """
    Normaliza las definiciones publicadas que envia el gateway:
    ``{skill_id: {"name", "version", "definition" (dict o JSON string)}}``.
    """
    skills: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return skills
    for skill_id, record in raw.items():
        if not isinstance(record, dict):
            continue
        definition = record.get("definition")
        if definition is None:
            definition = record.get("definition_json")
        if isinstance(definition, str):
            try:
                definition = json.loads(definition)
            except ValueError:
                definition = None
        skills[str(skill_id)] = {
            "name": record.get("name") or str(skill_id),
            "version": record.get("version"),
            "definition": definition if isinstance(definition, dict) else None,
        }
    return skills


def parse_graph_definition(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise FlowRuntimeError(f"graph_json no es JSON valido: {exc}") from exc
    return raw


def build_flow_services(
    runtime: Any,
    company_id: str,
    org_id: str,
    user_id: str,
    skills: dict[str, dict[str, Any]],
) -> FlowServices:
    agent_service = runtime.agent_service

    def agent_runner(agent_id: str, message: str, channel: str, session_id: str) -> dict[str, Any]:
        agent = agent_service.repository.get_agent(agent_id)
        if agent is None or agent.company_id != company_id or agent.org_id != org_id:
            from .nodes import NodeError

            raise NodeError("El agente no existe en esta organizacion", retryable=False)
        answer = agent_service.chat(
            agent=agent,
            message=message,
            company_id=company_id,
            session_id=session_id,
            external_user_id=user_id,
            channel=channel,
            origin="flow",
        )
        output: dict[str, Any] = {
            "agent_id": agent.agent_id,
            "agent_name": agent.name,
            "answer": answer.answer,
            "sources": list(answer.sources or []),
            "route": answer.route,
            "route_reason": answer.route_reason,
            "intent_label": answer.intent_label,
            "response_mode": answer.response_mode,
            "fallback_applied": answer.fallback_applied,
            "session_id": session_id,
        }
        if answer.retrieval_min_score is not None:
            output["retrieval_min_score"] = answer.retrieval_min_score
        if answer.products:
            output["products"] = answer.products
        return output

    def llm_runner(prompt: str) -> dict[str, Any]:
        from clasificacion_langchain.rag.generation import build_remote_generator

        openai_key = agent_service._tenant_openai_api_key(company_id)  # noqa: SLF001 - mismo resolver que el chat
        anthropic_key = agent_service._tenant_anthropic_api_key(company_id)  # noqa: SLF001
        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        with tenant_scope(company_id):
            generator = build_remote_generator(
                model=model,
                generation_provider=os.getenv("RAG_GENERATION_PROVIDER", "auto"),
                openai_api_key=openai_key,
                anthropic_api_key=anthropic_key,
            )
        if generator is None:
            from .nodes import NodeError

            raise NodeError("No hay proveedor LLM configurado para el tenant", retryable=False)
        with tenant_scope(company_id):
            text = generator.generate(query=prompt, chunks=[])
        return {"text": text, "provider": type(generator).__name__.replace("AnswerGenerator", "").lower(), "model": getattr(generator, "model", None)}

    return FlowServices(
        company_id=company_id,
        org_id=org_id,
        user_id=user_id,
        agent_runner=agent_runner,
        llm_runner=llm_runner,
        skills=skills,
        connections=getattr(runtime, "connection_service", None),
    )
