from __future__ import annotations

"""
Vistas de agente compartidas entre rutas autenticadas y rutas internas (gateway).

Cada helper recibe el agente ya resuelto/autorizado y devuelve el payload final,
de modo que ambos routers exponen exactamente el mismo contrato.
"""

import os

from fastapi import HTTPException

from clasificacion_langchain.agents.service import AgentValidationError
from clasificacion_langchain.agents.index_builds import build_payload
from clasificacion_langchain.analytics.feedback_audit import AgentFeedbackRecord
from clasificacion_langchain.api.schemas import (
    AgentIndexBuildPayload,
    AgentFeedbackCreatePayload,
    AgentFeedbackSummaryPayload,
    AgentIndexPayload,
    AgentIndexStatusPayload,
    AgentSetupStatusPayload,
    AgentSetupStepPayload,
    AgentWhatsAppValidationPayload,
    AgentWidgetConfigPayload,
    RagDecisionCreatePayload,
    RagDecisionRecordPayload,
    RetrievalComparisonPayload,
)
from clasificacion_langchain.api.support.presenters import (
    to_agent_feedback_summary_payload,
    to_rag_decision_record_payload,
    to_retrieval_comparison_payload,
)
from clasificacion_langchain.api.support.widget import (
    is_agent_whatsapp_config_ready,
    public_widget_rate_limit_max_requests,
    public_widget_rate_limit_window_seconds,
    public_widget_snippet,
    public_widget_token,
)

from ..runtime import RuntimeContainer


def whatsapp_webhook_url(base_url: str, agent_id: str) -> str:
    return f"{base_url.rstrip('/')}/internal/ai/agents/{agent_id}/channels/whatsapp/webhook"


def rebuild_index_payload(runtime: RuntimeContainer, agent) -> AgentIndexPayload:
    try:
        result = runtime.agent_service.rebuild_index(agent)
    except (AgentValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        # Falla del proveedor externo (p. ej. cuota de OpenAI embeddings) con backend explicito.
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return AgentIndexPayload(
        agent_id=agent.agent_id,
        backend=result.backend,
        total_documents=result.total_documents,
        total_chunks=result.total_chunks,
        companies=result.companies,
        index_path=str(result.index_path),
    )


def _index_builds(runtime: RuntimeContainer):
    service = getattr(runtime, "index_build_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="El reindexado asincrono no esta disponible")
    return service


def start_index_build_payload(runtime: RuntimeContainer, agent) -> AgentIndexBuildPayload:
    """Encola un reindexado (o devuelve el que ya esta en curso). La consola consulta el estado con el build_id."""
    return AgentIndexBuildPayload(**build_payload(_index_builds(runtime).start(agent)))


def index_build_payload(runtime: RuntimeContainer, agent, build_id: str) -> AgentIndexBuildPayload:
    build = _index_builds(runtime).get(agent, build_id)
    if build is None:
        raise HTTPException(status_code=404, detail="Reindexado no encontrado")
    return AgentIndexBuildPayload(**build_payload(build))


def index_status_payload(runtime: RuntimeContainer, agent) -> AgentIndexStatusPayload:
    documents = runtime.agent_service.list_documents(agent.agent_id)
    failed = [item for item in documents if item.status == "failed"]
    indexed = [item for item in documents if item.status == "indexed"]
    uploaded = [item for item in documents if item.status == "uploaded"]
    last_error = next((item.error_message for item in reversed(failed) if item.error_message), None)
    return AgentIndexStatusPayload(
        agent_id=agent.agent_id,
        has_index=runtime.agent_service.ensure_index_local(agent),
        indexed_at=agent.indexed_at.isoformat() if agent.indexed_at else None,
        documents_total=len(documents),
        documents_indexed=len(indexed),
        documents_failed=len(failed),
        documents_uploaded=len(uploaded),
        last_error=last_error,
        latest_build=_latest_build(runtime, agent),
        time_to_ready_ms=_time_to_ready(runtime, agent),
    )


def _time_to_ready(runtime: RuntimeContainer, agent) -> int | None:
    service = getattr(runtime, "index_build_service", None)
    return service.time_to_ready_ms(agent) if service is not None else None


def _latest_build(runtime: RuntimeContainer, agent) -> AgentIndexBuildPayload | None:
    service = getattr(runtime, "index_build_service", None)
    build = service.latest(agent) if service is not None else None
    return AgentIndexBuildPayload(**build_payload(build)) if build else None


def _whatsapp_connection_ready(agent) -> bool:
    """Conexion de WhatsApp del tenant asignada al agente (fase 24) con numero y token."""
    from clasificacion_langchain.channels.whatsapp_connections import get_service

    service = get_service()
    if service is None:
        return False
    try:
        row = service.store.by_agent(agent.agent_id)
        if row is None or row.get("company_id") != agent.company_id or not row.get("phone_number_id"):
            return False
        return bool((service.public(row).get("status") or {}).get("configured"))
    except Exception:  # noqa: BLE001 - el estado del setup nunca rompe por el canal
        return False


def setup_status_payload(runtime: RuntimeContainer, agent) -> AgentSetupStatusPayload:
    documents = runtime.agent_service.list_documents(agent.agent_id)
    indexed_documents = [item for item in documents if item.status == "indexed"]
    whatsapp_config = runtime.agent_service.get_whatsapp_channel_config(agent)
    whatsapp_ready = is_agent_whatsapp_config_ready(whatsapp_config) or _whatsapp_connection_ready(agent)
    steps = [
        AgentSetupStepPayload(
            id="agent",
            label="Agente base",
            description="El agente fue creado con identidad y configuracion inicial.",
            ready=True,
            href=f"/api/agents/{agent.agent_id}",
        ),
        AgentSetupStepPayload(
            id="documents",
            label="Conocimiento",
            description="Subi documentos operativos del agente.",
            ready=bool(documents),
            href=f"/api/agents/{agent.agent_id}/documents",
        ),
        AgentSetupStepPayload(
            id="index",
            label="Indexacion",
            description="Reconstrui el indice RAG del agente.",
            ready=agent.indexed_at is not None,
            href=f"/api/agents/{agent.agent_id}/index/status",
        ),
        AgentSetupStepPayload(
            id="channel_whatsapp",
            label="Canal WhatsApp",
            description="Conecta un numero de WhatsApp al agente (Canales) para publicar.",
            ready=whatsapp_ready,
            href=f"/api/agents/{agent.agent_id}/channels/whatsapp/config",
        ),
    ]
    ready_count = len([step for step in steps if step.ready])
    next_step = next((step for step in steps if not step.ready), None)
    return AgentSetupStatusPayload(
        agent_id=agent.agent_id,
        company_id=agent.company_id,
        agent_name=agent.name,
        rag_backend=agent.rag_backend,
        progress_percent=int((ready_count / max(len(steps), 1)) * 100),
        ready_to_publish=all(step.ready for step in steps),
        next_href=next_step.href if next_step else None,
        documents_total=len(documents),
        documents_indexed=len(indexed_documents),
        test_messages=0,
        steps=steps,
    )


def widget_config_payload(agent, base_url: str) -> AgentWidgetConfigPayload:
    widget_id = agent.agent_id
    token = public_widget_token(agent.agent_id, agent.company_id)
    return AgentWidgetConfigPayload(
        agent_id=agent.agent_id,
        widget_id=widget_id,
        endpoint_url=f"{base_url.rstrip('/')}/public/widget/chat",
        messages_stream_url=f"{base_url.rstrip('/')}/public/widget/chat/stream",
        widget_token=token,
        allowed_origins=["*"],
        rate_limit_window_seconds=public_widget_rate_limit_window_seconds(),
        rate_limit_max_requests=public_widget_rate_limit_max_requests(),
        snippet_html=public_widget_snippet(base_url.rstrip("/"), widget_id, token),
    )


def whatsapp_validation_payload(agent, config: dict[str, str | None], webhook_url: str) -> AgentWhatsAppValidationPayload:
    ready = is_agent_whatsapp_config_ready(config)
    return AgentWhatsAppValidationPayload(
        agent_id=agent.agent_id,
        company_id=agent.company_id,
        ready=ready,
        has_phone_number_id=bool((config.get("phone_number_id") or "").strip()),
        has_verify_token=bool((config.get("verify_token") or "").strip()),
        server_has_access_token=bool(os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()),
        company_map_ready=True,
        webhook_url=webhook_url,
        messages=[] if ready else ["Faltan phone_number_id o verify_token"],
    )


def record_feedback_payload(
    runtime: RuntimeContainer,
    agent,
    payload: AgentFeedbackCreatePayload,
) -> AgentFeedbackSummaryPayload:
    """Registra un voto (up/down) sobre una respuesta del agente y devuelve el resumen actualizado."""
    rating = payload.rating.strip().lower()
    if rating not in {"up", "down"}:
        raise HTTPException(status_code=400, detail="rating invalido")
    runtime.feedback_service.record(
        AgentFeedbackRecord(
            company_id=agent.company_id,
            agent_id=agent.agent_id,
            rating=rating,
            question=payload.question,
            answer=payload.answer,
            sources=payload.sources,
            comment=payload.comment,
            expected_answer=payload.expected_answer,
            session_id=payload.session_id,
            source_channel=payload.source_channel,
        )
    )
    summary = runtime.feedback_service.summary(agent.company_id, agent.agent_id)
    return to_agent_feedback_summary_payload(summary)


def retrieval_comparison_payload(runtime: RuntimeContainer, agent, since_days: int) -> RetrievalComparisonPayload:
    row = runtime.retrieval_audit_service.compare_agent_backends(
        company_id=agent.company_id,
        agent_id=agent.agent_id,
        current_backend=agent.rag_backend,
        since_days=since_days,
    )
    return to_retrieval_comparison_payload(row)


def save_rag_decision_payload(
    runtime: RuntimeContainer,
    agent,
    payload: RagDecisionCreatePayload,
) -> RagDecisionRecordPayload:
    try:
        row = runtime.agent_service.save_rag_decision(
            agent=agent,
            decision=payload.decision,
            current_backend=payload.current_backend,
            baseline_backend=payload.baseline_backend,
            reason=payload.reason,
            grounded_rate_delta=payload.grounded_rate_delta,
            fallback_rate_delta=payload.fallback_rate_delta,
            score_delta=payload.score_delta,
            latency_delta_ms=payload.latency_delta_ms,
        )
    except AgentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return to_rag_decision_record_payload(row)


def rag_decision_history_payload(runtime: RuntimeContainer, agent) -> list[RagDecisionRecordPayload]:
    try:
        rows = runtime.agent_service.list_rag_decision_history(agent)
    except AgentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return [to_rag_decision_record_payload(row) for row in rows]
