package com.clasificacion.platformapi.ai.contract;

/**
 * Estado de un reindexado asincrono (POST /internal/ai/agents/{id}/index/builds).
 * status: queued | running | done | failed. Fechas ISO UTC.
 */
public record AiAgentIndexBuildResponse(
    String build_id,
    String agent_id,
    String status,
    String backend,
    Integer total_documents,
    Integer total_chunks,
    String error,
    String created_at,
    String started_at,
    String finished_at,
    Long duration_ms
) {
}
