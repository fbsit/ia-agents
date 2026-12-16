package com.clasificacion.platformapi.ai.contract;

import java.util.List;
import java.util.Map;

public record AiAgentChatResponse(
    String agent_id,
    String company_id,
    String session_id,
    String answer,
    List<String> sources,
    String intent_label,
    String route,
    String route_reason,
    String response_mode,
    boolean fallback_applied,
    Double retrieval_min_score,
    String redirect_to,
    Map<String, Object> workflow_action,
    Map<String, Object> cart_action,
    List<Map<String, Object>> cart_actions,
    List<Map<String, Object>> products,
    // Fase 18: accion de escritura pendiente de confirmacion y herramientas usadas en el turno.
    Map<String, Object> pending_action,
    List<Map<String, Object>> tool_calls,
    // Fase 19: bloques tipados para tarjetas (correos, eventos, archivos, resultado de accion).
    List<Map<String, Object>> display_blocks,
    // Fase 21: memoria por persona usada en el turno (modo, sujeto, memorias usadas, compactacion).
    Map<String, Object> memory
) {
}
