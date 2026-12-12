package com.clasificacion.platformapi.ai.controller;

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
 * Fase 21: memoria por persona del agente (configuracion, secreto de identidad del widget,
 * personas, memorias, derecho al olvido, sesiones y resumen compacto de conversaciones).
 * Tenant por membresia (como el chat); las mutaciones quedan en la auditoria (AuditFilter).
 */
@RestController
public class MemoryController {
    private final AiGatewayService aiGatewayService;

    public MemoryController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/memory/config")
    public Object getConfig(@PathVariable String agentId,
                            @RequestParam(value = "company_id", required = false) String companyId,
                            @RequestParam(value = "org_id", required = false) String orgId,
                            @RequestHeader(value = "Authorization", required = false) String authorization,
                            @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", base(agentId) + "/config", null);
    }

    @PutMapping("/agents/{agentId}/memory/config")
    public Object saveConfig(@PathVariable String agentId, @RequestBody Map<String, Object> body,
                             @RequestParam(value = "company_id", required = false) String companyId,
                             @RequestParam(value = "org_id", required = false) String orgId,
                             @RequestHeader(value = "Authorization", required = false) String authorization,
                             @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("config", body.get("config") instanceof Map<?, ?> config ? config : body);
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "PUT", base(agentId) + "/config", payload);
    }

    @PostMapping("/agents/{agentId}/memory/identity-secret/rotate")
    public Object rotateSecret(@PathVariable String agentId,
                               @RequestParam(value = "company_id", required = false) String companyId,
                               @RequestParam(value = "org_id", required = false) String orgId,
                               @RequestHeader(value = "Authorization", required = false) String authorization,
                               @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/identity-secret/rotate", Map.of());
    }

    @GetMapping("/agents/{agentId}/memory/subjects")
    public Object subjects(@PathVariable String agentId,
                           @RequestParam(value = "q", required = false) String query,
                           @RequestParam(value = "company_id", required = false) String companyId,
                           @RequestParam(value = "org_id", required = false) String orgId,
                           @RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        String suffix = query == null || query.isBlank() ? "" : "?q=" + encode(query.trim());
        return proxy(authorization, requestId, companyId, orgId, "GET", base(agentId) + "/subjects" + suffix, null);
    }

    @GetMapping("/agents/{agentId}/memory/subjects/{kind}/{subjectId}")
    public Object subject(@PathVariable String agentId, @PathVariable String kind, @PathVariable String subjectId,
                          @RequestParam(value = "company_id", required = false) String companyId,
                          @RequestParam(value = "org_id", required = false) String orgId,
                          @RequestHeader(value = "Authorization", required = false) String authorization,
                          @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", subjectPath(agentId, kind, subjectId), null);
    }

    @GetMapping("/agents/{agentId}/memory/subjects/{kind}/{subjectId}/export")
    public Object export(@PathVariable String agentId, @PathVariable String kind, @PathVariable String subjectId,
                         @RequestParam(value = "company_id", required = false) String companyId,
                         @RequestParam(value = "org_id", required = false) String orgId,
                         @RequestHeader(value = "Authorization", required = false) String authorization,
                         @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", subjectPath(agentId, kind, subjectId) + "/export", null);
    }

    @PostMapping("/agents/{agentId}/memory/subjects/{kind}/{subjectId}/forget-all")
    public Object forgetAll(@PathVariable String agentId, @PathVariable String kind, @PathVariable String subjectId,
                            @RequestBody(required = false) Map<String, Object> body,
                            @RequestParam(value = "company_id", required = false) String companyId,
                            @RequestParam(value = "org_id", required = false) String orgId,
                            @RequestHeader(value = "Authorization", required = false) String authorization,
                            @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("delete_transcripts", body != null && Boolean.TRUE.equals(body.get("delete_transcripts")));
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST",
            subjectPath(agentId, kind, subjectId) + "/forget-all", payload);
    }

    @PostMapping("/agents/{agentId}/memory/items/{itemId}")
    public Object editItem(@PathVariable String agentId, @PathVariable String itemId, @RequestBody Map<String, Object> body,
                           @RequestParam(value = "company_id", required = false) String companyId,
                           @RequestParam(value = "org_id", required = false) String orgId,
                           @RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        Map<String, Object> payload = new LinkedHashMap<>();
        for (String key : new String[] {"content", "type", "topic", "importance", "due_date", "due_time", "status"}) {
            if (body.containsKey(key)) {
                payload.put(key, body.get(key));
            }
        }
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST",
            base(agentId) + "/items/" + encode(itemId), payload);
    }

    @PostMapping("/agents/{agentId}/memory/items/{itemId}/forget")
    public Object forgetItem(@PathVariable String agentId, @PathVariable String itemId,
                             @RequestParam(value = "company_id", required = false) String companyId,
                             @RequestParam(value = "org_id", required = false) String orgId,
                             @RequestHeader(value = "Authorization", required = false) String authorization,
                             @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/items/" + encode(itemId) + "/forget", Map.of());
    }

    @GetMapping("/agents/{agentId}/memory/sessions/{sessionId}/extraction")
    public Object extraction(@PathVariable String agentId, @PathVariable String sessionId,
                             @RequestParam(value = "company_id", required = false) String companyId,
                             @RequestParam(value = "org_id", required = false) String orgId,
                             @RequestHeader(value = "Authorization", required = false) String authorization,
                             @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", base(agentId) + "/sessions/" + encode(sessionId) + "/extraction", null);
    }

    @PostMapping("/agents/{agentId}/memory/sessions/{sessionId}/end")
    public Object endSession(@PathVariable String agentId, @PathVariable String sessionId,
                             @RequestParam(value = "company_id", required = false) String companyId,
                             @RequestParam(value = "org_id", required = false) String orgId,
                             @RequestHeader(value = "Authorization", required = false) String authorization,
                             @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/sessions/" + encode(sessionId) + "/end", Map.of());
    }

    @GetMapping("/agents/{agentId}/conversations/{sessionId}/summary")
    public Object conversationSummary(@PathVariable String agentId, @PathVariable String sessionId,
                                      @RequestParam(value = "company_id", required = false) String companyId,
                                      @RequestParam(value = "org_id", required = false) String orgId,
                                      @RequestHeader(value = "Authorization", required = false) String authorization,
                                      @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET",
            "/agents/" + encode(agentId) + "/conversations/" + encode(sessionId) + "/summary", null);
    }

    private Object proxy(String authorization, String requestId, String companyId, String orgId, String method, String path, Object body) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, method, path, body);
    }

    private static String base(String agentId) {
        return "/agents/" + encode(agentId) + "/memory";
    }

    private static String subjectPath(String agentId, String kind, String subjectId) {
        return base(agentId) + "/subjects/" + encode(kind) + "/" + encode(subjectId);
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
