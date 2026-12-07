package com.clasificacion.platformapi.security;

import java.util.Locale;

/**
 * Roles de una membresia en una organizacion.
 *
 * <ul>
 *   <li>{@code ADMIN}: configura y escribe (agentes, documentos, indice, canales, conectores,
 *   settings LLM, skills/flows del catalogo, miembros).</li>
 *   <li>{@code OPERATOR}: lee, prueba el agente (chat), evalua y deja feedback.</li>
 * </ul>
 *
 * El valor historico {@code owner} (creador de la org antes de existir los roles) se trata
 * como {@code ADMIN}; cualquier valor desconocido cae en el minimo privilegio ({@code OPERATOR}).
 */
public enum OrgRole {
    ADMIN("admin"),
    OPERATOR("operator");

    private final String value;

    OrgRole(String value) {
        this.value = value;
    }

    /** Valor persistido y expuesto por la API ("admin" | "operator"). */
    public String value() {
        return value;
    }

    public boolean satisfies(OrgRole required) {
        return required == null || this == ADMIN || this == required;
    }

    public static OrgRole fromStored(String stored) {
        if (stored == null) {
            return OPERATOR;
        }
        String normalized = stored.trim().toLowerCase(Locale.ROOT);
        if (normalized.equals("admin") || normalized.equals("owner")) {
            return ADMIN;
        }
        return OPERATOR;
    }

    /** Parseo estricto para entradas de la API: solo "admin" u "operator". */
    public static OrgRole parse(String raw) {
        if (raw != null) {
            String normalized = raw.trim().toLowerCase(Locale.ROOT);
            for (OrgRole role : values()) {
                if (role.value.equals(normalized)) {
                    return role;
                }
            }
        }
        throw new IllegalArgumentException("rol invalido. Usa admin u operator");
    }

    /** Normaliza un rol guardado al valor canonico ("owner" -> "admin"). */
    public static String normalize(String stored) {
        return fromStored(stored).value();
    }
}
