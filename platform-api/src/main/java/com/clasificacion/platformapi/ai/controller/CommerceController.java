package com.clasificacion.platformapi.ai.controller;

import com.clasificacion.platformapi.security.OrgRole;
import com.clasificacion.platformapi.security.RequireRole;
import com.clasificacion.platformapi.ai.service.AiGatewayService;
import com.clasificacion.platformapi.connections.CommerceWorkflowService;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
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
 * Fase 22: comercio por proveedor. Conexiones de tienda del tenant (Tenant > Conexiones > Tienda),
 * flujo de compra estandar y configuracion de comercio del agente. Proxy al AI Engine con el tenant
 * resuelto por membresia; las mutaciones quedan en la auditoria (AuditFilter). Los secretos de la
 * tienda se envian solo hacia el motor (cifrados alli) y nunca vuelven: el motor devuelve pistas.
 *
 * Fase 23: al crear o actualizar una tienda activa cuyo proveedor declara un flujo de compra propio
 * (p. ej. Shopify) se crea y publica ese flujo una vez (workflow_provisioning en la respuesta);
 * GET /commerce/workflows lista los flujos de compra del tenant con proveedor, tiendas y agentes.
 */
@RestController
public class CommerceController {
    private final AiGatewayService aiGatewayService;
    private final CommerceWorkflowService workflowService;

    public CommerceController(AiGatewayService aiGatewayService, CommerceWorkflowService workflowService) {
        this.aiGatewayService = aiGatewayService;
        this.workflowService = workflowService;
    }

    @GetMapping("/commerce/workflows")
    public Object workflows(@RequestParam(value = "company_id", required = false) String companyId,
                            @RequestParam(value = "org_id", required = false) String orgId,
                            @RequestHeader(value = "Authorization", required = false) String authorization) {
        return workflowService.list(authorization, orgId, companyId);
    }

    @GetMapping("/commerce/providers")
    public Object providers(@RequestParam(value = "company_id", required = false) String companyId,
                            @RequestParam(value = "org_id", required = false) String orgId,
                            @RequestHeader(value = "Authorization", required = false) String authorization,
                            @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/commerce/providers", null);
    }

    @GetMapping("/commerce/workflow/default-graph")
    public Object defaultGraph(@RequestParam(value = "company_id", required = false) String companyId,
                               @RequestParam(value = "org_id", required = false) String orgId,
                               @RequestHeader(value = "Authorization", required = false) String authorization,
                               @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/commerce/workflow/default-graph", null);
    }

    @GetMapping("/commerce/workflow/provider-graphs")
    public Object providerGraphs(@RequestParam(value = "company_id", required = false) String companyId,
                                 @RequestParam(value = "org_id", required = false) String orgId,
                                 @RequestHeader(value = "Authorization", required = false) String authorization,
                                 @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/commerce/workflow/provider-graphs", null);
    }

    @GetMapping("/connections/stores")
    public Object listStores(@RequestParam(value = "company_id", required = false) String companyId,
                             @RequestParam(value = "org_id", required = false) String orgId,
                             @RequestHeader(value = "Authorization", required = false) String authorization,
                             @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/connections/stores", null);
    }

    @PostMapping("/connections/stores")
    public Object createStore(@RequestBody Map<String, Object> body,
                              @RequestParam(value = "company_id", required = false) String companyId,
                              @RequestParam(value = "org_id", required = false) String orgId,
                              @RequestHeader(value = "Authorization", required = false) String authorization,
                              @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        Object saved = proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST", "/connections/stores", body);
        return withWorkflow(authorization, saved);
    }

    @PostMapping("/connections/stores/migrate-legacy")
    public Object migrateLegacy(@RequestBody(required = false) Map<String, Object> body,
                                @RequestParam(value = "company_id", required = false) String companyId,
                                @RequestParam(value = "org_id", required = false) String orgId,
                                @RequestHeader(value = "Authorization", required = false) String authorization,
                                @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST",
            "/connections/stores/migrate-legacy", Map.of());
    }

    @GetMapping("/connections/stores/{connectionId}")
    public Object getStore(@PathVariable String connectionId,
                           @RequestParam(value = "company_id", required = false) String companyId,
                           @RequestParam(value = "org_id", required = false) String orgId,
                           @RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/connections/stores/" + encode(connectionId), null);
    }

    @PutMapping("/connections/stores/{connectionId}")
    public Object updateStore(@PathVariable String connectionId, @RequestBody Map<String, Object> body,
                              @RequestParam(value = "company_id", required = false) String companyId,
                              @RequestParam(value = "org_id", required = false) String orgId,
                              @RequestHeader(value = "Authorization", required = false) String authorization,
                              @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        Object saved = proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "PUT",
            "/connections/stores/" + encode(connectionId), body);
        return withWorkflow(authorization, saved);
    }

    @DeleteMapping("/connections/stores/{connectionId}")
    public Object deleteStore(@PathVariable String connectionId,
                              @RequestParam(value = "company_id", required = false) String companyId,
                              @RequestParam(value = "org_id", required = false) String orgId,
                              @RequestHeader(value = "Authorization", required = false) String authorization,
                              @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "DELETE", "/connections/stores/" + encode(connectionId), null);
    }

    @PostMapping("/connections/stores/{connectionId}/test")
    public Object testStore(@PathVariable String connectionId,
                            @RequestParam(value = "company_id", required = false) String companyId,
                            @RequestParam(value = "org_id", required = false) String orgId,
                            @RequestHeader(value = "Authorization", required = false) String authorization,
                            @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "POST", "/connections/stores/" + encode(connectionId) + "/test", Map.of());
    }

    @PostMapping("/connections/stores/{connectionId}/test-tool")
    public Object testTool(@PathVariable String connectionId, @RequestBody Map<String, Object> body,
                           @RequestParam(value = "company_id", required = false) String companyId,
                           @RequestParam(value = "org_id", required = false) String orgId,
                           @RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST",
            "/connections/stores/" + encode(connectionId) + "/test-tool", body);
    }

    @GetMapping("/agents/{agentId}/commerce")
    public Object agentCommerce(@PathVariable String agentId,
                                @RequestParam(value = "company_id", required = false) String companyId,
                                @RequestParam(value = "org_id", required = false) String orgId,
                                @RequestHeader(value = "Authorization", required = false) String authorization,
                                @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, companyId, orgId, "GET", "/agents/" + encode(agentId) + "/commerce", null);
    }

    @PutMapping("/agents/{agentId}/commerce")
    public Object saveAgentCommerce(@PathVariable String agentId, @RequestBody Map<String, Object> body,
                                    @RequestParam(value = "company_id", required = false) String companyId,
                                    @RequestParam(value = "org_id", required = false) String orgId,
                                    @RequestHeader(value = "Authorization", required = false) String authorization,
                                    @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "PUT",
            "/agents/" + encode(agentId) + "/commerce", body);
    }

    @RequireRole(OrgRole.OPERATOR)
    @PostMapping("/agents/{agentId}/commerce/simulate")
    public Object simulate(@PathVariable String agentId, @RequestBody Map<String, Object> body,
                           @RequestParam(value = "company_id", required = false) String companyId,
                           @RequestParam(value = "org_id", required = false) String orgId,
                           @RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return proxy(authorization, requestId, pick(companyId, body, "company_id"), pick(orgId, body, "org_id"), "POST",
            "/agents/" + encode(agentId) + "/commerce/simulate", body);
    }

    /** Tienda activa -> flujo de compra propio del proveedor (si lo declara), creado y publicado una sola vez. */
    private Object withWorkflow(String authorization, Object saved) {
        if (!(saved instanceof Map<?, ?> store) || !"active".equals(String.valueOf(store.get("status")))) {
            return saved;
        }
        Map<String, Object> response = new LinkedHashMap<>();
        store.forEach((key, value) -> response.put(String.valueOf(key), value));
        response.put("workflow_provisioning", workflowService.provisionForTenant(authorization, String.valueOf(store.get("org_id")),
            String.valueOf(store.get("company_id"))));
        return response;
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
