package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Historial de versiones de la configuracion del agente (agente, memoria, herramientas, voz y tope de gasto).
 * El motor registra una version en cada guardado; aqui solo se consulta, compara y restaura.
 * Restaurar es una mutacion (rol admin por OrgRoleGuard) y queda en la auditoria como agent.version.restore.
 */
@RestController
public class AgentVersionController {
    private final AiGatewayService aiGatewayService;

    public AgentVersionController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/versions")
    public Object list(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId), null);
    }

    @GetMapping("/agents/{agentId}/versions/compare")
    public Object compare(
        @PathVariable String agentId,
        @RequestParam("from_v") int fromVersion,
        @RequestParam("to_v") int toVersion,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        String path = base(agentId) + "/compare?from_v=" + fromVersion + "&to_v=" + toVersion;
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", path, null);
    }

    @GetMapping("/agents/{agentId}/versions/{number}")
    public Object detail(
        @PathVariable String agentId,
        @PathVariable int number,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId) + "/" + number, null);
    }

    @PostMapping("/agents/{agentId}/versions/{number}/restore")
    public Object restore(
        @PathVariable String agentId,
        @PathVariable int number,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/" + number + "/restore", null);
    }

    private static String base(String agentId) {
        return "/agents/" + URLEncoder.encode(agentId, StandardCharsets.UTF_8).replace("+", "%20") + "/versions";
    }
}
