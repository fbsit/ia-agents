package com.clasificacion.platformapi.audit;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Consumer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Service;

/**
 * Pista de auditoria encadenada (tabla audit_events).
 *
 * <p>Cada fila guarda prev_hash (hash de la fila anterior, o 64 ceros en la primera) y
 * hash = SHA-256(prev_hash + JSON canonico de la fila). JSON canonico: objeto con las
 * claves de {@link AuditEvent#canonicalFields()} ordenadas alfabeticamente, sin espacios,
 * nulls incluidos, numeros como enteros y strings sin caracteres de control. Se puede
 * verificar fuera de la plataforma (p. ej. en Python con
 * json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)).
 *
 * <p>Una sola cadena global: el append esta serializado en este proceso (SQLite = un
 * escritor). Con varias instancias contra la misma base habria que mover el sello a la base.
 */
@Service
public class AuditService {
    private static final Logger log = LoggerFactory.getLogger(AuditService.class);
    public static final String GENESIS_HASH = "0".repeat(64);
    private static final int MAX_TEXT = 300;

    private final JdbcTemplate jdbc;
    private final ObjectMapper canonicalMapper = new ObjectMapper();
    private final Object appendLock = new Object();

    static final RowMapper<AuditEvent> ROW_MAPPER = (rs, rowNum) -> new AuditEvent(
        rs.getLong("id"),
        rs.getLong("created_at"),
        rs.getString("actor_user_id"),
        rs.getString("actor_email"),
        rs.getString("org_id"),
        rs.getString("company_id"),
        rs.getString("action"),
        rs.getString("resource_type"),
        rs.getString("resource_id"),
        (Integer) (rs.getObject("http_status") == null ? null : rs.getInt("http_status")),
        rs.getString("outcome"),
        rs.getString("ip"),
        rs.getString("user_agent"),
        (Long) (rs.getObject("latency_ms") == null ? null : rs.getLong("latency_ms")),
        rs.getString("detail"),
        rs.getString("prev_hash"),
        rs.getString("hash")
    );

    public AuditService(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /* ------------------------------------------------------------ escritura */

    /** Sella y guarda un evento. Nunca lanza: la auditoria no debe romper la request. */
    public Optional<AuditEvent> record(AuditRecord input) {
        try {
            synchronized (appendLock) {
                List<Map<String, Object>> last = jdbc.queryForList(
                    "SELECT id, hash FROM audit_events ORDER BY id DESC LIMIT 1"
                );
                long nextId = last.isEmpty() ? 1L : ((Number) last.get(0).get("id")).longValue() + 1L;
                String prevHash = last.isEmpty() ? GENESIS_HASH : String.valueOf(last.get(0).get("hash"));
                AuditEvent unsigned = new AuditEvent(
                    nextId,
                    System.currentTimeMillis(),
                    clean(input.actorUserId(), 120),
                    clean(input.actorEmail(), 200),
                    clean(input.orgId(), 120),
                    clean(input.companyId(), 160),
                    clean(input.action(), 80),
                    clean(input.resourceType(), 60),
                    clean(input.resourceId(), 160),
                    input.httpStatus(),
                    clean(input.outcome(), 20),
                    clean(input.ip(), 64),
                    clean(input.userAgent(), MAX_TEXT),
                    input.latencyMs(),
                    clean(input.detail(), MAX_TEXT),
                    prevHash,
                    null
                );
                String hash = computeHash(prevHash, unsigned);
                jdbc.update(
                    "INSERT INTO audit_events (id, created_at, actor_user_id, actor_email, org_id, company_id, action, "
                        + "resource_type, resource_id, http_status, outcome, ip, user_agent, latency_ms, detail, prev_hash, hash) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    unsigned.id(),
                    unsigned.createdAt(),
                    unsigned.actorUserId(),
                    unsigned.actorEmail(),
                    unsigned.orgId(),
                    unsigned.companyId(),
                    unsigned.action(),
                    unsigned.resourceType(),
                    unsigned.resourceId(),
                    unsigned.httpStatus(),
                    unsigned.outcome(),
                    unsigned.ip(),
                    unsigned.userAgent(),
                    unsigned.latencyMs(),
                    unsigned.detail(),
                    prevHash,
                    hash
                );
                return Optional.of(new AuditEvent(
                    unsigned.id(), unsigned.createdAt(), unsigned.actorUserId(), unsigned.actorEmail(),
                    unsigned.orgId(), unsigned.companyId(), unsigned.action(), unsigned.resourceType(),
                    unsigned.resourceId(), unsigned.httpStatus(), unsigned.outcome(), unsigned.ip(),
                    unsigned.userAgent(), unsigned.latencyMs(), unsigned.detail(), prevHash, hash
                ));
            }
        } catch (Exception exc) {
            log.warn("audit_record_failed action={} detail={}", input.action(), exc.getMessage());
            return Optional.empty();
        }
    }

    /** Evento de autenticacion (login, logout, refresh, registro) con metadatos de la request. */
    public void recordAuth(
        String action,
        String userId,
        String email,
        int httpStatus,
        HttpServletRequest request,
        long startedAtNanos
    ) {
        record(new AuditRecord(
            userId,
            email,
            null,
            null,
            action,
            "user",
            userId,
            httpStatus,
            httpStatus < 400 ? "success" : "failure",
            clientIp(request),
            request == null ? null : request.getHeader("User-Agent"),
            (System.nanoTime() - startedAtNanos) / 1_000_000L,
            null
        ));
    }

    /* ------------------------------------------------------------- lectura */

    public record AuditQuery(
        List<String> orgIds,
        String ownUserId,
        boolean includeOwnUnscoped,
        Long fromMs,
        Long toMs,
        String action,
        String actor,
        String outcome,
        String q,
        Long cursor,
        int limit,
        boolean ascending
    ) {
    }

    public List<AuditEvent> query(AuditQuery query) {
        StringBuilder sql = new StringBuilder("SELECT * FROM audit_events WHERE (");
        List<Object> args = new ArrayList<>();
        List<String> scope = new ArrayList<>();
        if (!query.orgIds().isEmpty()) {
            scope.add("org_id IN (" + String.join(",", query.orgIds().stream().map(id -> "?").toList()) + ")");
            args.addAll(query.orgIds());
        }
        if (query.includeOwnUnscoped() && query.ownUserId() != null) {
            scope.add("(org_id IS NULL AND actor_user_id = ?)");
            args.add(query.ownUserId());
        }
        if (scope.isEmpty()) {
            return List.of();
        }
        sql.append(String.join(" OR ", scope)).append(")");
        if (query.fromMs() != null) {
            sql.append(" AND created_at >= ?");
            args.add(query.fromMs());
        }
        if (query.toMs() != null) {
            sql.append(" AND created_at <= ?");
            args.add(query.toMs());
        }
        if (notBlank(query.action())) {
            String action = query.action().trim();
            if (action.endsWith("*") || action.endsWith(".")) {
                sql.append(" AND action LIKE ?");
                args.add(action.replace("*", "") + "%");
            } else {
                sql.append(" AND action = ?");
                args.add(action);
            }
        }
        if (notBlank(query.actor())) {
            sql.append(" AND (LOWER(COALESCE(actor_email, '')) LIKE ? OR actor_user_id = ?)");
            args.add("%" + query.actor().trim().toLowerCase() + "%");
            args.add(query.actor().trim());
        }
        if (notBlank(query.outcome())) {
            sql.append(" AND outcome = ?");
            args.add(query.outcome().trim().toLowerCase());
        }
        if (notBlank(query.q())) {
            String like = "%" + query.q().trim().toLowerCase() + "%";
            sql.append(" AND (LOWER(action) LIKE ? OR LOWER(COALESCE(actor_email, '')) LIKE ? OR LOWER(COALESCE(resource_id, '')) LIKE ?"
                + " OR LOWER(COALESCE(resource_type, '')) LIKE ? OR LOWER(COALESCE(detail, '')) LIKE ? OR LOWER(COALESCE(company_id, '')) LIKE ?)");
            for (int i = 0; i < 6; i++) {
                args.add(like);
            }
        }
        if (query.cursor() != null) {
            sql.append(query.ascending() ? " AND id > ?" : " AND id < ?");
            args.add(query.cursor());
        }
        sql.append(query.ascending() ? " ORDER BY id ASC" : " ORDER BY id DESC");
        sql.append(" LIMIT ?");
        args.add(query.limit());
        return jdbc.query(sql.toString(), ROW_MAPPER, args.toArray());
    }

    public Map<String, Object> head() {
        List<Map<String, Object>> last = jdbc.queryForList("SELECT id, hash, created_at FROM audit_events ORDER BY id DESC LIMIT 1");
        Map<String, Object> out = new LinkedHashMap<>();
        if (last.isEmpty()) {
            out.put("id", null);
            out.put("hash", GENESIS_HASH);
            out.put("created_at", null);
        } else {
            out.put("id", ((Number) last.get(0).get("id")).longValue());
            out.put("hash", last.get(0).get("hash"));
            out.put("created_at", ((Number) last.get(0).get("created_at")).longValue());
        }
        return out;
    }

    /* --------------------------------------------------------- verificacion */

    public record VerifyResult(
        boolean ok,
        long checked,
        Long firstBrokenId,
        String reason,
        Long headId,
        String headHash
    ) {
    }

    /** Recalcula toda la cadena (orden por id) y reporta el primer eslabon roto. */
    public VerifyResult verify(Consumer<AuditEvent> visitor) {
        final long[] checked = {0L};
        final String[] expectedPrev = {GENESIS_HASH};
        final Long[] broken = {null};
        final String[] reason = {null};
        final Long[] headId = {null};
        final String[] headHash = {GENESIS_HASH};
        final Long[] lastId = {null};
        jdbc.query("SELECT * FROM audit_events ORDER BY id ASC", rs -> {
            AuditEvent event = ROW_MAPPER.mapRow(rs, 0);
            checked[0]++;
            if (visitor != null) {
                visitor.accept(event);
            }
            if (broken[0] == null) {
                if (lastId[0] != null && event.id() != lastId[0] + 1) {
                    broken[0] = event.id();
                    reason[0] = "id_gap";
                } else if (!expectedPrev[0].equals(event.prevHash())) {
                    broken[0] = event.id();
                    reason[0] = "prev_hash_mismatch";
                } else if (!computeHash(event.prevHash(), event).equals(event.hash())) {
                    broken[0] = event.id();
                    reason[0] = "hash_mismatch";
                }
            }
            lastId[0] = event.id();
            expectedPrev[0] = event.hash();
            headId[0] = event.id();
            headHash[0] = event.hash();
        });
        return new VerifyResult(broken[0] == null, checked[0], broken[0], reason[0], headId[0], headHash[0]);
    }

    /* ------------------------------------------------------------ utilidades */

    public String computeHash(String prevHash, AuditEvent event) {
        try {
            String canonical = canonicalMapper.writeValueAsString(event.canonicalFields());
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] bytes = digest.digest((prevHash + canonical).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(bytes);
        } catch (Exception exc) {
            throw new IllegalStateException("No se pudo calcular el hash de auditoria", exc);
        }
    }

    public Optional<String[]> findOrgByCompany(String companyId) {
        if (!notBlank(companyId)) {
            return Optional.empty();
        }
        List<String[]> rows = jdbc.query(
            "SELECT org_id, company_id FROM organizations WHERE company_id = ?",
            (rs, n) -> new String[] {rs.getString(1), rs.getString(2)},
            companyId.trim()
        );
        return rows.stream().findFirst();
    }

    public Optional<String> findCompanyByOrg(String orgId) {
        if (!notBlank(orgId)) {
            return Optional.empty();
        }
        List<String> rows = jdbc.query("SELECT company_id FROM organizations WHERE org_id = ?", (rs, n) -> rs.getString(1), orgId.trim());
        return rows.stream().findFirst();
    }

    /** org_id/company_id de un flow o skill por id (consulta barata a la base propia). */
    public Optional<String[]> findCatalogScope(String table, String idColumn, String id) {
        if (!notBlank(id) || !(table.equals("flows") || table.equals("skills"))) {
            return Optional.empty();
        }
        List<String[]> rows = jdbc.query(
            "SELECT org_id, company_id FROM " + table + " WHERE " + idColumn + " = ?",
            (rs, n) -> new String[] {rs.getString(1), rs.getString(2)},
            id
        );
        return rows.stream().findFirst();
    }

    public Optional<String> findUserIdByEmail(String email) {
        if (!notBlank(email)) {
            return Optional.empty();
        }
        List<String> rows = jdbc.query("SELECT user_id FROM users WHERE email = ?", (rs, n) -> rs.getString(1), email.trim().toLowerCase());
        return rows.stream().findFirst();
    }

    public static String clientIp(HttpServletRequest request) {
        if (request == null) {
            return null;
        }
        String forwarded = request.getHeader("X-Forwarded-For");
        if (forwarded != null && !forwarded.isBlank()) {
            return forwarded.split(",")[0].trim();
        }
        return request.getRemoteAddr();
    }

    static boolean notBlank(String value) {
        return value != null && !value.isBlank();
    }

    /** Quita caracteres de control (JSON canonico estable entre lenguajes) y acota largo. */
    static String clean(String value, int max) {
        if (value == null) {
            return null;
        }
        String stripped = value.replaceAll("\\p{Cntrl}", " ").trim();
        if (stripped.isEmpty()) {
            return null;
        }
        return stripped.length() > max ? stripped.substring(0, max) : stripped;
    }
}
