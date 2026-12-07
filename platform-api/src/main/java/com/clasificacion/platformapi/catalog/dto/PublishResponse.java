package com.clasificacion.platformapi.catalog.dto;

import java.util.List;

/**
 * Resultado de publicar. warnings (fase 16) trae avisos del registro de disparadores
 * Gmail/Slack (p. ej. disparador sin conexion); vacio si no aplica.
 */
public record PublishResponse(
    String id,
    String type,
    int published_version,
    String status,
    List<String> warnings
) {
    public PublishResponse(String id, String type, int published_version, String status) {
        this(id, type, published_version, status, List.of());
    }
}
