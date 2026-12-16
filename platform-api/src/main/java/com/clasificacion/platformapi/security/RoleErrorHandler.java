package com.clasificacion.platformapi.security;

import java.util.LinkedHashMap;
import java.util.Map;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

@RestControllerAdvice
@Order(Ordered.HIGHEST_PRECEDENCE)
public class RoleErrorHandler {
    @ExceptionHandler(ForbiddenRoleException.class)
    public ResponseEntity<Map<String, String>> handleForbidden(ForbiddenRoleException exc) {
        Map<String, String> body = new LinkedHashMap<>();
        body.put("detail", exc.getMessage());
        body.put("code", "ROLE_FORBIDDEN");
        body.put("required_role", exc.required().value());
        return ResponseEntity.status(HttpStatus.FORBIDDEN).body(body);
    }
}
