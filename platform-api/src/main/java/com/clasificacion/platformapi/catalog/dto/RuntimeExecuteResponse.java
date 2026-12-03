package com.clasificacion.platformapi.catalog.dto;

import com.clasificacion.platformapi.ai.contract.AiRuntimeExecuteResponse;
import java.util.List;
import java.util.Map;

public record RuntimeExecuteResponse(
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
    public RuntimeExecuteResponse(
        String execution_id,
        String type,
        String id,
        int version,
        String status,
        Map<String, Object> output
    ) {
        this(execution_id, type, id, version, status, output, null, null, null, null, null, null);
    }

    public static RuntimeExecuteResponse from(AiRuntimeExecuteResponse execution) {
        return new RuntimeExecuteResponse(
            execution.execution_id(),
            execution.type(),
            execution.id(),
            execution.version(),
            execution.status(),
            execution.output(),
            execution.trace() == null ? List.of() : execution.trace(),
            execution.error(),
            execution.order() == null ? List.of() : execution.order(),
            execution.pending_node_ids() == null ? List.of() : execution.pending_node_ids(),
            execution.started_at(),
            execution.duration_ms()
        );
    }
}
