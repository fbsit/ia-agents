package com.clasificacion.platformapi.ai.service;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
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
import com.clasificacion.platformapi.ai.dto.AgentChatRequest;
import com.clasificacion.platformapi.ai.dto.CreateAgentRequest;
import com.clasificacion.platformapi.ai.dto.UpdateTenantLlmSettingsRequest;
import com.clasificacion.platformapi.ai.dto.UpdateAgentWhatsAppConfigRequest;
import com.clasificacion.platformapi.ai.dto.UpdateAgentRequest;
import com.clasificacion.platformapi.auth.service.AuthService;
import com.clasificacion.platformapi.security.OrgRoleGuard;
import com.clasificacion.platformapi.tenancy.service.MembershipChangedEvent;
import org.springframework.context.event.EventListener;
import com.clasificacion.platformapi.tenancy.service.TenancyService;
import java.io.IOException;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;

@Service
public class AiGatewayService {
    private static final Logger log = LoggerFactory.getLogger(AiGatewayService.class);
    private final AuthService authService;
    private final TenancyService tenancyService;
    private final AiEngineClient aiEngineClient;
    private final String integrationServiceToken;
    private final String integrationAllowedCompanyId;
    private final String integrationAllowedOrgId;
    private final long identityCacheMillis;
    private final String aiEnginePublicBaseUrl;
    /**
     * Cache corto (por bearer token) del usuario + organizaciones ya resueltos.
     * Cada request proxied hacia el AI Engine necesitaba dos consultas a una base remota
     * solo para armar el contexto de tenant; con TTL corto se evita repetirlas.
     */
    private final ConcurrentHashMap<String, CachedIdentity> identityCache = new ConcurrentHashMap<>();

    private record CachedIdentity(
        String userId,
        List<TenancyService.OrganizationMembershipView> organizations,
        long expiresAtMillis
    ) {
    }

    public AiGatewayService(
        AuthService authService,
        TenancyService tenancyService,
        AiEngineClient aiEngineClient,
        @Value("${app.integration.service-token:}") String integrationServiceToken,
        @Value("${app.integration.allowed-company-id:}") String integrationAllowedCompanyId,
        @Value("${app.integration.allowed-org-id:}") String integrationAllowedOrgId,
        @Value("${app.ai-engine.identity-cache-seconds:30}") long identityCacheSeconds,
        @Value("${app.ai-engine.public-base-url:}") String aiEnginePublicBaseUrl
    ) {
        this.authService = authService;
        this.tenancyService = tenancyService;
        this.aiEngineClient = aiEngineClient;
        this.integrationServiceToken = integrationServiceToken == null ? "" : integrationServiceToken.trim();
        this.integrationAllowedCompanyId = integrationAllowedCompanyId == null ? "" : integrationAllowedCompanyId.trim();
        this.integrationAllowedOrgId = integrationAllowedOrgId == null ? "" : integrationAllowedOrgId.trim();
        this.identityCacheMillis = Math.max(0L, identityCacheSeconds) * 1000L;
        this.aiEnginePublicBaseUrl = aiEnginePublicBaseUrl == null ? "" : aiEnginePublicBaseUrl.trim();
    }

    /**
     * Base publica hacia donde debe apuntar el widget embebible o el webhook de WhatsApp.
     * El header X-Public-Base-Url que arma el controller a partir de Origin/Referer del
     * llamador NO sirve para esto: refleja el origen de quien pide la config (la consola),
     * no la direccion publica del AI Engine, que es lo que el navegador o Meta necesitan
     * llamar. Por eso ese override solo se respeta si vino explicito; si no, se usa esta
     * property (app.ai-engine.public-base-url), configurada por quien despliega.
     */
    private String resolvePublicBaseUrl(String provided) {
        if (provided != null && !provided.isBlank()) {
            return provided;
        }
        return aiEnginePublicBaseUrl.isBlank() ? null : aiEnginePublicBaseUrl;
    }

    private CachedIdentity resolveIdentity(String authorization) {
        long now = System.currentTimeMillis();
        if (identityCacheMillis > 0) {
            CachedIdentity cached = identityCache.get(authorization);
            if (cached != null && cached.expiresAtMillis() > now) {
                return cached;
            }
        }
        var profile = authService.me(authorization);
        var organizations = tenancyService.listOrganizations(authorization);
        CachedIdentity resolved = new CachedIdentity(
            profile.user().userId(),
            List.copyOf(organizations),
            now + identityCacheMillis
        );
        if (identityCacheMillis > 0) {
            if (identityCache.size() > 1000) {
                identityCache.entrySet().removeIf(entry -> entry.getValue().expiresAtMillis() <= now);
            }
            identityCache.put(authorization, resolved);
        }
        return resolved;
    }

    /** Un cambio de membresia (alta, rol, baja) invalida el cache para que el rol nuevo rija ya. */
    @EventListener
    public void onMembershipChanged(MembershipChangedEvent event) {
        identityCache.clear();
    }

    public AiAgentResponse createAgent(
        String authorization,
        String requestId,
        CreateAgentRequest request
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            request.company_id(),
            request.org_id(),
            requestId
        );

        AiAgentCreateRequest payload = new AiAgentCreateRequest(
            request.name(),
            request.objective(),
            request.tone(),
            request.description(),
            request.rag_backend(),
            request.generation_provider(),
            request.use_openai_generation(),
            request.openai_model(),
            request.clubhx_tenant_id(),
            request.clubhx_shop_domain(),
            request.clubhx_storefront_url()
        );
        return aiEngineClient.createAgent(context, payload);
    }

    public AiAgentChatResponse chatAgent(
        String authorization,
        String requestId,
        String agentId,
        AgentChatRequest request
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            request.company_id(),
            request.org_id(),
            requestId
        );

        Integer topK = request.top_k() != null ? request.top_k() : 4;

        AiAgentChatRequest payload = new AiAgentChatRequest(
            request.message(),
            topK,
            request.session_id(),
            request.channel(),
            request.use_openai_generation(),
            request.generation_provider(),
            request.generation_model()
        );
        return aiEngineClient.chatAgent(context, agentId, payload);
    }

    public List<AiAgentResponse> listAgents(
        String authorization,
        String requestId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.listAgents(context);
    }

    public AiAgentResponse updateAgent(
        String authorization,
        String requestId,
        String agentId,
        UpdateAgentRequest request
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            request.company_id(),
            request.org_id(),
            requestId
        );

        AiAgentUpdateRequest payload = new AiAgentUpdateRequest(
            request.name(),
            request.objective(),
            request.tone(),
            request.description(),
            request.rag_backend(),
            request.generation_provider(),
            request.use_openai_generation(),
            request.openai_model(),
            request.clubhx_tenant_id(),
            request.clubhx_shop_domain(),
            request.clubhx_storefront_url()
        );
        return aiEngineClient.updateAgent(context, agentId, payload);
    }

    public AiDeleteResponse deleteAgent(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.deleteAgent(context, agentId);
    }

    public List<AiAgentDocumentResponse> listAgentDocuments(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.listAgentDocuments(context, agentId);
    }

    public AiAgentIndexResponse rebuildAgentIndex(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.rebuildAgentIndex(context, agentId);
    }

    public AiAgentIndexStatusResponse getAgentIndexStatus(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.getAgentIndexStatus(context, agentId);
    }

    public Map<String, Object> getAgentIndexMap(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.getAgentIndexMap(context, agentId);
    }

    /**
     * Agregados reales de telemetria de chat (latencias, errores, tokens y mix de modelos
     * informados por el proveedor). agentId null = todo el tenant con desglose por agente.
     * El tenant sale de resolveContext: solo organizaciones con membresia.
     */
    public Object telemetrySummary(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        Long fromMs,
        Long toMs,
        Integer days,
        Integer buckets
    ) {
        boolean allOrgs = agentId == null
            && (requestedCompanyId == null || requestedCompanyId.isBlank())
            && (requestedOrgId == null || requestedOrgId.isBlank())
            && !isIntegrationServiceAuth(authorization);
        AiRequestContext context;
        List<String> companyIds = List.of();
        if (allOrgs) {
            // Vista "todas mis organizaciones": solo companias con membresia del usuario.
            var identity = resolveIdentity(authorization);
            if (identity.organizations().isEmpty()) {
                throw new IllegalArgumentException("El usuario no tiene organizaciones activas");
            }
            var first = identity.organizations().get(0);
            context = resolveContext(authorization, first.companyId(), first.orgId(), requestId);
            companyIds = identity.organizations().stream().map(TenancyService.OrganizationMembershipView::companyId).toList();
        } else {
            context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        }
        StringBuilder query = new StringBuilder("?buckets=").append(buckets == null ? 24 : Math.max(1, Math.min(buckets, 200)));
        if (!companyIds.isEmpty()) {
            query.append("&company_ids=").append(java.net.URLEncoder.encode(String.join(",", companyIds), java.nio.charset.StandardCharsets.UTF_8));
        }
        if (fromMs != null) {
            query.append("&from=").append(fromMs);
        }
        if (toMs != null) {
            query.append("&to=").append(toMs);
        }
        if (days != null) {
            query.append("&days=").append(Math.max(1, Math.min(days, 400)));
        }
        String path = agentId == null
            ? "/telemetry/summary"
            : "/agents/" + java.net.URLEncoder.encode(agentId, java.nio.charset.StandardCharsets.UTF_8) + "/telemetry/summary";
        return aiEngineClient.internalGet(context, path + query);
    }

    public Object agentEvaluation(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        String method,
        String subPath,
        Map<String, Object> body
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.agentEvaluation(context, method, agentId, subPath, body);
    }

    public AiAgentDocumentResponse uploadAgentDocument(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        MultipartFile file,
        String operationalSection
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );

        String filename = file.getOriginalFilename();
        if (filename == null || filename.isBlank()) {
            throw new IllegalArgumentException("filename invalido");
        }

        byte[] content;
        try {
            content = file.getBytes();
        } catch (IOException exc) {
            throw new IllegalStateException("No se pudo leer archivo", exc);
        }
        String encoded = Base64.getEncoder().encodeToString(content);

        AiAgentDocumentUploadRequest payload = new AiAgentDocumentUploadRequest(
            filename,
            encoded,
            operationalSection
        );
        return aiEngineClient.uploadAgentDocument(context, agentId, payload);
    }

    public AiMediaTranscriptionResponse transcribeMedia(
        String authorization,
        String requestId,
        String requestedCompanyId,
        String requestedOrgId,
        MultipartFile file,
        String mimeType,
        String languageHint,
        String channel,
        String source,
        String sessionId,
        String conversationId,
        String phoneNumberId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );

        log.info(
            "ai_transcribe_gateway_start company_id={} org_id={} request_id={} channel={} source={} has_file={} has_mime={} has_session={} has_conversation={} has_phone_number_id={}",
            context.companyId(),
            context.orgId(),
            context.requestId(),
            channel,
            source,
            file != null,
            mimeType != null && !mimeType.isBlank(),
            sessionId != null && !sessionId.isBlank(),
            conversationId != null && !conversationId.isBlank(),
            phoneNumberId != null && !phoneNumberId.isBlank()
        );

        String filename = file.getOriginalFilename();
        if (filename == null || filename.isBlank()) {
            filename = "audio.webm";
        }

        byte[] content;
        try {
            content = file.getBytes();
        } catch (IOException exc) {
            throw new IllegalStateException("No se pudo leer archivo", exc);
        }

        AiMediaTranscriptionRequest payload = new AiMediaTranscriptionRequest(
            filename,
            Base64.getEncoder().encodeToString(content),
            mimeType,
            languageHint,
            channel,
            source,
            sessionId,
            conversationId,
            phoneNumberId
        );
        AiMediaTranscriptionResponse response = aiEngineClient.transcribeMedia(context, payload);
        log.info(
            "ai_transcribe_gateway_ok company_id={} org_id={} request_id={} text_len={} provider={}",
            context.companyId(),
            context.orgId(),
            context.requestId(),
            response.text() == null ? 0 : response.text().length(),
            response.provider()
        );
        return response;
    }

    public AiDocumentDeleteResponse deleteAgentDocument(
        String authorization,
        String requestId,
        String agentId,
        String documentId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.deleteAgentDocument(context, agentId, documentId);
    }

    public AiAgentSetupStatusResponse getAgentSetupStatus(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.getAgentSetupStatus(context, agentId);
    }

    public AiAgentWidgetConfigResponse getAgentWidgetConfig(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        String publicBaseUrl
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.getAgentWidgetConfig(context, agentId, resolvePublicBaseUrl(publicBaseUrl));
    }

    public AiAgentWhatsAppConfigResponse getAgentWhatsAppConfig(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        String publicBaseUrl
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.getAgentWhatsAppConfig(context, agentId, resolvePublicBaseUrl(publicBaseUrl));
    }

    public AiAgentWhatsAppConfigResponse updateAgentWhatsAppConfig(
        String authorization,
        String requestId,
        String agentId,
        UpdateAgentWhatsAppConfigRequest request,
        String publicBaseUrl
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            request.company_id(),
            request.org_id(),
            requestId
        );

        AiAgentWhatsAppConfigUpdateRequest payload = new AiAgentWhatsAppConfigUpdateRequest(
            request.phone_number_id(),
            request.business_account_id(),
            request.verify_token()
        );
        return aiEngineClient.updateAgentWhatsAppConfig(context, agentId, payload, resolvePublicBaseUrl(publicBaseUrl));
    }

    public AiAgentWhatsAppValidationResponse validateAgentWhatsAppConfig(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        String publicBaseUrl
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.validateAgentWhatsAppConfig(context, agentId, resolvePublicBaseUrl(publicBaseUrl));
    }

    public AiAgentFeedbackSummaryResponse getAgentFeedbackSummary(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        int days
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.getAgentFeedbackSummary(context, agentId, days);
    }

    public java.util.List<AiConversationSummaryResponse> listConversations(
        String authorization,
        String requestId,
        String agentId,
        String requestedCompanyId,
        String requestedOrgId,
        String status,
        int limit
    ) {
        AiRequestContext context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        return aiEngineClient.listConversations(context, agentId, status, limit);
    }

    public java.util.List<AiConversationMessageResponse> getConversationMessages(
        String authorization,
        String requestId,
        String agentId,
        String sessionId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        return aiEngineClient.getConversationMessages(context, agentId, sessionId);
    }

    public AiConversationReplyResponse replyToConversation(
        String authorization,
        String requestId,
        String agentId,
        String sessionId,
        String requestedCompanyId,
        String requestedOrgId,
        AiConversationReplyRequest payload
    ) {
        AiRequestContext context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        return aiEngineClient.replyToConversation(context, agentId, sessionId, payload);
    }

    public AiConversationStatusResponse takeoverConversation(
        String authorization,
        String requestId,
        String agentId,
        String sessionId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        return aiEngineClient.takeoverConversation(context, agentId, sessionId);
    }

    public AiConversationStatusResponse releaseConversation(
        String authorization,
        String requestId,
        String agentId,
        String sessionId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        return aiEngineClient.releaseConversation(context, agentId, sessionId);
    }

    public AiTenantLlmSettingsResponse getTenantLlmSettings(
        String authorization,
        String requestId,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        AiRequestContext context = resolveContext(
            authorization,
            requestedCompanyId,
            requestedOrgId,
            requestId
        );
        return aiEngineClient.getTenantLlmSettings(context);
    }

    public AiTenantLlmSettingsResponse updateTenantLlmSettings(
        String authorization,
        String requestId,
        UpdateTenantLlmSettingsRequest request
    ) {
        String requestedOrgId = request.org_id();
        if (requestedOrgId == null || requestedOrgId.isBlank()) {
            requestedOrgId = request.company_id();
        }

        AiRequestContext context = resolveContext(
            authorization,
            request.company_id(),
            requestedOrgId,
            requestId
        );
        AiTenantLlmSettingsUpdateRequest payload = new AiTenantLlmSettingsUpdateRequest(
            context.companyId(),
            request.generation_provider(),
            request.openai_model(),
            request.anthropic_model(),
            request.openai_api_key(),
            request.anthropic_api_key(),
            request.clear_openai_api_key(),
            request.clear_anthropic_api_key()
        );
        return aiEngineClient.updateTenantLlmSettings(context, payload);
    }

    /**
     * Fase 18: proxy generico a /internal/ai{path} con el tenant resuelto por membresia
     * (herramientas del agente, confirmacion de acciones).
     */
    public Object agentProxy(
        String authorization,
        String requestId,
        String requestedCompanyId,
        String requestedOrgId,
        String method,
        String path,
        Object body
    ) {
        AiRequestContext context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        return aiEngineClient.internalRequest(context, method, path, body);
    }

    /** Como agentProxy, pero devuelve el status HTTP del motor tal cual (202, 404...). */
    public org.springframework.http.ResponseEntity<Object> agentProxyEntity(
        String authorization,
        String requestId,
        String requestedCompanyId,
        String requestedOrgId,
        String method,
        String path,
        Object body
    ) {
        AiRequestContext context = resolveContext(authorization, requestedCompanyId, requestedOrgId, requestId);
        return aiEngineClient.internalExchange(context, method, path, body);
    }

    private AiRequestContext resolveContext(
        String authorization,
        String requestedCompanyId,
        String requestedOrgId,
        String requestId
    ) {
        if (isIntegrationServiceAuth(authorization)) {
            String companyId = requestedCompanyId != null ? requestedCompanyId.trim() : "";
            String orgId = requestedOrgId != null ? requestedOrgId.trim() : "";
            if (companyId.isBlank() || orgId.isBlank()) {
                throw new IllegalArgumentException(
                    "company_id y org_id son requeridos para token de integracion"
                );
            }
            // El token de integracion no distingue quien lo usa: sin esto, cualquiera
            // que lo tenga podria pedir CUALQUIER company_id/org_id de la plataforma,
            // no solo el tenant para el que se emitio. Se exige coincidencia exacta
            // con lo configurado (fail-closed: sin configurar, el token no autoriza).
            if (integrationAllowedCompanyId.isBlank() || integrationAllowedOrgId.isBlank()) {
                throw new IllegalArgumentException(
                    "Token de integracion sin alcance configurado (app.integration.allowed-company-id/allowed-org-id)"
                );
            }
            if (!integrationAllowedCompanyId.equals(companyId) || !integrationAllowedOrgId.equals(orgId)) {
                throw new IllegalArgumentException(
                    "Token de integracion no autorizado para ese company_id/org_id"
                );
            }
            String effectiveRequestId = requestId == null || requestId.isBlank()
                ? UUID.randomUUID().toString()
                : requestId;
            return new AiRequestContext(
                companyId,
                orgId,
                "service:clubhx",
                effectiveRequestId
            );
        }

        var identity = resolveIdentity(authorization);
        var organizations = identity.organizations();
        if (organizations.isEmpty()) {
            throw new IllegalArgumentException("El usuario no tiene organizaciones activas");
        }

        var selected = selectOrganization(organizations, requestedCompanyId, requestedOrgId);
        // Autorizacion por rol contra la org efectiva (regla centralizada en OrgRoleGuard).
        OrgRoleGuard.enforce(selected.role());
        String effectiveRequestId = requestId == null || requestId.isBlank()
            ? UUID.randomUUID().toString()
            : requestId;

        return new AiRequestContext(
            selected.companyId(),
            selected.orgId(),
            identity.userId(),
            effectiveRequestId
        );
    }

    private boolean isIntegrationServiceAuth(String authorization) {
        if (integrationServiceToken.isBlank()) return false;
        if (authorization == null || authorization.isBlank()) return false;
        if (!authorization.startsWith("Bearer ")) return false;
        String token = authorization.substring("Bearer ".length()).trim();
        return integrationServiceToken.equals(token);
    }

    private TenancyService.OrganizationMembershipView selectOrganization(
        List<TenancyService.OrganizationMembershipView> organizations,
        String requestedCompanyId,
        String requestedOrgId
    ) {
        if (requestedOrgId != null && !requestedOrgId.isBlank()) {
            return organizations.stream()
                .filter(item -> requestedOrgId.equals(item.orgId()))
                .findFirst()
                .orElseThrow(() -> new IllegalArgumentException("org_id invalido o sin acceso"));
        }

        if (requestedCompanyId != null && !requestedCompanyId.isBlank()) {
            return organizations.stream()
                .filter(item -> requestedCompanyId.equals(item.companyId()))
                .findFirst()
                .orElseThrow(() -> new IllegalArgumentException("company_id invalido o sin acceso"));
        }

        if (organizations.size() == 1) {
            return organizations.get(0);
        }
        throw new IllegalArgumentException("Debes indicar org_id o company_id cuando tienes multiples organizaciones");
    }
}
