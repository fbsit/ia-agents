package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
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
 * Fase 24: WhatsApp Cloud API como conexion del tenant (Tenant > Conexiones > WhatsApp). Proxy al AI Engine con el
 * tenant resuelto por membresia; las mutaciones quedan en la auditoria (whatsapp.connection.*). El access token y el
 * App Secret viajan solo hacia el motor (cifrados alli) y nunca vuelven: el motor devuelve pistas enmascaradas.
 * El webhook publico de Meta llega directo al motor (/api/webhooks/whatsapp/{app_key}), no pasa por aqui.
 */
@RestController
public class WhatsAppConnectionsController {
    private final AiGatewayService aiGatewayService;

    public WhatsAppConnectionsController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/connections/whatsapp")
    public Object list(@RequestParam(value = "company_id", required = false) String companyId,
                       @RequestParam(value = "org_id", required = false) String orgId,
                       @RequestHeader(value = "Authorization", required = false) String authorization,
                       @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/connections/whatsapp", null);
    }

    @PostMapping("/connections/whatsapp")
    public Object create(@RequestBody Map<String, Object> body,
                         @RequestParam(value = "company_id", required = false) String companyId,
                         @RequestParam(value = "org_id", required = false) String orgId,
                         @RequestHeader(value = "Authorization", required = false) String authorization,
                         @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST", "/connections/whatsapp", body);
    }

    @GetMapping("/connections/whatsapp/{connectionId}")
    public Object get(@PathVariable String connectionId,
                      @RequestParam(value = "company_id", required = false) String companyId,
                      @RequestParam(value = "org_id", required = false) String orgId,
                      @RequestHeader(value = "Authorization", required = false) String authorization,
                      @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/connections/whatsapp/" + encode(connectionId), null);
    }

    @PutMapping("/connections/whatsapp/{connectionId}")
    public Object update(@PathVariable String connectionId, @RequestBody Map<String, Object> body,
                         @RequestParam(value = "company_id", required = false) String companyId,
                         @RequestParam(value = "org_id", required = false) String orgId,
                         @RequestHeader(value = "Authorization", required = false) String authorization,
                         @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "PUT",
            "/connections/whatsapp/" + encode(connectionId), body);
    }

    @DeleteMapping("/connections/whatsapp/{connectionId}")
    public Object delete(@PathVariable String connectionId,
                         @RequestParam(value = "company_id", required = false) String companyId,
                         @RequestParam(value = "org_id", required = false) String orgId,
                         @RequestHeader(value = "Authorization", required = false) String authorization,
                         @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "DELETE", "/connections/whatsapp/" + encode(connectionId), null);
    }

    @PostMapping("/connections/whatsapp/{connectionId}/test")
    public Object test(@PathVariable String connectionId,
                       @RequestParam(value = "company_id", required = false) String companyId,
                       @RequestParam(value = "org_id", required = false) String orgId,
                       @RequestHeader(value = "Authorization", required = false) String authorization,
                       @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "POST", "/connections/whatsapp/" + encode(connectionId) + "/test", Map.of());
    }

    @PostMapping("/connections/whatsapp/{connectionId}/send-test")
    public Object sendTest(@PathVariable String connectionId, @RequestBody Map<String, Object> body,
                           @RequestParam(value = "company_id", required = false) String companyId,
                           @RequestParam(value = "org_id", required = false) String orgId,
                           @RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST",
            "/connections/whatsapp/" + encode(connectionId) + "/send-test", body);
    }

    private Object proxy(String authorization, String requestId, String companyId, String orgId, String method, String path, Object body) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, method, path, body);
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
