package com.clasificacion.platformapi.connections;

import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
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
 * Conexiones Gmail / Slack por tenant (fase 16).
 * Todas exigen Bearer + membresia del org, salvo el callback OAuth (publico, protegido por el
 * state firmado). Las mutaciones quedan en la auditoria por el AuditFilter existente; el
 * callback se audita a mano como connection.create.
 */
@RestController
public class ConnectionsController {
    private final ConnectionsService service;
    private final StandardActionsService standardActions;

    public ConnectionsController(ConnectionsService service, StandardActionsService standardActions) {
        this.service = service;
        this.standardActions = standardActions;
    }

    /** Fase 19: catalogo de acciones estandar y su estado en el tenant (flujo existente / version). */
    @GetMapping("/connections/standard-actions")
    public Object listStandardActions(
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestParam("org_id") String orgId,
        @RequestParam("company_id") String companyId
    ) {
        return standardActions.list(authorization, orgId, companyId);
    }

    /** Fase 19: crea o actualiza y publica (idempotente) los flujos de acciones estandar del tenant. */
    @PostMapping("/connections/standard-actions")
    public Object provisionStandardActions(
        @RequestBody Map<String, Object> body,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return standardActions.provision(authorization, body);
    }

    @GetMapping("/connections")
    public Object list(
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestParam("org_id") String orgId,
        @RequestParam("company_id") String companyId
    ) {
        return service.list(authorization, orgId, companyId);
    }

    @GetMapping("/connections/apps")
    public Object listApps(
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestParam("org_id") String orgId,
        @RequestParam("company_id") String companyId
    ) {
        return service.listApps(authorization, orgId, companyId);
    }

    /** Crea o rota la app OAuth del tenant. Secretos de solo escritura: campo vacio = conservar. */
    @PutMapping("/connections/apps/{provider}")
    public Object saveApp(
        @PathVariable String provider,
        @RequestBody Map<String, Object> body,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return service.saveApp(authorization, provider, body);
    }

    /** Elimina la app del tenant: rechazado (409) mientras haya cuentas conectadas con ella. */
    @DeleteMapping("/connections/apps/{provider}")
    public Object deleteApp(
        @PathVariable String provider,
        @RequestParam("org_id") String orgId,
        @RequestParam("company_id") String companyId,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return service.deleteApp(authorization, provider, orgId, companyId);
    }

    @PostMapping("/connections/{provider}/authorize")
    public Map<String, Object> authorize(
        @PathVariable String provider,
        @RequestBody Map<String, Object> body,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return service.authorize(authorization, provider, text(body, "org_id"), text(body, "company_id"), text(body, "scope_set"));
    }

    @GetMapping("/connections/oauth/{provider}/callback")
    public ResponseEntity<Void> callback(
        @PathVariable String provider,
        @RequestParam(value = "code", required = false) String code,
        @RequestParam(value = "state", required = false) String state,
        @RequestParam(value = "error", required = false) String error,
        HttpServletRequest request
    ) {
        var location = service.callback(provider, code, state, error, request);
        HttpHeaders headers = new HttpHeaders();
        headers.setLocation(location);
        headers.setCacheControl("no-store");
        return new ResponseEntity<>(headers, HttpStatus.FOUND);
    }

    @PostMapping("/connections/{connectionId}/test")
    public Object test(
        @PathVariable String connectionId,
        @RequestBody(required = false) Map<String, Object> body,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return service.test(authorization, connectionId, orgId != null ? orgId : text(body, "org_id"), companyId != null ? companyId : text(body, "company_id"));
    }

    @DeleteMapping("/connections/{connectionId}")
    public Object delete(
        @PathVariable String connectionId,
        @RequestParam("org_id") String orgId,
        @RequestParam("company_id") String companyId,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return service.delete(authorization, connectionId, orgId, companyId);
    }

    @GetMapping("/connections/{connectionId}/slack/channels")
    public Object slackChannels(
        @PathVariable String connectionId,
        @RequestParam("org_id") String orgId,
        @RequestParam("company_id") String companyId,
        @RequestHeader(value = "Authorization", required = false) String authorization
    ) {
        return service.slackChannels(authorization, connectionId, orgId, companyId);
    }

    private static String text(Map<String, Object> body, String key) {
        if (body == null || body.get(key) == null) {
            return null;
        }
        return String.valueOf(body.get(key)).trim();
    }
}
