package com.clasificacion.platformapi.ai.dto;

import com.clasificacion.platformapi.ai.contract.AiAgentIndexBuildResponse;

public record AgentIndexStatusResponse(
    String agent_id,
    boolean has_index,
    String indexed_at,
    int documents_total,
    int documents_indexed,
    int documents_failed,
    int documents_uploaded,
    String last_error,
    AiAgentIndexBuildResponse latest_build,
    // Alta del agente: desde su creacion hasta el primer indice listo (null si nunca termino uno).
    Long time_to_ready_ms
) {
}
