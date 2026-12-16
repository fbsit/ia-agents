package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.security.OrgRole;
import com.clasificacion.platformapi.security.RequireRole;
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
 * Fase 25: canal de voz del agente. Voz -> texto -> el mismo chat del agente (RAG, memoria,
 * herramientas) -> texto -> voz, todo en el AI Engine. El audio viaja en base64 dentro de JSON.
 * Tenant por membresia (como el chat); las rutas /voice/ usan el timeout largo del cliente HTTP.
 */
@RestController
public class AgentVoiceController {
    private static final List<String> CONFIG_KEYS = List.of("enabled", "role", "voice", "rate", "max_spoken_chars", "greeting");
    private static final List<String> TURN_KEYS = List.of("audio_base64", "mime_type", "text", "session_id", "preview", "speak");
    private static final List<String> SPEAK_KEYS = List.of("text", "voice", "rate");
    private static final List<String> TRANSCRIBE_KEYS = List.of("audio_base64", "mime_type");

    private final AiGatewayService aiGatewayService;

    public AgentVoiceController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/voice/catalog")
    public Object catalog(
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", "/voice/catalog", null);
    }

    @GetMapping("/agents/{agentId}/voice/config")
    public Object getConfig(
        @PathVariable String agentId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", voicePath(agentId, "config"), null);
    }

    @PutMapping("/agents/{agentId}/voice/config")
    public Object saveConfig(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"),
            "PUT", voicePath(agentId, "config"), only(body, CONFIG_KEYS));
    }

    @RequireRole(OrgRole.OPERATOR)
    @PostMapping("/agents/{agentId}/voice/turn")
    public Object turn(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"),
            "POST", voicePath(agentId, "turn"), only(body, TURN_KEYS));
    }

    @RequireRole(OrgRole.OPERATOR)
    @PostMapping("/agents/{agentId}/voice/speak")
    public Object speak(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"),
            "POST", voicePath(agentId, "speak"), only(body, SPEAK_KEYS));
    }

    @RequireRole(OrgRole.OPERATOR)
    @PostMapping("/agents/{agentId}/voice/transcribe")
    public Object transcribe(
        @PathVariable String agentId,
        @RequestBody Map<String, Object> body,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestHeader(value = "X-Request-Id", required = false) String requestId
    ) {
        return aiGatewayService.agentProxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"),
            "POST", voicePath(agentId, "transcribe"), only(body, TRANSCRIBE_KEYS));
    }

    private static String voicePath(String agentId, String action) {
        return "/agents/" + encode(agentId) + "/voice/" + action;
    }

    /** Solo las claves del contrato: company_id/org_id viajan como headers firmados, no en el cuerpo. */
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
