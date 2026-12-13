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
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Tareas largas del agente en segundo plano: el agente propone un plan, el dueno lo aprueba con presupuesto y pasos, y
 * el resultado queda como borrador. Tenant por membresia; mutaciones auditadas.
 */
@RestController
public class AgentTasksController {
    private final AiGatewayService aiGatewayService;

    public AgentTasksController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/tasks")
    public Object overview(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId), null);
    }

    @PostMapping("/agents/{agentId}/tasks")
    public Object create(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId),
            only(body, List.of("request", "title", "budget_usd", "max_steps")));
    }

    @GetMapping("/agents/{agentId}/tasks/{taskId}")
    public Object get(
        @PathVariable String agentId,
        @PathVariable String taskId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId) + "/" + encode(taskId), null);
    }

    @PostMapping("/agents/{agentId}/tasks/{taskId}/{decision:approve|reject|cancel}")
    public Object decide(
        @PathVariable String agentId,
        @PathVariable String taskId,
        @PathVariable String decision,
        @RequestBody(required = false) Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        Map<String, Object> payload = "approve".equals(decision) ? only(body, List.of("budget_usd", "max_steps")) : Map.of();
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            base(agentId) + "/" + encode(taskId) + "/" + decision, payload);
    }

    private static String base(String agentId) {
        return "/agents/" + encode(agentId) + "/tasks";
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
