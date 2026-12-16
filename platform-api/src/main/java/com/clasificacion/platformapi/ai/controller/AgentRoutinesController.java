package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Rutinas programadas del agente (corren solas, solo leen y dejan avisos) y avisos al dueno. El escritorio de Jarvis
 * recoge los avisos con /notifications/claim (consulta saliente: no se abre ningun puerto en el PC). Tenant por
 * membresia; mutaciones auditadas.
 */
@RestController
public class AgentRoutinesController {
    private static final List<String> FIELDS = List.of("name", "prompt", "schedule", "timezone", "active_from", "active_to", "enabled", "can_propose",
        "browser_access");
    private final AiGatewayService aiGatewayService;

    public AgentRoutinesController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/routines")
    public Object overview(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId), null);
    }

    @PostMapping("/agents/{agentId}/routines")
    public Object create(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId), only(body, FIELDS));
    }

    @PutMapping("/agents/{agentId}/routines/settings")
    public Object settings(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "PUT", base(agentId) + "/settings",
            only(body, List.of("agent_tools", "browser_read")));
    }

    @PutMapping("/agents/{agentId}/routines/{routineId}")
    public Object update(
        @PathVariable String agentId,
        @PathVariable String routineId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "PUT",
            base(agentId) + "/" + encode(routineId), only(body, FIELDS));
    }

    @DeleteMapping("/agents/{agentId}/routines/{routineId}")
    public Object delete(
        @PathVariable String agentId,
        @PathVariable String routineId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "DELETE",
            base(agentId) + "/" + encode(routineId), null);
    }

    @PostMapping("/agents/{agentId}/routines/{routineId}/run")
    public Object run(
        @PathVariable String agentId,
        @PathVariable String routineId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            base(agentId) + "/" + encode(routineId) + "/run", Map.of());
    }

    @PostMapping("/agents/{agentId}/proposals/{actionId}/{decision:approve|reject}")
    public Object decide(
        @PathVariable String agentId,
        @PathVariable String actionId,
        @PathVariable String decision,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            "/agents/" + encode(agentId) + "/proposals/" + encode(actionId) + "/" + decision, Map.of());
    }

    @PostMapping("/agents/{agentId}/routines/proposals/resume")
    public Object resume(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/proposals/resume", Map.of());
    }

    @PostMapping("/agents/{agentId}/notifications/claim")
    public Object claim(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            "/agents/" + encode(agentId) + "/notifications/claim", Map.of());
    }

    @PostMapping("/agents/{agentId}/notifications/{notificationId}/read")
    public Object read(
        @PathVariable String agentId,
        @PathVariable String notificationId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            "/agents/" + encode(agentId) + "/notifications/" + encode(notificationId) + "/read", Map.of());
    }

    private static String base(String agentId) {
        return "/agents/" + encode(agentId) + "/routines";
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
