package com.clasificacion.platformapi.audit;

import com.clasificacion.platformapi.auth.service.JwtTokenService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.util.ContentCachingRequestWrapper;
import org.springframework.web.util.ContentCachingResponseWrapper;

/**
 * Registra en audit_events cada request AUTENTICADA que muta estado (POST/PUT/PATCH/DELETE)
 * que pasa por el gateway. Los eventos de login/refresh/logout los registra AuthController
 * (aca se excluye /auth/**).
 *
 * <p>Nunca guarda cuerpos, passwords ni tokens: del JSON de la request solo lee org_id y
 * company_id (para el alcance), y de la respuesta solo el id del recurso creado y unos pocos
 * campos de resultado (execution_id, version, status).
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 20)
public class AuditFilter extends OncePerRequestFilter {
    private static final Set<String> MUTATING = Set.of("POST", "PUT", "PATCH", "DELETE");
    private static final int BODY_PEEK_LIMIT = 256 * 1024;
    private static final List<String> DETAIL_FIELDS = List.of("execution_id", "version", "status", "published_version", "run_id");

    private final AuditService auditService;
    private final JwtTokenService tokenService;
    private final ObjectMapper objectMapper;
    private final String integrationServiceToken;

    public AuditFilter(
        AuditService auditService,
        JwtTokenService tokenService,
        ObjectMapper objectMapper,
        @Value("${app.integration.service-token:}") String integrationServiceToken
    ) {
        this.auditService = auditService;
        this.tokenService = tokenService;
        this.objectMapper = objectMapper;
        this.integrationServiceToken = integrationServiceToken == null ? "" : integrationServiceToken.trim();
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String path = request.getRequestURI();
        return !MUTATING.contains(request.getMethod().toUpperCase())
            || path.startsWith("/auth/")
            || path.startsWith("/actuator");
    }

    private record Actor(String userId, String email) {
    }

    private Actor resolveActor(HttpServletRequest request) {
        String header = request.getHeader("Authorization");
        if (header == null || !header.startsWith("Bearer ")) {
            return null;
        }
        String token = header.substring("Bearer ".length()).trim();
        if (!integrationServiceToken.isBlank() && integrationServiceToken.equals(token)) {
            return new Actor("service:integration", null);
        }
        try {
            var claims = tokenService.parseAccessToken(token);
            return new Actor(claims.userId(), claims.email());
        } catch (RuntimeException exc) {
            return null;
        }
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
        throws ServletException, IOException {
        Actor actor = resolveActor(request);
        if (actor == null) {
            // Sin identidad valida: la request fallara con 401 en el controller; no es una accion auditable.
            chain.doFilter(request, response);
            return;
        }
        String contentType = request.getContentType() == null ? "" : request.getContentType().toLowerCase();
        HttpServletRequest wrappedRequest = contentType.contains("application/json")
            ? new ContentCachingRequestWrapper(request, BODY_PEEK_LIMIT)
            : request;
        ContentCachingResponseWrapper wrappedResponse = new ContentCachingResponseWrapper(response);
        long started = System.nanoTime();
        int status = 500;
        try {
            chain.doFilter(wrappedRequest, wrappedResponse);
            status = wrappedResponse.getStatus();
        } finally {
            try {
                record(wrappedRequest, wrappedResponse, actor, status, started);
            } finally {
                wrappedResponse.copyBodyToResponse();
            }
        }
    }

    private void record(HttpServletRequest request, ContentCachingResponseWrapper response, Actor actor, int status, long started) {
        String path = request.getRequestURI();
        String contextPath = request.getContextPath();
        if (contextPath != null && !contextPath.isEmpty() && path.startsWith(contextPath)) {
            path = path.substring(contextPath.length());
        }
        AuditActionResolver.Resolved resolved = AuditActionResolver.resolve(request.getMethod(), path);

        String orgId = request.getParameter("org_id");
        String companyId = request.getParameter("company_id");
        String bodyFlowId = null;
        if (request instanceof ContentCachingRequestWrapper cached) {
            JsonNode body = readJson(cached.getContentAsByteArray());
            if (body != null) {
                orgId = isBlank(orgId) ? text(body, "org_id") : orgId;
                companyId = isBlank(companyId) ? text(body, "company_id") : companyId;
                // POST /flows/debug trae el flow que se esta depurando en el cuerpo.
                bodyFlowId = text(body, "flow_id");
            }
        }
        JsonNode responseBody = null;
        String responseType = response.getContentType() == null ? "" : response.getContentType().toLowerCase();
        if (responseType.contains("json")) {
            responseBody = readJson(response.getContentAsByteArray());
        }
        String resourceId = resolved.resourceId();
        if (resourceId == null && "flow.debug".equals(resolved.action())) {
            resourceId = bodyFlowId;
        }
        if (resourceId == null && resolved.responseIdField() != null && responseBody != null) {
            resourceId = text(responseBody, resolved.responseIdField());
        }
        if ("org.create".equals(resolved.action()) && responseBody != null) {
            orgId = text(responseBody, "org_id");
            companyId = text(responseBody, "company_id");
        }
        if (isBlank(orgId) && isBlank(companyId)) {
            String[] target = AuditActionResolver.catalogTarget(path);
            if (target != null) {
                var scope = auditService.findCatalogScope(target[0], target[0].equals("flows") ? "flow_id" : "skill_id", target[1]);
                if (scope.isPresent()) {
                    orgId = scope.get()[0];
                    companyId = scope.get()[1];
                }
            }
        }
        if (isBlank(orgId) && !isBlank(companyId)) {
            orgId = auditService.findOrgByCompany(companyId).map(item -> item[0]).orElse(null);
        } else if (!isBlank(orgId) && isBlank(companyId)) {
            companyId = auditService.findCompanyByOrg(orgId).orElse(null);
        }

        List<String> detail = new ArrayList<>();
        if (responseBody != null && status < 400) {
            for (String field : DETAIL_FIELDS) {
                String value = text(responseBody, field);
                if (!isBlank(value)) {
                    detail.add(field + "=" + value);
                }
            }
        }
        if (status >= 400 && responseBody != null) {
            String error = text(responseBody, "detail");
            if (!isBlank(error)) {
                detail.add("error=" + (error.length() > 160 ? error.substring(0, 160) : error));
            }
        }
        auditService.record(new AuditRecord(
            actor.userId(),
            actor.email(),
            orgId,
            companyId,
            resolved.action(),
            resolved.resourceType(),
            resourceId,
            status,
            status < 400 ? "success" : "failure",
            AuditService.clientIp(request),
            request.getHeader("User-Agent"),
            (System.nanoTime() - started) / 1_000_000L,
            detail.isEmpty() ? null : String.join("; ", detail)
        ));
    }

    private JsonNode readJson(byte[] bytes) {
        if (bytes == null || bytes.length == 0 || bytes.length > BODY_PEEK_LIMIT) {
            return null;
        }
        try {
            JsonNode node = objectMapper.readTree(bytes);
            return node != null && node.isObject() ? node : null;
        } catch (Exception exc) {
            return null;
        }
    }

    private static String text(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull() || value.isContainerNode()) {
            return null;
        }
        String text = value.asText();
        return text == null || text.isBlank() ? null : text.trim();
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
