package com.clasificacion.platformapi.billing;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.clasificacion.platformapi.auth.service.AuthService;
import java.util.Arrays;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/**
 * Administradores de la plataforma (no de una organizacion): correos en PLATFORM_ADMIN_EMAILS.
 * Ven y gestionan todas las empresas (plan, estado, limites, pagos manuales). Hacia el motor viajan firmados
 * con company_id "__platform__", que el motor exige en sus rutas /platform/*.
 */
@Service
public class PlatformAdminService {
    public static final String PLATFORM_COMPANY = "__platform__";

    private final AuthService authService;
    private final AiEngineClient aiEngineClient;
    private final Set<String> adminEmails;

    public PlatformAdminService(
        AuthService authService,
        AiEngineClient aiEngineClient,
        @Value("${app.platform.admin-emails:}") String adminEmails
    ) {
        this.authService = authService;
        this.aiEngineClient = aiEngineClient;
        this.adminEmails = Arrays.stream((adminEmails == null ? "" : adminEmails).split(","))
            .map(value -> value.trim().toLowerCase(Locale.ROOT))
            .filter(value -> !value.isBlank())
            .collect(Collectors.toUnmodifiableSet());
    }

    public boolean isAdmin(String authorization) {
        if (adminEmails.isEmpty()) {
            return false;
        }
        var profile = authService.me(authorization);
        String email = profile.user().email();
        return email != null && adminEmails.contains(email.trim().toLowerCase(Locale.ROOT));
    }

    public Object proxy(String authorization, String requestId, String method, String path, Object body) {
        var profile = authService.me(authorization);
        String email = profile.user().email() == null ? "" : profile.user().email().trim().toLowerCase(Locale.ROOT);
        if (adminEmails.isEmpty() || !adminEmails.contains(email)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Solo para administradores de la plataforma");
        }
        String effectiveRequestId = requestId == null || requestId.isBlank() ? UUID.randomUUID().toString() : requestId;
        AiRequestContext context = new AiRequestContext(PLATFORM_COMPANY, PLATFORM_COMPANY, profile.user().userId(), effectiveRequestId);
        return aiEngineClient.internalRequest(context, method, path, body);
    }
}
