package com.clasificacion.platformapi.audit;

import com.clasificacion.platformapi.auth.exception.InvalidCredentialsException;
import com.clasificacion.platformapi.auth.service.JwtTokenService;
import com.clasificacion.platformapi.tenancy.service.TenancyService;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Lectura de la pista de auditoria, acotada por tenant: solo eventos de organizaciones donde el
 * usuario tiene membresia, mas los eventos de su propia cuenta sin organizacion (login, logout...).
 */
@RestController
public class AuditController {
    private static final int MAX_LIMIT = 500;
    private static final int MAX_EXPORT = 20_000;

    private final AuditService auditService;
    private final TenancyService tenancyService;
    private final JwtTokenService tokenService;
    private final ObjectMapper objectMapper;

    public AuditController(
        AuditService auditService,
        TenancyService tenancyService,
        JwtTokenService tokenService,
        ObjectMapper objectMapper
    ) {
        this.auditService = auditService;
        this.tenancyService = tenancyService;
        this.tokenService = tokenService;
        this.objectMapper = objectMapper;
    }

    static class AuditAccessException extends RuntimeException {
        private final HttpStatus status;

        AuditAccessException(HttpStatus status, String message) {
            super(message);
            this.status = status;
        }
    }

    @ExceptionHandler(AuditAccessException.class)
    public ResponseEntity<Map<String, String>> handleAccess(AuditAccessException exc) {
        return ResponseEntity.status(exc.status).body(Map.of("detail", exc.getMessage()));
    }

    private record Scope(String userId, String email, List<String> orgIds, boolean includeOwnUnscoped, String orgId, String companyId) {
    }

    private Scope resolveScope(String authorization, String orgId, String companyId) {
        if (authorization == null || !authorization.startsWith("Bearer ")) {
            throw new InvalidCredentialsException("Authorization header faltante o invalido");
        }
        var claims = tokenService.parseAccessToken(authorization.substring("Bearer ".length()).trim());
        var organizations = tenancyService.listOrganizations(authorization);
        String requestedOrg = orgId == null || orgId.isBlank() ? null : orgId.trim();
        String requestedCompany = companyId == null || companyId.isBlank() ? null : companyId.trim();
        if (requestedOrg == null && requestedCompany == null) {
            List<String> all = organizations.stream().map(TenancyService.OrganizationMembershipView::orgId).toList();
            return new Scope(claims.userId(), claims.email(), all, true, null, null);
        }
        var match = organizations.stream()
            .filter(org -> (requestedOrg == null || org.orgId().equals(requestedOrg))
                && (requestedCompany == null || org.companyId().equals(requestedCompany)))
            .findFirst()
            .orElseThrow(() -> new AuditAccessException(HttpStatus.FORBIDDEN, "No tienes acceso a ese org_id/company_id"));
        return new Scope(claims.userId(), claims.email(), List.of(match.orgId()), false, match.orgId(), match.companyId());
    }

    private static Long parseInstant(String raw, String name) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        String value = raw.trim();
        try {
            return Long.parseLong(value);
        } catch (NumberFormatException ignored) {
            // sigue con ISO-8601
        }
        try {
            return Instant.parse(value).toEpochMilli();
        } catch (Exception ignored) {
            // sigue con fecha simple
        }
        try {
            return LocalDate.parse(value).atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli();
        } catch (Exception exc) {
            throw new AuditAccessException(HttpStatus.BAD_REQUEST, name + " invalido: usa epoch ms o ISO-8601");
        }
    }

    private AuditService.AuditQuery buildQuery(
        Scope scope, String from, String to, String action, String actor, String outcome, String q, String cursor, int limit, boolean ascending
    ) {
        Long cursorId = null;
        if (cursor != null && !cursor.isBlank()) {
            try {
                cursorId = Long.parseLong(cursor.trim());
            } catch (NumberFormatException exc) {
                throw new AuditAccessException(HttpStatus.BAD_REQUEST, "cursor invalido");
            }
        }
        if (outcome != null && !outcome.isBlank() && !Set.of("success", "failure").contains(outcome.trim().toLowerCase())) {
            throw new AuditAccessException(HttpStatus.BAD_REQUEST, "outcome debe ser success o failure");
        }
        return new AuditService.AuditQuery(
            scope.orgIds(),
            scope.userId(),
            scope.includeOwnUnscoped(),
            parseInstant(from, "from"),
            parseInstant(to, "to"),
            action,
            actor,
            outcome,
            q,
            cursorId,
            limit,
            ascending
        );
    }

    @GetMapping("/audit")
    public Map<String, Object> list(
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "from", required = false) String from,
        @RequestParam(value = "to", required = false) String to,
        @RequestParam(value = "action", required = false) String action,
        @RequestParam(value = "actor", required = false) String actor,
        @RequestParam(value = "outcome", required = false) String outcome,
        @RequestParam(value = "q", required = false) String q,
        @RequestParam(value = "limit", required = false, defaultValue = "50") int limit,
        @RequestParam(value = "cursor", required = false) String cursor
    ) {
        Scope scope = resolveScope(authorization, orgId, companyId);
        int effectiveLimit = Math.max(1, Math.min(limit, MAX_LIMIT));
        List<AuditEvent> rows = auditService.query(
            buildQuery(scope, from, to, action, actor, outcome, q, cursor, effectiveLimit + 1, false)
        );
        boolean more = rows.size() > effectiveLimit;
        List<AuditEvent> page = more ? rows.subList(0, effectiveLimit) : rows;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("items", page.stream().map(AuditEvent::toMap).toList());
        out.put("next_cursor", more ? String.valueOf(page.get(page.size() - 1).id()) : null);
        out.put("org_id", scope.orgId());
        out.put("company_id", scope.companyId());
        out.put("head", auditService.head());
        return out;
    }

    @GetMapping("/audit/verify")
    public Map<String, Object> verify(
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestParam(value = "company_id", required = false) String companyId
    ) {
        Scope scope = resolveScope(authorization, orgId, companyId);
        Set<String> orgs = new HashSet<>(scope.orgIds());
        long[] inScope = {0L};
        Long[] lastInScope = {null};
        AuditService.VerifyResult result = auditService.verify(event -> {
            boolean visible = (event.orgId() != null && orgs.contains(event.orgId()))
                || (scope.includeOwnUnscoped() && event.orgId() == null && scope.userId().equals(event.actorUserId()));
            if (visible) {
                inScope[0]++;
                lastInScope[0] = event.id();
            }
        });
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("ok", result.ok());
        out.put("algorithm", "SHA-256(prev_hash + JSON canonico)");
        out.put("checked", result.checked());
        out.put("in_scope", inScope[0]);
        out.put("last_in_scope_id", lastInScope[0]);
        out.put("first_broken_id", result.firstBrokenId());
        out.put("reason", result.reason());
        out.put("head_id", result.headId());
        out.put("head_hash", result.headHash());
        out.put("verified_at", Instant.now().toString());
        out.put("org_id", scope.orgId());
        return out;
    }

    @GetMapping("/audit/export")
    public ResponseEntity<byte[]> export(
        @RequestHeader(value = "Authorization", required = false) String authorization,
        @RequestParam(value = "format", required = false, defaultValue = "jsonl") String format,
        @RequestParam(value = "org_id", required = false) String orgId,
        @RequestParam(value = "company_id", required = false) String companyId,
        @RequestParam(value = "from", required = false) String from,
        @RequestParam(value = "to", required = false) String to,
        @RequestParam(value = "action", required = false) String action,
        @RequestParam(value = "actor", required = false) String actor,
        @RequestParam(value = "outcome", required = false) String outcome,
        @RequestParam(value = "q", required = false) String q,
        HttpServletRequest request
    ) throws Exception {
        String fmt = format.trim().toLowerCase();
        if (!fmt.equals("csv") && !fmt.equals("jsonl")) {
            throw new AuditAccessException(HttpStatus.BAD_REQUEST, "format debe ser csv o jsonl");
        }
        long started = System.nanoTime();
        Scope scope = resolveScope(authorization, orgId, companyId);
        List<AuditEvent> rows = auditService.query(
            buildQuery(scope, from, to, action, actor, outcome, q, null, MAX_EXPORT, true)
        );
        StringBuilder body = new StringBuilder();
        if (fmt.equals("jsonl")) {
            for (AuditEvent row : rows) {
                body.append(objectMapper.writeValueAsString(row.toMap())).append('\n');
            }
        } else {
            List<String> header = new ArrayList<>(rows.isEmpty() ? new AuditEvent(0, 0, null, null, null, null, "", null, null, null, "", null, null, null, null, "", "").toMap().keySet() : rows.get(0).toMap().keySet());
            body.append(String.join(",", header)).append('\n');
            for (AuditEvent row : rows) {
                Map<String, Object> map = row.toMap();
                List<String> cells = new ArrayList<>();
                for (String key : header) {
                    cells.add(csv(map.get(key)));
                }
                body.append(String.join(",", cells)).append('\n');
            }
        }
        // Descargar el log tambien queda auditado.
        auditService.record(new AuditRecord(
            scope.userId(), scope.email(), scope.orgId(), scope.companyId(), "audit.export", "audit_log", null, 200, "success",
            AuditService.clientIp(request), request.getHeader("User-Agent"), (System.nanoTime() - started) / 1_000_000L,
            "format=" + fmt + "; rows=" + rows.size()
        ));
        String stamp = LocalDate.now(ZoneOffset.UTC).toString().replace("-", "");
        String filename = "auditoria-" + (scope.companyId() == null ? "todas" : scope.companyId()) + "-" + stamp + "." + fmt;
        return ResponseEntity.ok()
            .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"" + filename + "\"")
            .header("X-Audit-Head-Hash", String.valueOf(auditService.head().get("hash")))
            .contentType(fmt.equals("csv") ? new MediaType("text", "csv", StandardCharsets.UTF_8) : new MediaType("application", "x-ndjson", StandardCharsets.UTF_8))
            .body(body.toString().getBytes(StandardCharsets.UTF_8));
    }

    private static String csv(Object value) {
        if (value == null) {
            return "";
        }
        String text = String.valueOf(value);
        if (text.contains(",") || text.contains("\"") || text.contains("\n") || text.contains(";")) {
            return "\"" + text.replace("\"", "\"\"") + "\"";
        }
        return text;
    }
}
