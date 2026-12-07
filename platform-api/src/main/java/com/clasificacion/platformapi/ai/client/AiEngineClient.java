package com.clasificacion.platformapi.ai.client;

import com.clasificacion.platformapi.ai.contract.AiAgentChatRequest;
import com.clasificacion.platformapi.ai.contract.AiAgentChatResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentCreateRequest;
import com.clasificacion.platformapi.ai.contract.AiAgentDocumentResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentDocumentUploadRequest;
import com.clasificacion.platformapi.ai.contract.AiAgentFeedbackSummaryResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentIndexResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentIndexStatusResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentSetupStatusResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentUpdateRequest;
import com.clasificacion.platformapi.ai.contract.AiAgentWhatsAppConfigResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentWhatsAppConfigUpdateRequest;
import com.clasificacion.platformapi.ai.contract.AiAgentWhatsAppValidationResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentWidgetConfigResponse;
import com.clasificacion.platformapi.ai.contract.AiConversationMessageResponse;
import com.clasificacion.platformapi.ai.contract.AiConversationReplyRequest;
import com.clasificacion.platformapi.ai.contract.AiConversationReplyResponse;
import com.clasificacion.platformapi.ai.contract.AiConversationStatusResponse;
import com.clasificacion.platformapi.ai.contract.AiConversationSummaryResponse;
import com.clasificacion.platformapi.ai.contract.AiDeleteResponse;
import com.clasificacion.platformapi.ai.contract.AiDocumentDeleteResponse;
import com.clasificacion.platformapi.ai.contract.AiMediaTranscriptionRequest;
import com.clasificacion.platformapi.ai.contract.AiMediaTranscriptionResponse;
import com.clasificacion.platformapi.ai.contract.AiTenantLlmSettingsResponse;
import com.clasificacion.platformapi.ai.contract.AiTenantLlmSettingsUpdateRequest;
import com.clasificacion.platformapi.ai.contract.AiFlowDebugRequest;
import com.clasificacion.platformapi.ai.contract.AiRuntimeExecuteRequest;
import com.clasificacion.platformapi.ai.contract.AiRuntimeExecuteResponse;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import java.util.List;
import java.util.Map;

public interface AiEngineClient {
    AiAgentResponse createAgent(AiRequestContext context, AiAgentCreateRequest payload);

    List<AiAgentResponse> listAgents(AiRequestContext context);

    AiAgentResponse updateAgent(AiRequestContext context, String agentId, AiAgentUpdateRequest payload);

    AiDeleteResponse deleteAgent(AiRequestContext context, String agentId);

    List<AiAgentDocumentResponse> listAgentDocuments(AiRequestContext context, String agentId);

    AiAgentDocumentResponse uploadAgentDocument(
        AiRequestContext context,
        String agentId,
        AiAgentDocumentUploadRequest payload
    );

    AiMediaTranscriptionResponse transcribeMedia(AiRequestContext context, AiMediaTranscriptionRequest payload);

    AiDocumentDeleteResponse deleteAgentDocument(
        AiRequestContext context,
        String agentId,
        String documentId
    );

    AiAgentIndexResponse rebuildAgentIndex(AiRequestContext context, String agentId);

    AiAgentIndexStatusResponse getAgentIndexStatus(AiRequestContext context, String agentId);

    AiAgentSetupStatusResponse getAgentSetupStatus(AiRequestContext context, String agentId);

    Map<String, Object> getAgentIndexMap(AiRequestContext context, String agentId);

    AiAgentWidgetConfigResponse getAgentWidgetConfig(
        AiRequestContext context,
        String agentId,
        String publicBaseUrl
    );

    AiAgentWhatsAppConfigResponse getAgentWhatsAppConfig(
        AiRequestContext context,
        String agentId,
        String publicBaseUrl
    );

    AiAgentWhatsAppConfigResponse updateAgentWhatsAppConfig(
        AiRequestContext context,
        String agentId,
        AiAgentWhatsAppConfigUpdateRequest payload,
        String publicBaseUrl
    );

    AiAgentWhatsAppValidationResponse validateAgentWhatsAppConfig(
        AiRequestContext context,
        String agentId,
        String publicBaseUrl
    );

    AiAgentFeedbackSummaryResponse getAgentFeedbackSummary(
        AiRequestContext context,
        String agentId,
        int days
    );

    AiAgentChatResponse chatAgent(AiRequestContext context, String agentId, AiAgentChatRequest payload);

    AiTenantLlmSettingsResponse getTenantLlmSettings(AiRequestContext context);

    AiTenantLlmSettingsResponse updateTenantLlmSettings(
        AiRequestContext context,
        AiTenantLlmSettingsUpdateRequest payload
    );

    AiRuntimeExecuteResponse executePublishedSkill(
        AiRequestContext context,
        String skillId,
        AiRuntimeExecuteRequest payload
    );

    AiRuntimeExecuteResponse executePublishedFlow(
        AiRequestContext context,
        String flowId,
        AiRuntimeExecuteRequest payload
    );

    AiRuntimeExecuteResponse debugFlow(
        AiRequestContext context,
        AiFlowDebugRequest payload
    );

    List<AiConversationSummaryResponse> listConversations(
        AiRequestContext context,
        String agentId,
        String status,
        int limit
    );

    List<AiConversationMessageResponse> getConversationMessages(
        AiRequestContext context,
        String agentId,
        String sessionId
    );

    AiConversationReplyResponse replyToConversation(
        AiRequestContext context,
        String agentId,
        String sessionId,
        AiConversationReplyRequest payload
    );

    AiConversationStatusResponse takeoverConversation(AiRequestContext context, String agentId, String sessionId);

    AiConversationStatusResponse releaseConversation(AiRequestContext context, String agentId, String sessionId);

    /**
     * Proxy de la evaluacion RAG del agente: /internal/ai/agents/{agentId}/evaluation/{subPath}.
     * method: GET | POST | PUT | DELETE. Devuelve el JSON del motor (Map o List).
     */
    Object agentEvaluation(
        AiRequestContext context,
        String method,
        String agentId,
        String subPath,
        Map<String, Object> body
    );

    /**
     * GET de solo lectura a una ruta interna del AI Engine (telemetria, historial de flujos).
     * pathAndQuery es relativo a /internal/ai (p. ej. "/telemetry/summary?days=7").
     */
    default Object internalGet(AiRequestContext context, String pathAndQuery) {
        throw new UnsupportedOperationException("internalGet no implementado");
    }

    /**
     * Llamada interna generica (GET | POST | PUT | DELETE) a /internal/ai{pathAndQuery} con el
     * contexto firmado del tenant. Devuelve el JSON del motor (Map o List). Fase 16: conectores.
     */
    default Object internalRequest(AiRequestContext context, String method, String pathAndQuery, Object body) {
        throw new UnsupportedOperationException("internalRequest no implementado");
    }

    /** Igual que internalRequest pero conserva el status HTTP del motor (p. ej. 202 de un trabajo encolado). */
    default org.springframework.http.ResponseEntity<Object> internalExchange(
        AiRequestContext context, String method, String pathAndQuery, Object body
    ) {
        return org.springframework.http.ResponseEntity.ok(internalRequest(context, method, pathAndQuery, body));
    }
}
