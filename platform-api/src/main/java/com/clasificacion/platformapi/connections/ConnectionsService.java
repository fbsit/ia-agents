package com.clasificacion.platformapi.connections;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.ai.exception.AiEngineException;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.clasificacion.platformapi.audit.AuditRecord;
import com.clasificacion.platformapi.audit.AuditService;
import com.clasificacion.platformapi.auth.service.AuthService;
import com.clasificacion.platformapi.catalog.exception.CatalogException;
import com.clasificacion.platformapi.tenancy.repository.JdbcOrganizationRepository;
import jakarta.servlet.http.HttpServletRequest;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.function.Supplier;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.client.ResourceAccessException;

/**
 * Conexiones nativas (Gmail, Slack) por tenant. Spring es dueno del state OAuth firmado y
 * de las URLs publicas; el AI Engine canjea el codigo, cifra y guarda los tokens (nunca
 * vuelven por esta API) y hace las llamadas reales a los proveedores.
 */
@Service
public class ConnectionsService {
    private static final Logger log = LoggerFactory.getLogger(ConnectionsService.class);
    static final Set<String> PROVIDERS = Set.of("gmail", "slack");

    private final AuthService authService;
    private final JdbcOrganizationRepository organizations;
    private final AiEngineClient aiEngineClient;
    private final OAuthStateService stateService;
    private final AuditService auditService;
    private final String redirectBase;
    private final String consoleBase;
    private final String aiPublicBase;
    static final Set<String> ADMIN_ROLES = Set.of("owner", "admin");

    public ConnectionsService(
        AuthService authService,
        JdbcOrganizationRepository organizations,
        AiEngineClient aiEngineClient,
        OAuthStateService stateService,
        AuditService auditService,
        @Value("${app.connections.redirect-base:http://localhost:8081}") String redirectBase,
        @Value("${app.connections.console-base-url:http://localhost:3000}") String consoleBase,
        @Value("${app.ai-engine.public-base-url:http://localhost:8080/api}") String aiPublicBase
    ) {
        this.authService = authService;
        this.organizations = organizations;
        this.aiEngineClient = aiEngineClient;
        this.stateService = stateService;
        this.auditService = auditService;
        this.redirectBase = redirectBase.replaceAll("/+$", "");
        this.consoleBase = consoleBase.replaceAll("/+$", "");
        this.aiPublicBase = aiPublicBase.replaceAll("/+$", "");
    }

    public String redirectUri(String provider) {
        return redirectBase + "/connections/oauth/" + provider + "/callback";
    }

    public Object list(String authorization, String orgId, String companyId) {
        AiRequestContext context = context(authorization, orgId, companyId);
        Object payload = call(() -> aiEngineClient.internalRequest(context, "GET", "/connections", null));
        if (payload instanceof Map<?, ?> map) {
            Map<String, Object> enriched = new LinkedHashMap<>();
            map.forEach((key, value) -> enriched.put(String.valueOf(key), value));
            Map<String, Object> urls = new LinkedHashMap<>();
            urls.put("gmail_redirect_uri", redirectUri("gmail"));
            urls.put("slack_redirect_uri", redirectUri("slack"));
            urls.put("console_base_url", consoleBase);
            urls.putAll(webhookUrls(map.get("providers")));
            enriched.put("urls", urls);
            return enriched;
        }
        return payload;
    }

    /** URLs publicas que el tenant pega en Slack / Pub/Sub (por app_key si tiene app propia). */
    private Map<String, Object> webhookUrls(Object providers) {
        Map<String, Object> urls = new LinkedHashMap<>();
        String root = aiPublicBase.endsWith("/api") ? aiPublicBase.substring(0, aiPublicBase.length() - 4) : aiPublicBase;
        if (providers instanceof Map<?, ?> map) {
            if (map.get("slack") instanceof Map<?, ?> slack && slack.get("events_path") != null) {
                urls.put("slack_events_url", root + slack.get("events_path"));
            }
            if (map.get("gmail") instanceof Map<?, ?> gmail && gmail.get("push_path") != null) {
                urls.put("gmail_push_url", root + gmail.get("push_path") + "?token=<token de push>");
            }
        }
        return urls;
    }

    public Object listApps(String authorization, String orgId, String companyId) {
        AiRequestContext context = context(authorization, orgId, companyId);
        Object payload = call(() -> aiEngineClient.internalRequest(context, "GET", "/connections/apps", null));
        Map<String, Object> result = new LinkedHashMap<>();
        if (payload instanceof Map<?, ?> map) {
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
            Map<String, Object> urls = new LinkedHashMap<>();
            urls.put("gmail_redirect_uri", redirectUri("gmail"));
            urls.put("slack_redirect_uri", redirectUri("slack"));
            urls.putAll(webhookUrls(map.get("providers")));
            result.put("urls", urls);
        }
        result.put("can_manage", canManage(authorization, orgId));
        return result;
    }

    public Object saveApp(String authorization, String provider, Map<String, Object> body) {
        requireProvider(provider);
        String orgId = body == null ? null : stringOrNull(body.get("org_id"));
        String companyId = body == null ? null : stringOrNull(body.get("company_id"));
        AiRequestContext context = context(authorization, orgId, companyId);
        requireManager(authorization, orgId);
        Map<String, Object> payload = new LinkedHashMap<>();
        for (String key : List.of("client_id", "client_secret", "signing_secret", "pubsub_topic", "push_token", "rotate_app_key")) {
            if (body.containsKey(key)) {
                payload.put(key, body.get(key));
            }
        }
        return call(() -> aiEngineClient.internalRequest(context, "PUT", "/connections/apps/" + provider, payload));
    }

    public Object deleteApp(String authorization, String provider, String orgId, String companyId) {
        requireProvider(provider);
        AiRequestContext context = context(authorization, orgId, companyId);
        requireManager(authorization, orgId);
        return call(() -> aiEngineClient.internalRequest(context, "DELETE", "/connections/apps/" + provider, null));
    }

    private boolean canManage(String authorization, String orgId) {
        return authService.me(authorization).memberships().stream()
            .anyMatch(item -> item.orgId().equals(orgId) && item.role() != null && ADMIN_ROLES.contains(item.role().toLowerCase()));
    }

    private void requireManager(String authorization, String orgId) {
        if (!canManage(authorization, orgId)) {
            throw new CatalogException(HttpStatus.FORBIDDEN, "Solo owner o admin del tenant pueden gestionar las credenciales OAuth");
        }
    }

    private static String stringOrNull(Object value) {
        return value == null ? null : String.valueOf(value).trim();
    }

    public Map<String, Object> authorize(String authorization, String provider, String orgId, String companyId) {
        return authorize(authorization, provider, orgId, companyId, null);
    }

    /** scopeSet: "workspace" amplia permisos de Google (Calendar, Drive, Sheets) con include_granted_scopes. */
    public Map<String, Object> authorize(String authorization, String provider, String orgId, String companyId, String scopeSet) {
        requireProvider(provider);
        AiRequestContext context = context(authorization, orgId, companyId);
        OAuthStateService.State state = stateService.issue(provider, context.orgId(), context.companyId(), context.userId());
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("state", state.token());
        body.put("nonce", state.nonce());
        body.put("redirect_uri", redirectUri(provider));
        if (scopeSet != null && !scopeSet.isBlank()) {
            body.put("scope_set", scopeSet);
        }
        Object payload = call(() -> aiEngineClient.internalRequest(context, "POST", "/connections/" + provider + "/authorize-url", body));
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("provider", provider);
        result.put("authorization_url", payload instanceof Map<?, ?> map ? map.get("authorization_url") : null);
        result.put("redirect_uri", redirectUri(provider));
        result.put("expires_in", OAuthStateService.TTL_SECONDS);
        return result;
    }

    /** Callback publico del proveedor: valida el state y redirige a la consola con el resultado. */
    public URI callback(String provider, String code, String state, String error, HttpServletRequest request) {
        requireProvider(provider);
        long started = System.nanoTime();
        OAuthStateService.Claims claims = stateService.verify(provider, state);
        String base = consoleBase + "/tenants/" + encode(claims.orgId()) + "?tab=conexiones&provider=" + provider;
        if (error != null && !error.isBlank()) {
            String message = "access_denied".equals(error) ? "Autorizacion cancelada en " + label(provider) : "El proveedor devolvio: " + error;
            audit(claims, request, started, 400, null, "provider_error=" + error);
            return URI.create(base + "&error=" + encode(message));
        }
        if (code == null || code.isBlank()) {
            audit(claims, request, started, 400, null, "sin codigo");
            return URI.create(base + "&error=" + encode("El proveedor no envio el codigo de autorizacion"));
        }
        AiRequestContext context = new AiRequestContext(claims.companyId(), claims.orgId(), claims.userId(), UUID.randomUUID().toString());
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("code", code);
        body.put("nonce", claims.nonce());
        body.put("redirect_uri", redirectUri(provider));
        try {
            Object payload = aiEngineClient.internalRequest(context, "POST", "/connections/" + provider + "/exchange", body);
            String connectionId = null;
            String account = null;
            if (payload instanceof Map<?, ?> map) {
                connectionId = map.get("connection_id") == null ? null : String.valueOf(map.get("connection_id"));
                account = map.get("account_label") == null ? null : String.valueOf(map.get("account_label"));
            }
            audit(claims, request, started, 200, connectionId, "provider=" + provider + (account == null ? "" : "; account=" + account));
            return URI.create(base + "&ok=" + encode(account == null ? provider : account));
        } catch (AiEngineException exc) {
            audit(claims, request, started, exc.statusCode(), null, "error=" + truncate(exc.getMessage()));
            return URI.create(base + "&error=" + encode(exc.getMessage()));
        } catch (ResourceAccessException exc) {
            audit(claims, request, started, 502, null, "AI engine no disponible");
            return URI.create(base + "&error=" + encode("AI Engine no disponible para completar la conexion"));
        }
    }

    public Object test(String authorization, String connectionId, String orgId, String companyId) {
        AiRequestContext context = context(authorization, orgId, companyId);
        return call(() -> aiEngineClient.internalRequest(context, "POST", "/connections/" + encode(connectionId) + "/test", Map.of()));
    }

    public Object delete(String authorization, String connectionId, String orgId, String companyId) {
        AiRequestContext context = context(authorization, orgId, companyId);
        return call(() -> aiEngineClient.internalRequest(context, "DELETE", "/connections/" + encode(connectionId), null));
    }

    public Object slackChannels(String authorization, String connectionId, String orgId, String companyId) {
        AiRequestContext context = context(authorization, orgId, companyId);
        return call(() -> aiEngineClient.internalRequest(context, "GET", "/connections/" + encode(connectionId) + "/slack/channels", null));
    }

    // ------------------------------------------------------------------ helpers

    private void audit(OAuthStateService.Claims claims, HttpServletRequest request, long started, int status, String resourceId, String detail) {
        try {
            auditService.record(new AuditRecord(
                claims.userId(),
                null,
                claims.orgId(),
                claims.companyId(),
                "connection.create",
                "connection",
                resourceId,
                status,
                status < 400 ? "success" : "failure",
                AuditService.clientIp(request),
                request.getHeader("User-Agent"),
                (System.nanoTime() - started) / 1_000_000L,
                detail
            ));
        } catch (RuntimeException exc) {
            log.warn("connection_audit_failed detail={}", exc.getMessage());
        }
    }

    private void requireProvider(String provider) {
        if (!PROVIDERS.contains(provider)) {
            throw new CatalogException(HttpStatus.NOT_FOUND, "Proveedor no soportado: " + provider);
        }
    }

    private AiRequestContext context(String authorization, String orgId, String companyId) {
        if (orgId == null || orgId.isBlank() || companyId == null || companyId.isBlank()) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "Faltan org_id y company_id");
        }
        var profile = authService.me(authorization);
        var organization = organizations.findById(orgId)
            .orElseThrow(() -> new CatalogException(HttpStatus.BAD_REQUEST, "org_id invalido"));
        if (!organization.companyId().equals(companyId)) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "company_id no coincide con org_id");
        }
        boolean member = profile.memberships().stream().anyMatch(item -> item.orgId().equals(orgId));
        if (!member) {
            throw new CatalogException(HttpStatus.FORBIDDEN, "No tienes acceso a ese org_id");
        }
        return new AiRequestContext(companyId, orgId, profile.user().userId(), UUID.randomUUID().toString());
    }

    private Object call(Supplier<Object> supplier) {
        try {
            return supplier.get();
        } catch (AiEngineException exc) {
            HttpStatus status = HttpStatus.resolve(exc.statusCode());
            if (status == null || status.is5xxServerError()) {
                status = HttpStatus.BAD_GATEWAY;
            }
            throw new CatalogException(status, exc.getMessage());
        } catch (ResourceAccessException exc) {
            throw new CatalogException(HttpStatus.BAD_GATEWAY, "AI engine no disponible: " + exc.getMessage());
        }
    }

    private static String label(String provider) {
        return "gmail".equals(provider) ? "Google" : "Slack";
    }

    private static String truncate(String value) {
        if (value == null) {
            return "";
        }
        return value.length() > 160 ? value.substring(0, 160) : value;
    }

    private static String encode(String value) {
        return URLEncoder.encode(value == null ? "" : value, StandardCharsets.UTF_8).replace("+", "%20");
    }
}
