package com.clasificacion.platformapi.security;

public class ForbiddenRoleException extends RuntimeException {
    private final OrgRole required;

    public ForbiddenRoleException(OrgRole required) {
        super("Esta accion requiere rol " + required.value() + " en la organizacion");
        this.required = required;
    }

    public OrgRole required() {
        return required;
    }
}
