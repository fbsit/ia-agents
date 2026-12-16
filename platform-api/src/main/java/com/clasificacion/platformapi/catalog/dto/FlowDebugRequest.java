package com.clasificacion.platformapi.catalog.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import java.util.Map;

/**
 * Ejecucion de depuracion de un grafo inline (no requiere publicar).
 * graph: objeto {nodes, edges} o el mismo JSON como string.
 * options: stop_after_node_id, pinned_outputs.
 */
public record FlowDebugRequest(
    @NotBlank String org_id,
    @NotBlank String company_id,
    @NotNull Object graph,
    Map<String, Object> input,
    Map<String, Object> options,
    String flow_id
) {
}
