package com.clasificacion.platformapi.ai.contract;

import java.util.List;
import java.util.Map;

public record AiRuntimeExecuteResponse(
    String execution_id,
    String type,
    String id,
    int version,
    String status,
    Map<String, Object> output,
    List<Map<String, Object>> trace,
    String error,
    List<String> order,
    List<String> pending_node_ids,
    String started_at,
    Long duration_ms
) {
    public AiRuntimeExecuteResponse(
        String execution_id,
        String type,
        String id,
        int version,
        String status,
        Map<String, Object> output
    ) {
        this(execution_id, type, id, version, status, output, null, null, null, null, null, null);
    }
}
