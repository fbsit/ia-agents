from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from clasificacion_langchain.agents.service import AgentDocumentNotFoundError, AgentValidationError
from clasificacion_langchain.api.schemas import (
    AgentCreatePayload,
    AgentChatRequestPayload,
    AgentChatResponsePayload,
    AgentDocumentPayload,
    AgentFeedbackCreatePayload,
    AgentFeedbackSummaryPayload,
    AgentIndexPayload,
    AgentIndexBuildPayload,
    AgentIndexStatusPayload,
    AgentPayload,
    AgentSetupStatusPayload,
    AgentWhatsAppConfigPayload,
    AgentWhatsAppConfigUpdatePayload,
    AgentWhatsAppValidationPayload,
    AgentWidgetConfigPayload,
    ConversationMessagePayload,
    ConversationReplyRequestPayload,
    ConversationReplyResponsePayload,
    ConversationStatusResponsePayload,
    ConversationSummaryPayload,
    InternalAgentDocumentUploadPayload,
    InternalFlowDebugRequestPayload,
    InternalRuntimeExecuteRequestPayload,
    InternalRuntimeExecuteResponsePayload,
    MediaTranscriptionRequestPayload,
    MediaTranscriptionPayload,
    AgentUpdatePayload,
    RagDecisionCreatePayload,
    RagDecisionRecordPayload,
    RetrievalComparisonPayload,
    TenantLlmSettingsPayload,
    TenantLlmSettingsUpdatePayload,
)
from clasificacion_langchain.channels.whatsapp_send import send_whatsapp_reply
from clasificacion_langchain.evaluation.rag_eval_service import (
    RagEvalNotFoundError,
    RagEvalValidationError,
    get_rag_evaluation_service,
)
from clasificacion_langchain.evaluation.rag_judge import EvalConfigError
from clasificacion_langchain.rag.index_map import build_index_map_from_path
from clasificacion_langchain.rag.index_map import empty_map as empty_index_map
from clasificacion_langchain.api.support.agent_views import (
    index_build_payload,
    index_status_payload,
    rag_decision_history_payload,
    rebuild_index_payload,
    start_index_build_payload,
    record_feedback_payload,
    retrieval_comparison_payload,
    save_rag_decision_payload,
    setup_status_payload,
    whatsapp_validation_payload,
    whatsapp_webhook_url,
    widget_config_payload,
)
from clasificacion_langchain.api.support.auth import require_internal_context
from clasificacion_langchain.api.support.presenters import (
    document_payload,
    settings_payload,
    to_agent_feedback_summary_payload,
    to_agent_payload,
    whatsapp_config_payload,
)
from clasificacion_langchain.api.support.media import transcribe_audio_bytes
from clasificacion_langchain.api.support.widget import public_widget_api_base_url_internal

from clasificacion_langchain.flows import FlowEngine, FlowValidationError, RunOptions, execute_single_skill
from clasificacion_langchain.flows.runtime import (
    FlowRuntimeError,
    build_flow_services,
    normalize_skills,
    parse_graph_definition,
)
from clasificacion_langchain.api.support.versioning import tracked

from ..dependencies import get_runtime
from ..runtime import RuntimeContainer


router = APIRouter(prefix="/internal/ai", tags=["internal"])


def _resolve_internal_agent(runtime: RuntimeContainer, company_id: str, org_id: str, agent_id: str):
    agent = runtime.agent_service.repository.get_agent(agent_id)
    if agent is None or agent.company_id != company_id or agent.org_id != org_id:
        raise HTTPException(status_code=404, detail="Agente no encontrado para el tenant")
    return agent


def internal_context(
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> tuple[str, str, str, str]:
    """Dependency: valida headers de gateway y devuelve (company_id, org_id, user_id, request_id)."""
    return require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )


def internal_agent(
    agent_id: str,
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
):
    """Dependency: agente resuelto y validado contra el tenant del gateway."""
    company_id, org_id, _, _ = context
    return _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id)


@router.post("/agents", response_model=AgentPayload)
def internal_create_agent(
    payload: AgentCreatePayload,
    request: Request,
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> AgentPayload:
    runtime = get_runtime(request)
    company_id, org_id, _, _ = require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )
    # La identidad viene firmada por platform-api, que es duena de las organizaciones.
    organization = runtime.tenancy_service.ensure_gateway_organization(org_id, company_id)
    if organization is None:
        raise HTTPException(status_code=400, detail="No se encontro la organizacion del tenant")

    agent = runtime.agent_service.create_agent(
        org_id=org_id,
        company_id=company_id,
        name=payload.name,
        objective=payload.objective,
        tone=payload.tone,
        description=payload.description,
        rag_backend=payload.rag_backend,
        generation_provider=payload.generation_provider,
        use_openai_generation=payload.use_openai_generation,
        openai_model=payload.openai_model or "gpt-4o-mini",
        clubhx_tenant_id=payload.clubhx_tenant_id,
        clubhx_shop_domain=payload.clubhx_shop_domain,
        clubhx_storefront_url=payload.clubhx_storefront_url,
    )
    return to_agent_payload(agent, 0)


@router.get("/agents", response_model=list[AgentPayload])
def internal_list_agents(
    request: Request,
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> list[AgentPayload]:
    runtime = get_runtime(request)
    company_id, org_id, _, _ = require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )
    rows = runtime.agent_service.list_agents_with_document_counts({org_id}, company_id=company_id)
    return [to_agent_payload(agent, count) for agent, count in rows]


@router.patch("/agents/{agent_id}", response_model=AgentPayload)
def internal_update_agent(
    agent_id: str,
    payload: AgentUpdatePayload,
    request: Request,
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> AgentPayload:
    runtime = get_runtime(request)
    company_id, org_id, user_id, _ = require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    updated = tracked(runtime, agent, "agent", user_id, lambda: runtime.agent_service.update_agent(
        agent,
        name=payload.name,
        objective=payload.objective,
        tone=payload.tone,
        description=payload.description,
        rag_backend=payload.rag_backend,
        generation_provider=payload.generation_provider,
        use_openai_generation=payload.use_openai_generation,
        openai_model=payload.openai_model,
        clubhx_tenant_id=payload.clubhx_tenant_id,
        clubhx_shop_domain=payload.clubhx_shop_domain,
        clubhx_storefront_url=payload.clubhx_storefront_url,
    ))
    return to_agent_payload(updated, len(runtime.agent_service.list_documents(updated.agent_id)))


@router.delete("/agents/{agent_id}", response_model=dict[str, str])
def internal_delete_agent(
    agent_id: str,
    request: Request,
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> dict[str, str]:
    runtime = get_runtime(request)
    company_id, org_id, _, _ = require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    removed = runtime.agent_service.delete_agent(agent)
    return {"status": "ok", "agent_id": removed.agent_id}


@router.get("/settings/llm", response_model=TenantLlmSettingsPayload)
def internal_get_llm_settings(
    request: Request,
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> TenantLlmSettingsPayload:
    runtime = get_runtime(request)
    company_id, _, _, _ = require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )
    return settings_payload(runtime.llm_settings_service.get(company_id))


@router.put("/settings/llm", response_model=TenantLlmSettingsPayload)
def internal_update_llm_settings(
    payload: TenantLlmSettingsUpdatePayload,
    request: Request,
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> TenantLlmSettingsPayload:
    runtime = get_runtime(request)
    company_id, _, _, _ = require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )
    settings = runtime.llm_settings_service.update(
        company_id=company_id,
        generation_provider=payload.generation_provider,
        openai_model=payload.openai_model,
        anthropic_model=payload.anthropic_model,
        openai_api_key=payload.openai_api_key,
        anthropic_api_key=payload.anthropic_api_key,
        clear_openai_api_key=payload.clear_openai_api_key,
        clear_anthropic_api_key=payload.clear_anthropic_api_key,
    )
    return settings_payload(settings)


@router.post("/agents/{agent_id}/chat", response_model=AgentChatResponsePayload)
def internal_agent_chat(
    agent_id: str,
    payload: AgentChatRequestPayload,
    request: Request,
    x_company_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_request_id: str | None = Header(default=None),
    x_platform_signature: str | None = Header(default=None),
    x_platform_timestamp: str | None = Header(default=None),
) -> AgentChatResponsePayload:
    runtime = get_runtime(request)
    company_id, _, user_id, _ = require_internal_context(
        x_company_id, x_org_id, x_user_id, x_request_id, x_platform_signature, x_platform_timestamp
    )
    agent = runtime.agent_service.repository.get_agent(agent_id)
    if agent is None or agent.company_id != company_id:
        raise HTTPException(status_code=404, detail="Agente no encontrado para el tenant")
    session_id = (payload.session_id or user_id).strip()
    from clasificacion_langchain.memory import MemorySubject

    answer = runtime.agent_service.chat(
        agent=agent,
        message=payload.message,
        company_id=company_id,
        top_k=payload.top_k,
        session_id=session_id,
        # Fase 21: en la consola (Playground) la persona es el usuario de consola autenticado.
        subject=MemorySubject("console", user_id, True),
        external_user_id=user_id,
        channel=payload.channel or "internal",
        use_openai=payload.use_openai_generation,
        generation_provider=payload.generation_provider,
        generation_model=payload.generation_model,
    )
    return AgentChatResponsePayload(
        agent_id=agent.agent_id,
        company_id=company_id,
        session_id=session_id,
        answer=answer.answer,
        sources=answer.sources,
        intent_label=answer.intent_label,
        route=answer.route,
        route_reason=answer.route_reason,
        response_mode=answer.response_mode,
        fallback_applied=answer.fallback_applied,
        retrieval_min_score=answer.retrieval_min_score,
        redirect_to=answer.redirect_to,
        workflow_action=answer.workflow_action,
        cart_action=answer.cart_action,
        cart_actions=answer.cart_actions,
        products=answer.products,
        pending_action=answer.pending_action,
        tool_calls=answer.tool_calls,
        display_blocks=answer.display_blocks,
        memory=answer.memory,
    )


# --- Documentos -----------------------------------------------------------


@router.get("/agents/{agent_id}/documents", response_model=list[AgentDocumentPayload])
def internal_list_documents(
    request: Request,
    agent=Depends(internal_agent),
) -> list[AgentDocumentPayload]:
    runtime = get_runtime(request)
    return [document_payload(item) for item in runtime.agent_service.list_documents(agent.agent_id)]


@router.post("/agents/{agent_id}/documents", response_model=AgentDocumentPayload)
def internal_upload_document(
    payload: InternalAgentDocumentUploadPayload,
    request: Request,
    agent=Depends(internal_agent),
) -> AgentDocumentPayload:
    runtime = get_runtime(request)
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="content_base64 invalido") from exc
    try:
        document = runtime.agent_service.save_document(
            agent=agent,
            filename=payload.filename,
            content=content,
            operational_section=payload.operational_section,
        )
    except AgentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return document_payload(document)


@router.delete("/agents/{agent_id}/documents/{document_id}", response_model=dict[str, str])
def internal_delete_document(
    document_id: str,
    request: Request,
    agent=Depends(internal_agent),
) -> dict[str, str]:
    runtime = get_runtime(request)
    try:
        document = runtime.agent_service.delete_document(agent, document_id)
    except AgentDocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "ok", "document_id": document.document_id}


# --- Indice y setup -------------------------------------------------------


@router.post("/agents/{agent_id}/index/rebuild", response_model=AgentIndexPayload)
def internal_rebuild_index(request: Request, agent=Depends(internal_agent)) -> AgentIndexPayload:
    return rebuild_index_payload(get_runtime(request), agent)


@router.post("/agents/{agent_id}/index/builds", response_model=AgentIndexBuildPayload, status_code=202)
def internal_start_index_build(request: Request, agent=Depends(internal_agent)) -> AgentIndexBuildPayload:
    return start_index_build_payload(get_runtime(request), agent)


@router.get("/agents/{agent_id}/index/builds/{build_id}", response_model=AgentIndexBuildPayload)
def internal_index_build(build_id: str, request: Request, agent=Depends(internal_agent)) -> AgentIndexBuildPayload:
    return index_build_payload(get_runtime(request), agent, build_id)


@router.get("/agents/{agent_id}/index/status", response_model=AgentIndexStatusPayload)
def internal_index_status(request: Request, agent=Depends(internal_agent)) -> AgentIndexStatusPayload:
    return index_status_payload(get_runtime(request), agent)


@router.get("/agents/{agent_id}/index/map")
def internal_index_map(request: Request, agent=Depends(internal_agent)) -> dict:
    """Mapa de conocimiento del indice real del agente (proyeccion 3D, topicos, enlaces)."""
    runtime = get_runtime(request)
    backend_hint = getattr(agent, "rag_backend", None)
    if not runtime.agent_service.ensure_index_local(agent):
        return empty_index_map(
            backend_hint, "El agente todavia no tiene indice. Reconstruye el indice para ver el mapa."
        )
    try:
        return build_index_map_from_path(agent.index_path, backend_hint)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"No se pudo construir el mapa del indice: {exc}") from exc


@router.get("/agents/{agent_id}/setup-status", response_model=AgentSetupStatusPayload)
def internal_setup_status(request: Request, agent=Depends(internal_agent)) -> AgentSetupStatusPayload:
    return setup_status_payload(get_runtime(request), agent)


# --- Widget y canales -----------------------------------------------------


@router.get("/agents/{agent_id}/widget-config", response_model=AgentWidgetConfigPayload)
def internal_widget_config(
    agent=Depends(internal_agent),
    x_public_base_url: str | None = Header(default=None),
) -> AgentWidgetConfigPayload:
    return widget_config_payload(agent, public_widget_api_base_url_internal(x_public_base_url))


@router.get("/agents/{agent_id}/channels/whatsapp/config", response_model=AgentWhatsAppConfigPayload)
def internal_get_whatsapp_config(
    request: Request,
    agent=Depends(internal_agent),
    x_public_base_url: str | None = Header(default=None),
) -> AgentWhatsAppConfigPayload:
    runtime = get_runtime(request)
    base_url = public_widget_api_base_url_internal(x_public_base_url)
    return whatsapp_config_payload(
        agent_id=agent.agent_id,
        company_id=agent.company_id,
        webhook_url=whatsapp_webhook_url(base_url, agent.agent_id),
        config=runtime.agent_service.get_whatsapp_channel_config(agent),
    )


@router.put("/agents/{agent_id}/channels/whatsapp/config", response_model=AgentWhatsAppConfigPayload)
def internal_update_whatsapp_config(
    payload: AgentWhatsAppConfigUpdatePayload,
    request: Request,
    agent=Depends(internal_agent),
    x_public_base_url: str | None = Header(default=None),
) -> AgentWhatsAppConfigPayload:
    runtime = get_runtime(request)
    base_url = public_widget_api_base_url_internal(x_public_base_url)
    config = runtime.agent_service.update_whatsapp_channel_config(
        agent,
        phone_number_id=payload.phone_number_id,
        business_account_id=payload.business_account_id,
        verify_token=payload.verify_token,
    )
    return whatsapp_config_payload(
        agent_id=agent.agent_id,
        company_id=agent.company_id,
        webhook_url=whatsapp_webhook_url(base_url, agent.agent_id),
        config=config,
    )


@router.post("/agents/{agent_id}/channels/whatsapp/validate", response_model=AgentWhatsAppValidationPayload)
def internal_validate_whatsapp_config(
    request: Request,
    agent=Depends(internal_agent),
    x_public_base_url: str | None = Header(default=None),
) -> AgentWhatsAppValidationPayload:
    runtime = get_runtime(request)
    base_url = public_widget_api_base_url_internal(x_public_base_url)
    config = runtime.agent_service.get_whatsapp_channel_config(agent)
    return whatsapp_validation_payload(agent, config, whatsapp_webhook_url(base_url, agent.agent_id))


# --- Conversaciones (control humano) ---------------------------------------


@router.get("/agents/{agent_id}/conversations", response_model=list[ConversationSummaryPayload])
def internal_list_conversations(
    request: Request,
    agent=Depends(internal_agent),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ConversationSummaryPayload]:
    runtime = get_runtime(request)
    rows = runtime.chat_audit_service.list_conversations(
        company_id=agent.company_id, agent_id=agent.agent_id, status=status, limit=limit
    )
    return [
        ConversationSummaryPayload(
            session_id=row.session_id,
            channel=row.channel,
            status=row.status,
            message_count=row.message_count,
            started_at=row.started_at.isoformat(),
            updated_at=row.updated_at.isoformat(),
            visitor_id=row.visitor_id,
            external_user_id=row.external_user_id,
            authenticated_user_id=row.authenticated_user_id,
            last_message_preview=row.last_message_preview,
        )
        for row in rows
    ]


@router.get(
    "/agents/{agent_id}/conversations/{session_id}/messages",
    response_model=list[ConversationMessagePayload],
)
def internal_list_conversation_messages(
    session_id: str,
    request: Request,
    agent=Depends(internal_agent),
) -> list[ConversationMessagePayload]:
    runtime = get_runtime(request)
    rows = runtime.chat_audit_service.list_messages(
        company_id=agent.company_id, agent_id=agent.agent_id, session_id=session_id
    )
    return [
        ConversationMessagePayload(
            role=row.role,
            message_text=row.message_text,
            created_at=row.created_at.isoformat(),
            intent_label=row.intent_label,
        )
        for row in rows
    ]


@router.post(
    "/agents/{agent_id}/conversations/{session_id}/reply",
    response_model=ConversationReplyResponsePayload,
)
def internal_reply_to_conversation(
    session_id: str,
    payload: ConversationReplyRequestPayload,
    request: Request,
    agent=Depends(internal_agent),
) -> ConversationReplyResponsePayload:
    """
    Respuesta escrita por una persona. Se graba siempre (rol human_agent); si
    el canal es whatsapp, ademas se entrega de verdad via send_whatsapp_reply
    (mismo camino real que usa la respuesta automatica del bot). El canal web
    (widget) no tiene hoy forma de empujarle un mensaje a un navegador ya
    abierto, asi que ahi la respuesta queda grabada pero no se entrega en vivo.
    """
    runtime = get_runtime(request)
    channel = runtime.chat_audit_service.add_human_message(
        company_id=agent.company_id,
        agent_id=agent.agent_id,
        session_id=session_id,
        message_text=payload.message,
    )
    if channel is None:
        raise HTTPException(status_code=404, detail="Conversacion no encontrada")

    delivered = False
    if channel == "whatsapp":
        # Fase 24: numero de la conexion de WhatsApp del tenant vinculada al agente (o el de su config antigua).
        from clasificacion_langchain.channels.whatsapp_send import agent_phone_number_id

        phone_number_id = agent_phone_number_id(runtime, agent)
        if phone_number_id:
            delivered = send_whatsapp_reply(
                phone_number_id=phone_number_id, to_number=session_id, text=payload.message
            )
    return ConversationReplyResponsePayload(delivered=delivered, channel=channel)


@router.post(
    "/agents/{agent_id}/conversations/{session_id}/takeover",
    response_model=ConversationStatusResponsePayload,
)
def internal_takeover_conversation(
    session_id: str,
    request: Request,
    agent=Depends(internal_agent),
) -> ConversationStatusResponsePayload:
    runtime = get_runtime(request)
    ok = runtime.chat_audit_service.set_conversation_status(
        company_id=agent.company_id, agent_id=agent.agent_id, session_id=session_id, status="human_active"
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Conversacion no encontrada")
    return ConversationStatusResponsePayload(session_id=session_id, status="human_active")


@router.post(
    "/agents/{agent_id}/conversations/{session_id}/release",
    response_model=ConversationStatusResponsePayload,
)
def internal_release_conversation(
    session_id: str,
    request: Request,
    agent=Depends(internal_agent),
) -> ConversationStatusResponsePayload:
    runtime = get_runtime(request)
    ok = runtime.chat_audit_service.set_conversation_status(
        company_id=agent.company_id, agent_id=agent.agent_id, session_id=session_id, status="open"
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Conversacion no encontrada")
    return ConversationStatusResponsePayload(session_id=session_id, status="open")


# --- Feedback -------------------------------------------------------------


@router.get("/agents/{agent_id}/feedback/summary", response_model=AgentFeedbackSummaryPayload)
def internal_feedback_summary(
    request: Request,
    agent=Depends(internal_agent),
    days: int = Query(default=30, ge=1, le=365),
) -> AgentFeedbackSummaryPayload:
    runtime = get_runtime(request)
    summary = runtime.feedback_service.summary(agent.company_id, agent.agent_id, since_days=days)
    return to_agent_feedback_summary_payload(summary)


@router.post("/agents/{agent_id}/feedback", response_model=AgentFeedbackSummaryPayload)
def internal_record_feedback(
    payload: AgentFeedbackCreatePayload,
    request: Request,
    agent=Depends(internal_agent),
) -> AgentFeedbackSummaryPayload:
    return record_feedback_payload(get_runtime(request), agent, payload)


# --- Retrieval (comparacion de backends y decisiones RAG) -----------------


@router.get("/agents/{agent_id}/retrieval/compare", response_model=RetrievalComparisonPayload)
def internal_compare_retrieval(
    request: Request,
    agent=Depends(internal_agent),
    since_days: int = Query(default=30, ge=1, le=365),
) -> RetrievalComparisonPayload:
    return retrieval_comparison_payload(get_runtime(request), agent, since_days)


@router.post("/agents/{agent_id}/retrieval/decision", response_model=RagDecisionRecordPayload)
def internal_save_rag_decision(
    payload: RagDecisionCreatePayload,
    request: Request,
    agent=Depends(internal_agent),
) -> RagDecisionRecordPayload:
    return save_rag_decision_payload(get_runtime(request), agent, payload)


@router.get("/agents/{agent_id}/retrieval/decision-history", response_model=list[RagDecisionRecordPayload])
def internal_rag_decision_history(
    request: Request,
    agent=Depends(internal_agent),
) -> list[RagDecisionRecordPayload]:
    return rag_decision_history_payload(get_runtime(request), agent)


# --- Media ----------------------------------------------------------------


@router.post("/media/transcriptions", response_model=MediaTranscriptionPayload)
def internal_media_transcriptions(
    payload: MediaTranscriptionRequestPayload,
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
) -> MediaTranscriptionPayload:
    company_id = context[0]
    try:
        audio_bytes = base64.b64decode(payload.content_base64)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="content_base64 invalido") from exc
    return transcribe_audio_bytes(
        audio_bytes=audio_bytes,
        filename=payload.filename,
        mime_type=payload.mime_type,
        language_hint=payload.language_hint,
        api_key=get_runtime(request).agent_service._tenant_openai_api_key(company_id),  # noqa: SLF001 - mismo resolver que el chat
    )


# --- Runtime de flows y skills ----------------------------------------------
# Python no es dueno del catalogo: el gateway (Spring) envia el grafo / la
# definicion publicada y las skills publicadas del tenant en el payload.


def _run_flow(
    request: Request,
    context: tuple[str, str, str, str],
    graph_raw,
    payload_input,
    skills_raw,
    options_raw,
    flow_id: str,
    version: int,
    actor_email: str | None = None,
) -> InternalRuntimeExecuteResponsePayload:
    company_id, org_id, user_id, _ = context
    runtime = get_runtime(request)
    options = RunOptions.from_payload(options_raw)
    try:
        graph = parse_graph_definition(graph_raw)
        services = build_flow_services(runtime, company_id, org_id, user_id, normalize_skills(skills_raw))
        result = FlowEngine(services).run(graph, payload_input or {}, options)
    except (FlowValidationError, FlowRuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Historial persistente (execute y debug): lo lee el editor de flujos.
    store = getattr(runtime, "flow_execution_service", None)
    if store is not None:
        store.record(
            company_id=company_id,
            org_id=org_id,
            flow_id=flow_id,
            version=version,
            mode="execute" if version > 0 else "debug",
            result=result,
            input_payload=payload_input or {},
            actor_user_id=user_id,
            actor_email=actor_email,
            stop_after_node_id=options.stop_after_node_id,
        )
    return InternalRuntimeExecuteResponsePayload(
        execution_id=result["execution_id"],
        type="flow",
        id=flow_id,
        version=version,
        status=result["status"],
        output=result["output"],
        trace=result["trace"],
        error=result["error"],
        order=result["order"],
        pending_node_ids=result["pending_node_ids"],
        started_at=result["started_at"],
        duration_ms=result["duration_ms"],
    )


@router.post("/runtime/flows/debug", response_model=InternalRuntimeExecuteResponsePayload)
def internal_debug_flow(
    payload: InternalFlowDebugRequestPayload,
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
) -> InternalRuntimeExecuteResponsePayload:
    """Ejecuta un grafo inline (sin publicar) con opciones de depuracion."""
    return _run_flow(
        request,
        context,
        payload.graph,
        payload.input,
        payload.skills,
        payload.options,
        flow_id=(payload.flow_id or "debug"),
        version=0,
        actor_email=payload.actor_email,
    )


@router.post("/runtime/flows/{flow_id}/execute", response_model=InternalRuntimeExecuteResponsePayload)
def internal_execute_flow(
    flow_id: str,
    payload: InternalRuntimeExecuteRequestPayload,
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
) -> InternalRuntimeExecuteResponsePayload:
    if payload.definition is None:
        raise HTTPException(
            status_code=400,
            detail="El gateway no envio la definicion publicada del flow (actualiza platform-api)",
        )
    return _run_flow(
        request,
        context,
        payload.definition,
        payload.input,
        payload.skills,
        payload.options,
        flow_id=flow_id,
        version=payload.version,
        actor_email=payload.actor_email,
    )


@router.get("/runtime/flows/{flow_id}/executions")
def internal_list_flow_executions(
    flow_id: str,
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
    limit: int = Query(default=30, ge=1, le=200),
    before_ms: int | None = Query(default=None),
) -> dict:
    """Historial persistente de ejecuciones de un flujo (mas recientes primero, sin traza)."""
    company_id, _, _, _ = context
    service = getattr(get_runtime(request), "flow_execution_service", None)
    items = service.list(company_id=company_id, flow_id=flow_id, limit=limit, before_ms=before_ms) if service else []
    return {
        "flow_id": flow_id,
        "items": items,
        "persisted": bool(service and service.store is not None),
        "next_before_ms": items[-1]["created_at_ms"] if len(items) == limit else None,
    }


@router.get("/runtime/flows/{flow_id}/executions/{execution_id}")
def internal_get_flow_execution(
    flow_id: str,
    execution_id: str,
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
) -> dict:
    company_id, _, _, _ = context
    service = getattr(get_runtime(request), "flow_execution_service", None)
    item = service.get(company_id=company_id, flow_id=flow_id, execution_id=execution_id) if service else None
    if item is None:
        raise HTTPException(status_code=404, detail="Ejecucion no encontrada")
    return item


# --- Telemetria de chat ---------------------------------------------------


def _telemetry_window(from_ms: int | None, to_ms: int | None, days: int | None) -> tuple[int, int]:
    import time as _time

    until_ms = to_ms if to_ms is not None else int(_time.time() * 1000)
    if from_ms is not None:
        since_ms = from_ms
    else:
        since_ms = until_ms - max(1, days or 1) * 86_400_000
    if since_ms >= until_ms:
        raise HTTPException(status_code=400, detail="Rango invalido: from debe ser menor que to")
    if until_ms - since_ms > 400 * 86_400_000:
        raise HTTPException(status_code=400, detail="Rango demasiado amplio (maximo 400 dias)")
    return since_ms, until_ms


@router.get("/telemetry/summary")
def internal_tenant_telemetry_summary(
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
    from_ms: int | None = Query(default=None, alias="from"),
    to_ms: int | None = Query(default=None, alias="to"),
    days: int | None = Query(default=None, ge=1, le=400),
    buckets: int = Query(default=24, ge=1, le=200),
    company_ids: str | None = Query(default=None),
) -> dict:
    """Agregados reales del tenant (company_id del gateway) con desglose por agente.

    company_ids (opcional, separado por comas): vista "todas mis organizaciones". El gateway
    solo lo envia con companias donde el usuario tiene membresia (lo valida Spring).
    """
    company_id, org_id, _, _ = context
    since_ms, until_ms = _telemetry_window(from_ms, to_ms, days)
    service = getattr(get_runtime(request), "telemetry_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Telemetria no disponible")
    extra = [item.strip() for item in (company_ids or "").split(",") if item.strip()][:200]
    result = service.summary(
        company_id=company_id, since_ms=since_ms, until_ms=until_ms, buckets=buckets, by_agent=True, company_ids=extra
    )
    result["org_id"] = org_id
    return result


@router.get("/agents/{agent_id}/telemetry/summary")
def internal_agent_telemetry_summary(
    request: Request,
    agent=Depends(internal_agent),
    from_ms: int | None = Query(default=None, alias="from"),
    to_ms: int | None = Query(default=None, alias="to"),
    days: int | None = Query(default=None, ge=1, le=400),
    buckets: int = Query(default=24, ge=1, le=200),
) -> dict:
    since_ms, until_ms = _telemetry_window(from_ms, to_ms, days)
    service = getattr(get_runtime(request), "telemetry_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Telemetria no disponible")
    result = service.summary(
        company_id=agent.company_id, agent_id=agent.agent_id, since_ms=since_ms, until_ms=until_ms, buckets=buckets
    )
    result["org_id"] = agent.org_id
    return result


@router.post("/runtime/skills/{skill_id}/execute", response_model=InternalRuntimeExecuteResponsePayload)
def internal_execute_skill(
    skill_id: str,
    payload: InternalRuntimeExecuteRequestPayload,
    request: Request,
    context: tuple[str, str, str, str] = Depends(internal_context),
) -> InternalRuntimeExecuteResponsePayload:
    company_id, org_id, user_id, _ = context
    definition = payload.definition
    if definition is None:
        raise HTTPException(
            status_code=400,
            detail="El gateway no envio la definicion publicada de la skill (actualiza platform-api)",
        )
    skills = normalize_skills(payload.skills)
    own = normalize_skills({skill_id: {"definition": definition, "version": payload.version, "name": (skills.get(skill_id) or {}).get("name")}})
    skills.update(own)
    if skills[skill_id]["definition"] is None:
        raise HTTPException(status_code=400, detail="La definicion de la skill no es un objeto JSON")
    options = payload.options or {}
    services = build_flow_services(get_runtime(request), company_id, org_id, user_id, skills)
    try:
        result = execute_single_skill(
            services,
            skill_id,
            payload.input or {},
            timeout_ms=options.get("timeout_ms") if isinstance(options.get("timeout_ms"), int) else None,
            retries=options.get("retries") if isinstance(options.get("retries"), int) else 0,
        )
    except (FlowValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return InternalRuntimeExecuteResponsePayload(
        execution_id=result["execution_id"],
        type="skill",
        id=skill_id,
        version=payload.version,
        status=result["status"],
        output=result["output"],
        trace=result["trace"],
        error=result["error"],
        order=result["order"],
        pending_node_ids=result["pending_node_ids"],
        started_at=result["started_at"],
        duration_ms=result["duration_ms"],
    )


# --- Evaluacion RAG (Faithfulness, Answer Relevance, Context Precision/Recall) ---

class RagEvalCasePayload(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    reference_answer: str | None = Field(default=None, max_length=4000)


class RagEvalGeneratePayload(BaseModel):
    count: int = Field(default=5, ge=1, le=10)


class RagEvalSamplePayload(BaseModel):
    count: int = Field(default=5, ge=1, le=20)


class RagEvalRunCreatePayload(BaseModel):
    top_k: int = Field(default=4, ge=1, le=10)
    case_ids: list[str] | None = None


def _rag_eval_call(fn):
    try:
        return fn()
    except EvalConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RagEvalValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RagEvalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/evaluation/dataset")
def internal_rag_eval_list_cases(request: Request, agent=Depends(internal_agent)) -> list[dict]:
    service = get_rag_evaluation_service(get_runtime(request))
    return service.list_cases(agent)


@router.post("/agents/{agent_id}/evaluation/dataset")
def internal_rag_eval_create_case(
    payload: RagEvalCasePayload, request: Request, agent=Depends(internal_agent)
) -> dict:
    service = get_rag_evaluation_service(get_runtime(request))
    return _rag_eval_call(lambda: service.create_case(agent, payload.question, payload.reference_answer))


@router.put("/agents/{agent_id}/evaluation/dataset/{case_id}")
def internal_rag_eval_update_case(
    case_id: str, payload: RagEvalCasePayload, request: Request, agent=Depends(internal_agent)
) -> dict:
    service = get_rag_evaluation_service(get_runtime(request))
    return _rag_eval_call(lambda: service.update_case(agent, case_id, payload.question, payload.reference_answer))


@router.delete("/agents/{agent_id}/evaluation/dataset/{case_id}")
def internal_rag_eval_delete_case(case_id: str, request: Request, agent=Depends(internal_agent)) -> dict:
    service = get_rag_evaluation_service(get_runtime(request))
    _rag_eval_call(lambda: service.delete_case(agent, case_id))
    return {"status": "ok", "case_id": case_id}


@router.post("/agents/{agent_id}/evaluation/dataset/generate")
def internal_rag_eval_generate(
    payload: RagEvalGeneratePayload, request: Request, agent=Depends(internal_agent)
) -> list[dict]:
    """Genera pares pregunta + respuesta esperada desde chunks reales del indice (origen 'generated')."""
    service = get_rag_evaluation_service(get_runtime(request))
    return _rag_eval_call(lambda: service.generate_from_knowledge(agent, payload.count))


@router.post("/agents/{agent_id}/evaluation/dataset/sample-conversations")
def internal_rag_eval_sample(
    payload: RagEvalSamplePayload, request: Request, agent=Depends(internal_agent)
) -> list[dict]:
    """Agrega preguntas reales de usuarios (sin respuesta esperada, origen 'conversation')."""
    service = get_rag_evaluation_service(get_runtime(request))
    return _rag_eval_call(lambda: service.sample_conversation_questions(agent, payload.count))


@router.get("/agents/{agent_id}/evaluation/runs")
def internal_rag_eval_list_runs(
    request: Request,
    agent=Depends(internal_agent),
    limit: int = Query(default=30, ge=1, le=200),
) -> list[dict]:
    service = get_rag_evaluation_service(get_runtime(request))
    return service.list_runs(agent, limit)


@router.post("/agents/{agent_id}/evaluation/runs")
def internal_rag_eval_start_run(
    payload: RagEvalRunCreatePayload, request: Request, agent=Depends(internal_agent)
) -> dict:
    """Lanza una corrida en segundo plano (status=running); consultar con GET .../runs/{run_id}."""
    service = get_rag_evaluation_service(get_runtime(request))
    return _rag_eval_call(lambda: service.start_run(agent, top_k=payload.top_k, case_ids=payload.case_ids))


@router.get("/agents/{agent_id}/evaluation/runs/{run_id}")
def internal_rag_eval_get_run(run_id: str, request: Request, agent=Depends(internal_agent)) -> dict:
    service = get_rag_evaluation_service(get_runtime(request))
    return _rag_eval_call(lambda: service.get_run(agent, run_id))
