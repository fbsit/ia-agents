package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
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
 * Biblioteca de conocimiento del agente: los developers aportan por MCP (directo al motor con su token) y la consola
 * administra ajustes, tokens, la cola de revision y las entradas. Tenant por membresia; mutaciones auditadas.
 */
@RestController
public class AgentLibraryController {
    private static final List<String> EDIT_FIELDS = List.of("title", "kind", "system", "tags", "summary", "body", "separate");
    private final AiGatewayService aiGatewayService;

    public AgentLibraryController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/library")
    public Object overview(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId), null);
    }

    @PutMapping("/agents/{agentId}/library/settings")
    public Object settings(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "PUT", base(agentId) + "/settings",
            only(body, List.of("enabled", "review_threshold", "agent_tools", "mcp_library_only")));
    }

    @PostMapping("/agents/{agentId}/library/tokens")
    public Object createToken(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/tokens",
            only(body, List.of("label")));
    }

    @PostMapping("/agents/{agentId}/library/tokens/{tokenId}/revoke")
    public Object revokeToken(
        @PathVariable String agentId,
        @PathVariable String tokenId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            base(agentId) + "/tokens/" + encode(tokenId) + "/revoke", Map.of());
    }

    @PostMapping("/agents/{agentId}/library/contributions")
    public Object contribute(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/contributions",
            only(body, List.of("text", "project", "author")));
    }

    @GetMapping("/agents/{agentId}/library/entries/{entryId}")
    public Object entry(
        @PathVariable String agentId,
        @PathVariable String entryId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET",
            base(agentId) + "/entries/" + encode(entryId), null);
    }

    @PostMapping("/agents/{agentId}/library/entries/{entryId}/{action:approve|update|discard}")
    public Object entryAction(
        @PathVariable String agentId,
        @PathVariable String entryId,
        @PathVariable String action,
        @RequestBody(required = false) Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            base(agentId) + "/entries/" + encode(entryId) + "/" + action, only(body, EDIT_FIELDS));
    }

    private static String base(String agentId) {
        return "/agents/" + encode(agentId) + "/library";
    }

    private static Map<String, Object> only(Map<String, Object> body, List<String> keys) {
        Map<String, Object> payload = new LinkedHashMap<>();
        if (body != null) {
            for (String key : keys) {
                if (body.containsKey(key)) {
                    payload.put(key, body.get(key));
                }
            }
        }
        return payload;
    }

    private static String encode(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20");
    }
}
