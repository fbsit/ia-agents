package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Tope de gasto mensual por agente: ajustes (activo, tope en USD, aviso en %, accion al llegar al tope)
 * y gasto del mes. El motor calcula el gasto y aplica el tope en cada turno de chat.
 * Tenant por membresia; los cambios quedan en la auditoria (AuditFilter).
 */
@RestController
public class AgentBudgetController {
    private static final List<String> FIELDS = List.of("enabled", "monthly_limit_usd", "warn_percent", "action", "block_message");

    private final AiGatewayService aiGatewayService;

    public AgentBudgetController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/budget")
    public Object status(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", path(agentId), null);
    }

    @PutMapping("/agents/{agentId}/budget")
    public Object save(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        Map<String, Object> payload = new LinkedHashMap<>();
        if (body != null) {
            for (String key : FIELDS) {
                if (body.containsKey(key)) {
                    payload.put(key, body.get(key));
                }
            }
        }
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "PUT", path(agentId), payload);
    }

    private static String path(String agentId) {
        return "/agents/" + URLEncoder.encode(agentId, StandardCharsets.UTF_8).replace("+", "%20") + "/budget";
    }
}
