package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import com.clasificacion.platformapi.security.OrgRole;
import com.clasificacion.platformapi.security.RequireRole;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Calidad del agente: feedback de respuestas, comparacion de backends de retrieval,
 * decisiones RAG y reindexado asincrono. Proxy a /internal/ai/agents/{id}/... con el tenant
 * resuelto por membresia (company_id / org_id por query o en el cuerpo).
 *
 * Roles: feedback y lecturas -> operator; registrar una decision RAG y lanzar un reindexado
 * -> admin (regla por defecto de OrgRoleGuard para POST).
 */
@RestController
public class AgentQualityController {
    private final AiGatewayService aiGatewayService;

    public AgentQualityController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @PostMapping("/agents/{agentId}/feedback")
    @RequireRole(OrgRole.OPERATOR)
    public Object recordFeedback(@PathVariable String agentId, @RequestBody Map<String, Object> body,
                                 @RequestParam(value = "company_id", required = false) String companyId,
                                 @RequestParam(value = "org_id", required = false) String orgId,
                                 @RequestHeader(value = "Authorization", required = false) String authorization,
                                 @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"),
            pick(orgId, body, "org_id"), "POST", base(agentId) + "/feedback", withoutTenant(body));
    }

    @GetMapping("/agents/{agentId}/retrieval/compare")
    public Object compareRetrieval(@PathVariable String agentId,
                                   @RequestParam(value = "since_days", required = false, defaultValue = "30") int sinceDays,
                                   @RequestParam(value = "company_id", required = false) String companyId,
                                   @RequestParam(value = "org_id", required = false) String orgId,
                                   @RequestHeader(value = "Authorization", required = false) String authorization,
                                   @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        int days = Math.max(1, Math.min(sinceDays, 365));
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET",
            base(agentId) + "/retrieval/compare?since_days=" + days, null);
    }

    @PostMapping("/agents/{agentId}/retrieval/decision")
    public Object saveRagDecision(@PathVariable String agentId, @RequestBody Map<String, Object> body,
                                  @RequestParam(value = "company_id", required = false) String companyId,
                                  @RequestParam(value = "org_id", required = false) String orgId,
                                  @RequestHeader(value = "Authorization", required = false) String authorization,
                                  @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"),
            pick(orgId, body, "org_id"), "POST", base(agentId) + "/retrieval/decision", withoutTenant(body));
    }

    @GetMapping("/agents/{agentId}/retrieval/decision-history")
    public Object ragDecisionHistory(@PathVariable String agentId,
                                     @RequestParam(value = "company_id", required = false) String companyId,
                                     @RequestParam(value = "org_id", required = false) String orgId,
                                     @RequestHeader(value = "Authorization", required = false) String authorization,
                                     @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET",
            base(agentId) + "/retrieval/decision-history", null);
    }

    /** Encola un reindexado; el motor responde 202 con el build y Spring lo pasa tal cual. */
    @PostMapping("/agents/{agentId}/index/builds")
    public ResponseEntity<Object> startIndexBuild(@PathVariable String agentId,
                                                  @RequestBody(required = false) Map<String, Object> body,
                                                  @RequestParam(value = "company_id", required = false) String companyId,
                                                  @RequestParam(value = "org_id", required = false) String orgId,
                                                  @RequestHeader(value = "Authorization", required = false) String authorization,
                                                  @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return aiGatewayService.agentProxyEntity(authorization, requestId, pick(companyId, body, "company_id"),
            pick(orgId, body, "org_id"), "POST", base(agentId) + "/index/builds", withoutTenant(body));
    }

    @GetMapping("/agents/{agentId}/index/builds/{buildId}")
    public ResponseEntity<Object> getIndexBuild(@PathVariable String agentId, @PathVariable String buildId,
                                                @RequestParam(value = "company_id", required = false) String companyId,
                                                @RequestParam(value = "org_id", required = false) String orgId,
                                                @RequestHeader(value = "Authorization", required = false) String authorization,
                                                @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return aiGatewayService.agentProxyEntity(authorization, requestId, companyId, orgId, "GET",
            base(agentId) + "/index/builds/" + encode(buildId), null);
    }

    private static String base(String agentId) {
        return "/agents/" + encode(agentId);
    }

    private static Map<String, Object> withoutTenant(Map<String, Object> body) {
        if (body == null) {
            return Map.of();
        }
        var copy = new java.util.LinkedHashMap<>(body);
        copy.remove("company_id");
        copy.remove("org_id");
        return copy;
    }

    private static String pick(String query, Map<String, Object> body, String key) {
        if (query != null && !query.isBlank()) {
            return query;
        }
        Object value = body == null ? null : body.get(key);
        return value == null ? null : String.valueOf(value);
    }

    private static String encode(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20");
    }
}
