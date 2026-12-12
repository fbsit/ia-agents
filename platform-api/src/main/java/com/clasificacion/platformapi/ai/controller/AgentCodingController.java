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
 * Fase 26: tareas de codigo que el agente delega al runner local del dueno (Jarvis en su PC, con
 * Claude Code y la cuenta del usuario). El motor solo encola; el runner toma, ejecuta y reporta.
 * Tenant por membresia; las mutaciones quedan en la auditoria (AuditFilter).
 */
@RestController
public class AgentCodingController {
    private final AiGatewayService aiGatewayService;

    public AgentCodingController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/agents/{agentId}/coding")
    public Object overview(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId), null);
    }

    @PutMapping("/agents/{agentId}/coding/settings")
    public Object settings(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "PUT", base(agentId) + "/settings",
            only(body, List.of("enabled")));
    }

    @PostMapping("/agents/{agentId}/coding/runner/heartbeat")
    public Object heartbeat(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/runner/heartbeat",
            only(body, List.of("runner_id", "label", "projects")));
    }

    @PostMapping("/agents/{agentId}/coding/jobs/claim")
    public Object claim(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", base(agentId) + "/jobs/claim",
            only(body, List.of("runner_id")));
    }

    @PostMapping("/agents/{agentId}/coding/jobs/{jobId}/events")
    public Object event(
        @PathVariable String agentId,
        @PathVariable String jobId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            base(agentId) + "/jobs/" + encode(jobId) + "/events", only(body, List.of("message")));
    }

    @PostMapping("/agents/{agentId}/coding/jobs/{jobId}/complete")
    public Object complete(
        @PathVariable String agentId,
        @PathVariable String jobId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST",
            base(agentId) + "/jobs/" + encode(jobId) + "/complete", only(body, List.of("status", "summary", "result")));
    }

    @GetMapping("/agents/{agentId}/coding/jobs/{jobId}")
    public Object job(
        @PathVariable String agentId,
        @PathVariable String jobId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", base(agentId) + "/jobs/" + encode(jobId), null);
    }

    private static String base(String agentId) {
        return "/agents/" + encode(agentId) + "/coding";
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
