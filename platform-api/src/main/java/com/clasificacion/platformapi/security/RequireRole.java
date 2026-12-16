package com.clasificacion.platformapi.security;

import java.lang.annotation.Documented;
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * Rol minimo que exige un endpoint sobre la organizacion que resuelve.
 *
 * Sin anotacion rige la regla por defecto de {@link OrgRoleGuard}: GET/HEAD/OPTIONS piden
 * {@link OrgRole#OPERATOR} y el resto (POST/PUT/PATCH/DELETE) {@link OrgRole#ADMIN}. La
 * anotacion solo hace falta para las excepciones (p. ej. el chat de prueba es un POST que
 * puede hacer un operador). Puede ir en el metodo o en la clase; el metodo manda.
 */
@Target({ElementType.METHOD, ElementType.TYPE})
@Retention(RetentionPolicy.RUNTIME)
@Documented
public @interface RequireRole {
    OrgRole value();
}
