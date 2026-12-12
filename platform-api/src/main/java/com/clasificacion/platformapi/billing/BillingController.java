package com.clasificacion.platformapi.billing;

import com.clasificacion.platformapi.ai.service.AiGatewayService;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Plan y facturacion de la empresa: plan vigente, limites y uso del mes, planes disponibles por moneda,
 * checkout con el proveedor de pago que corresponda (Stripe, Mercado Pago o transferencia) y cancelacion.
 * Leer: operator. Contratar o cancelar: admin (regla por metodo HTTP de OrgRoleGuard). Auditado (billing.*).
 * Los webhooks de los proveedores llegan directo al motor (/api/public/billing/webhooks/{proveedor}).
 */
@RestController
public class BillingController {
    private static final List<String> CHECKOUT_FIELDS = List.of("plan_key", "currency", "provider", "email", "success_url", "cancel_url");

    private final AiGatewayService aiGatewayService;

    public BillingController(AiGatewayService aiGatewayService) {
        this.aiGatewayService = aiGatewayService;
    }

    @GetMapping("/billing")
    public Object view(@RequestParam(value = "company_id", required = false) String companyId,
                       @RequestParam(value = "org_id", required = false) String orgId,
                       @RequestHeader(value = "Authorization", required = false) String authorization,
                       @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "GET", "/billing", null);
    }

    @PostMapping("/billing/checkout")
    public Object checkout(@RequestBody Map<String, Object> body,
                           @RequestParam(value = "company_id", required = false) String companyId,
                           @RequestParam(value = "org_id", required = false) String orgId,
                           @RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        Map<String, Object> payload = new LinkedHashMap<>();
        for (String key : CHECKOUT_FIELDS) {
            if (body != null && body.containsKey(key)) {
                payload.put(key, body.get(key));
            }
        }
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", "/billing/checkout", payload);
    }

    @PostMapping("/billing/cancel")
    public Object cancel(@RequestParam(value = "company_id", required = false) String companyId,
                         @RequestParam(value = "org_id", required = false) String orgId,
                         @RequestHeader(value = "Authorization", required = false) String authorization,
                         @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return aiGatewayService.agentProxy(authorization, requestId, companyId, orgId, "POST", "/billing/cancel", null);
    }
}
