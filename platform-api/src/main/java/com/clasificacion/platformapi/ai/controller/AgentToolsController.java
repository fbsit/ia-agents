package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.security.OrgRole;
import com.clasificacion.platformapi.security.RequireRole;
import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Fase 18: herramientas del agente (flujos publicados como herramienta y acciones de
 * conectores del tenant) y confirmacion humana de acciones de escritura. Tenant por
 * membresia (como el chat); las mutaciones quedan en la auditoria (AuditFilter).
 */
@RestController
public class AgentToolsController {
    private final AiGatewayService aiGatewayService;

    public AgentToolsController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/tools")
    public Object getTools(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", "/agents/" + encode(agentId) + "/tools", null);
    }

    @PutMapping("/agents/{agentId}/tools")
    public Object saveTools(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("flows", body.getOrDefault("flows", java.util.List.of()));
        payload.put("connector_tools", body.getOrDefault("connector_tools", java.util.List.of()));
        payload.put("skills", body.getOrDefault("skills", java.util.List.of()));
        payload.put("connections", body.getOrDefault("connections", Map.of()));
        payload.put("bindings", body.getOrDefault("bindings", Map.of()));
        payload.put("limits", body.getOrDefault("limits", Map.of()));
        payload.put("output", body.getOrDefault("output", Map.of()));
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"),
            "PUT", "/agents/" + encode(agentId) + "/tools", payload);
    }

    @RequireRole(OrgRole.OPERATOR)
    @PostMapping("/agents/{agentId}/actions/{actionId}/{decision:confirm|cancel}")
    public Object resolveAction(
        @PathVariable String agentId,
        @PathVariable String actionId,
        @PathVariable String decision,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("session_id", body.get("session_id"));
        if (body.get("args") instanceof Map<?, ?> args) {
            payload.put("args", args);
        }
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"),
            "POST", "/agents/" + encode(agentId) + "/actions/" + encode(actionId) + "/" + decision, payload);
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
