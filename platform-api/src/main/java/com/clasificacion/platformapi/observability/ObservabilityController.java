package com.clasificacion.platformapi.observability;

import com.clasificacion.platformapi.ai.exception.AiEngineException;
import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.util.LinkedHashMap;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.client.ResourceAccessException;

/**
 * Telemetria real de chat (proxy firmado hacia /internal/ai/.../telemetry/summary del AI Engine).
 * Alcance de tenant igual que el resto de rutas de agentes: solo orgs con membresia.
 */
@RestController
public class ObservabilityController {
    private final AiGatewayService aiGatewayService;

    public ObservabilityController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/telemetry/summary")
    public Object tenantTelemetry(
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestParam(value = "from", required = false) Long from,
        @RequestParam(value = "to", required = false) Long to,
        @RequestParam(value = "days", required = false) Integer days,
        @RequestParam(value = "buckets", required = false) Integer buckets
    ) {
        return aiGatewayService.telemetrySummary(authorization, requestId, null, companyId, orgId, from, to, days, buckets);
    }

    @GetMapping("/agents/{agentId}/telemetry/summary")
    public Object agentTelemetry(
        @PathVariable String agentId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestParam(value = "from", required = false) Long from,
        @RequestParam(value = "to", required = false) Long to,
        @RequestParam(value = "days", required = false) Integer days,
        @RequestParam(value = "buckets", required = false) Integer buckets
    ) {
        return aiGatewayService.telemetrySummary(authorization, requestId, agentId, companyId, orgId, from, to, days, buckets);
    }

    @ExceptionHandler(AiEngineException.class)
    public ResponseEntity<Map<String, String>> handleAiEngine(AiEngineException exc) {
        HttpStatus status = HttpStatus.resolve(exc.statusCode());
        if (status == null) {
            status = HttpStatus.BAD_GATEWAY;
        }
        Map<String, String> body = new LinkedHashMap<>();
        body.put("detail", exc.getMessage());
        return ResponseEntity.status(status).body(body);
    }

    @ExceptionHandler(ResourceAccessException.class)
    public ResponseEntity<Map<String, String>> handleUnavailable(ResourceAccessException exc) {
        return ResponseEntity.status(HttpStatus.BAD_GATEWAY).body(Map.of("detail", "AI engine no disponible"));
    }

    @ExceptionHandler(IllegalArgumentException.class)
    public ResponseEntity<Map<String, String>> handleBadInput(IllegalArgumentException exc) {
        return ResponseEntity.status(HttpStatus.BAD_REQUEST).body(Map.of("detail", exc.getMessage()));
    }
}
