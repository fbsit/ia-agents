package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Fase 23: uso del tenant (libro billable_events del AI Engine). Solo conteos, sin precios.
 * GET /usage?org_id&company_id&from=YYYY-MM-DD&to=YYYY-MM-DD; el tenant se valida por membresia.
 */
@RestController
public class UsageController {
    private final AiGatewayService aiGatewayService;

    public UsageController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/usage")
    public Object usage(@RequestParam(value = "company_id", required = false) String companyId,
                        @RequestParam(value = "org_id", required = false) String orgId,
                        @RequestParam(value = "from", required = false) String from,
                        @RequestParam(value = "to", required = false) String to,
                        @RequestHeader(value = "Authorization", required = false) String authorization,
                        @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        StringBuilder query = new StringBuilder();
        if (from != null && !from.isBlank()) {
            query.append(query.length() == 0 ? "?" : "&").append("from=").append(encode(from.trim()));
        }
        if (to != null && !to.isBlank()) {
            query.append(query.length() == 0 ? "?" : "&").append("to=").append(encode(to.trim()));
        }
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", "/usage" + query, null);
    }

    private static String encode(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8);
    }
}
