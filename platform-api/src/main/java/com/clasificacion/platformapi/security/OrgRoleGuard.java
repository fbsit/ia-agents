package com.clasificacion.platformapi.security;

import jakarta.servlet.http.HttpServletRequest;
import java.util.Set;
import org.springframework.core.annotation.AnnotatedElementUtils;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerMapping;

/**
 * Punto unico de autorizacion por rol.
 *
 * Cada servicio que resuelve la organizacion efectiva de un request (gateway hacia el motor,
 * catalogo, conexiones, miembros) llama a {@link #enforce(String)} con el rol que el usuario
 * tiene en ESA organizacion. El rol requerido sale del endpoint que atiende el request
 * ({@link RequireRole} o la regla por defecto por metodo HTTP), asi la regla vive en un solo
 * lugar y se evalua contra la org realmente usada (no contra cualquier membresia del usuario).
 *
 * Fuera de un request HTTP (tareas internas) no se aplica nada.
 */
public final class OrgRoleGuard {
    private static final Set<String> READ_METHODS = Set.of("GET", "HEAD", "OPTIONS");

    private OrgRoleGuard() {
    }

    /** Lanza {@link ForbiddenRoleException} si el rol guardado no alcanza para el endpoint actual. */
    public static void enforce(String storedRole) {
        OrgRole required = currentRequiredRole();
        if (required == null) {
            return;
        }
        if (!OrgRole.fromStored(storedRole).satisfies(required)) {
            throw new ForbiddenRoleException(required);
        }
    }

    /** Rol requerido por el endpoint en curso, o null si no hay request HTTP. */
    public static OrgRole currentRequiredRole() {
        if (!(RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attributes)) {
            return null;
        }
        return requiredRole(attributes.getRequest());
    }

    static OrgRole requiredRole(HttpServletRequest request) {
        Object handler = request.getAttribute(HandlerMapping.BEST_MATCHING_HANDLER_ATTRIBUTE);
        if (handler instanceof HandlerMethod method) {
            RequireRole annotation = AnnotatedElementUtils.findMergedAnnotation(method.getMethod(), RequireRole.class);
            if (annotation == null) {
                annotation = AnnotatedElementUtils.findMergedAnnotation(method.getBeanType(), RequireRole.class);
            }
            if (annotation != null) {
                return annotation.value();
            }
        }
        return READ_METHODS.contains(request.getMethod().toUpperCase()) ? OrgRole.OPERATOR : OrgRole.ADMIN;
    }
}
