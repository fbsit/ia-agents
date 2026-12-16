package com.clasificacion.platformapi.audit;

/** Datos de un evento antes de sellarlo (id, created_at y hashes los pone AuditService). */
public record AuditRecord(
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
    String detail
) {
}
