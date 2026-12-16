package com.clasificacion.platformapi.ai.contract;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.util.Map;

/**
 * Payload hacia /internal/ai/runtime/{flows|skills}/{id}/execute.
 * definition: grafo publicado del flow o definicion publicada de la skill.
 * skills: definiciones publicadas del tenant por skill_id ({name, version, definition}).
 * options: opciones de depuracion (stop_after_node_id, pinned_outputs).
 */
@JsonInclude(JsonInclude.Include.NON_NULL)
public record AiRuntimeExecuteRequest(
    int version,
    Map<String, Object> input,
    Object definition,
    Map<String, Object> skills,
    Map<String, Object> options,
    String actor_email
) {
    public AiRuntimeExecuteRequest(int version, Map<String, Object> input) {
        this(version, input, null, null, null, null);
    }

    public AiRuntimeExecuteRequest(
        int version,
        Map<String, Object> input,
        Object definition,
        Map<String, Object> skills,
        Map<String, Object> options
    ) {
        this(version, input, definition, skills, options, null);
    }
}
