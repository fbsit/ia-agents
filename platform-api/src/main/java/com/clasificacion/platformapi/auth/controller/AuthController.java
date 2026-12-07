package com.clasificacion.platformapi.auth.controller;

import com.clasificacion.platformapi.auth.dto.AuthTokensResponse;
import com.clasificacion.platformapi.auth.dto.LoginRequest;
import com.clasificacion.platformapi.auth.dto.LoginResponse;
import com.clasificacion.platformapi.auth.dto.LogoutRequest;
import com.clasificacion.platformapi.auth.dto.MeResponse;
import com.clasificacion.platformapi.auth.dto.MembershipResponse;
import com.clasificacion.platformapi.auth.dto.RefreshRequest;
import com.clasificacion.platformapi.auth.dto.RegisterRequest;
import com.clasificacion.platformapi.auth.dto.RegisterResponse;
import com.clasificacion.platformapi.audit.AuditService;
import com.clasificacion.platformapi.auth.exception.EmailAlreadyExistsException;
import com.clasificacion.platformapi.auth.exception.InvalidCredentialsException;
import com.clasificacion.platformapi.auth.exception.InvalidTokenException;
import com.clasificacion.platformapi.auth.service.AuthService;
import com.clasificacion.platformapi.auth.service.JwtTokenService;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping
public class AuthController {
    private final AuthService authService;
    private final AuditService auditService;
    private final JwtTokenService tokenService;

    public AuthController(AuthService authService, AuditService auditService, JwtTokenService tokenService) {
        this.authService = authService;
        this.auditService = auditService;
        this.tokenService = tokenService;
    }

    private static String normalized(String email) {
        return email == null ? null : email.trim().toLowerCase();
    }

    @PostMapping("/auth/register")
    public RegisterResponse register(@Valid @RequestBody RegisterRequest request, HttpServletRequest http) {
        long started = System.nanoTime();
        try {
            var user = authService.register(request.email(), request.password());
            auditService.recordAuth("auth.register", user.userId(), user.email(), 200, http, started);
            return new RegisterResponse(user.userId(), user.email());
        } catch (EmailAlreadyExistsException exc) {
            String email = normalized(request.email());
            auditService.recordAuth("auth.register_failed", auditService.findUserIdByEmail(email).orElse(null), email, 409, http, started);
            throw exc;
        }
    }

    @PostMapping("/auth/login")
    public LoginResponse login(@Valid @RequestBody LoginRequest request, HttpServletRequest http) {
        long started = System.nanoTime();
        AuthService.AuthSession session;
        try {
            session = authService.login(request.email(), request.password());
        } catch (InvalidCredentialsException exc) {
            // Intento fallido: se registra el email intentado (nunca la password) y, si la
            // cuenta existe, su user_id para que el dueno lo vea en su propia auditoria.
            String email = normalized(request.email());
            auditService.recordAuth("auth.login_failed", auditService.findUserIdByEmail(email).orElse(null), email, 401, http, started);
            throw exc;
        }
        auditService.recordAuth("auth.login", session.user().userId(), session.user().email(), 200, http, started);
        var memberships = session.memberships().stream()
            .map(item -> new MembershipResponse(item.orgId(), item.role()))
            .toList();
        var tokens = new AuthTokensResponse(
            session.tokens().accessToken(),
            session.tokens().refreshToken(),
            session.tokens().tokenType()
        );
        return new LoginResponse(session.user().userId(), session.user().email(), memberships, tokens);
    }

    @PostMapping("/auth/refresh")
    public AuthTokensResponse refresh(@Valid @RequestBody RefreshRequest request, HttpServletRequest http) {
        long started = System.nanoTime();
        try {
            var tokens = authService.refresh(request.refresh_token());
            var claims = tokenService.parseAccessToken(tokens.accessToken());
            auditService.recordAuth("auth.refresh", claims.userId(), claims.email(), 200, http, started);
            return new AuthTokensResponse(tokens.accessToken(), tokens.refreshToken(), tokens.tokenType());
        } catch (InvalidTokenException | InvalidCredentialsException exc) {
            String userId = null;
            String email = null;
            try {
                var claims = tokenService.parseRefreshToken(request.refresh_token());
                userId = claims.userId();
                email = claims.email();
            } catch (RuntimeException ignored) {
                // token ilegible: el evento queda sin actor
            }
            auditService.recordAuth("auth.refresh_failed", userId, email, 401, http, started);
            throw exc;
        }
    }

    @PostMapping("/auth/logout")
    public Map<String, String> logout(@Valid @RequestBody LogoutRequest request, HttpServletRequest http) {
        long started = System.nanoTime();
        String userId = null;
        String email = null;
        try {
            var claims = tokenService.parseRefreshToken(request.refresh_token());
            userId = claims.userId();
            email = claims.email();
        } catch (RuntimeException ignored) {
            // authService.logout lanzara el error correspondiente
        }
        try {
            authService.logout(request.refresh_token());
        } catch (RuntimeException exc) {
            auditService.recordAuth("auth.logout_failed", userId, email, 401, http, started);
            throw exc;
        }
        auditService.recordAuth("auth.logout", userId, email, 200, http, started);
        return Map.of("status", "ok");
    }

    @GetMapping("/me")
    public MeResponse me(@RequestHeader(value = "Authorization", required = false) String authorization) {
        var profile = authService.me(authorization);
        var memberships = profile.memberships().stream()
            .map(item -> new MembershipResponse(item.orgId(), item.role()))
            .toList();
        return new MeResponse(profile.user().userId(), profile.user().email(), memberships);
    }
}
