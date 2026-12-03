package com.clasificacion.platformapi.audit;

import java.util.Map;
import java.util.TreeMap;

/**
 * Fila de audit_events. Los campos que entran al hash son exactamente los de
 * {@link #canonicalFields()} (todo salvo prev_hash y hash).
 */
public record AuditEvent(
    long id,
    long createdAt,
    String actorUserId,
    String actorEmail,
    String orgId,
    String companyId,
    String action,
    String resourceType,
    String resourceId,
    Integer httpStatus,
    String outcome,
    String ip,
    String userAgent,
    Long latencyMs,
    String detail,
    String prevHash,
    String hash
) {
    /** Claves ordenadas (TreeMap) en snake_case: base del JSON canonico. */
    public Map<String, Object> canonicalFields() {
        Map<String, Object> fields = new TreeMap<>();
        fields.put("action", action);
        fields.put("actor_email", actorEmail);
        fields.put("actor_user_id", actorUserId);
        fields.put("company_id", companyId);
        fields.put("created_at", createdAt);
        fields.put("detail", detail);
        fields.put("http_status", httpStatus);
        fields.put("id", id);
        fields.put("ip", ip);
        fields.put("latency_ms", latencyMs);
        fields.put("org_id", orgId);
        fields.put("outcome", outcome);
        fields.put("resource_id", resourceId);
        fields.put("resource_type", resourceType);
        fields.put("user_agent", userAgent);
        return fields;
    }

    /** Representacion publica (API / export), con hashes. */
    public Map<String, Object> toMap() {
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("id", id);
        out.put("created_at", createdAt);
        out.put("created_at_iso", java.time.Instant.ofEpochMilli(createdAt).toString());
        out.put("actor_user_id", actorUserId);
        out.put("actor_email", actorEmail);
        out.put("org_id", orgId);
        out.put("company_id", companyId);
        out.put("action", action);
        out.put("resource_type", resourceType);
        out.put("resource_id", resourceId);
        out.put("http_status", httpStatus);
        out.put("outcome", outcome);
        out.put("ip", ip);
        out.put("user_agent", userAgent);
        out.put("latency_ms", latencyMs);
        out.put("detail", detail);
        out.put("prev_hash", prevHash);
        out.put("hash", hash);
        return out;
    }
}
