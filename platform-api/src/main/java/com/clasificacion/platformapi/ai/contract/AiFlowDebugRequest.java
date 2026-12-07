package com.clasificacion.platformapi.ai.contract;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.util.Map;

/** Payload hacia /internal/ai/runtime/flows/debug (grafo inline, sin publicar). */
@JsonInclude(JsonInclude.Include.NON_NULL)
public record AiFlowDebugRequest(
    Object graph,
    Map<String, Object> input,
    Map<String, Object> skills,
    Map<String, Object> options,
    String flow_id,
    String actor_email
) {
    public AiFlowDebugRequest(
        Object graph,
        Map<String, Object> input,
        Map<String, Object> skills,
        Map<String, Object> options,
        String flow_id
    ) {
        this(graph, input, skills, options, flow_id, null);
    }
}
