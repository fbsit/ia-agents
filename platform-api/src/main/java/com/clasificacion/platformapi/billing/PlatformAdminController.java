package com.clasificacion.platformapi.billing;

import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

/**
 * Panel de la plataforma: todas las empresas con su plan, estado, limites y uso; cambiar plan o estado,
 * ajustar limites y registrar pagos manuales (transferencia o factura). Solo PLATFORM_ADMIN_EMAILS.
 */
@RestController
public class PlatformAdminController {
    private final PlatformAdminService platformAdminService;

    public PlatformAdminController(PlatformAdminService platformAdminService) {
        this.platformAdminService = platformAdminService;
    }

    @GetMapping("/platform/me")
    public Map<String, Object> me(@RequestHeader(value = "Authorization", required = false) String authorization) {
        return Map.of("platform_admin", platformAdminService.isAdmin(authorization));
    }

    @GetMapping("/platform/overview")
    public Object overview(@RequestHeader(value = "Authorization", required = false) String authorization,
                           @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return platformAdminService.proxy(authorization, requestId, "GET", "/platform/overview", null);
    }

    @GetMapping("/platform/tenants")
    public Object tenants(@RequestHeader(value = "Authorization", required = false) String authorization,
                          @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return platformAdminService.proxy(authorization, requestId, "GET", "/platform/tenants", null);
    }

    @PutMapping("/platform/tenants/{companyId}")
    public Object updateTenant(@PathVariable String companyId, @RequestBody Map<String, Object> body,
                               @RequestHeader(value = "Authorization", required = false) String authorization,
                               @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return platformAdminService.proxy(authorization, requestId, "PUT", "/platform/tenants/" + encode(companyId), body);
    }

    @PostMapping("/platform/tenants/{companyId}/payments")
    public Object recordPayment(@PathVariable String companyId, @RequestBody Map<String, Object> body,
                                @RequestHeader(value = "Authorization", required = false) String authorization,
                                @RequestHeader(value = "X-Request-Id", required = false) String requestId) {
        return platformAdminService.proxy(authorization, requestId, "POST", "/platform/tenants/" + encode(companyId) + "/payments", body);
    }

    private static String encode(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20");
    }
}
