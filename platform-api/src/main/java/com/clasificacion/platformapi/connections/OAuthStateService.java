package com.clasificacion.platformapi.connections;

import com.clasificacion.platformapi.catalog.exception.CatalogException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

/**
 * State OAuth firmado (HMAC-SHA256) y con vencimiento: lleva proveedor, org, company,
 * usuario y un nonce de un solo uso (el AI Engine lo consume al canjear el codigo).
 * Formato: base64url(json) + "." + hex(hmac). El callback publico solo confia en el
 * tenant/usuario si la firma y el vencimiento son validos.
 */
@Component
public class OAuthStateService {
    static final long TTL_SECONDS = 600;
    private final byte[] secret;
    private final ObjectMapper objectMapper;
    private final SecureRandom random = new SecureRandom();

    public OAuthStateService(
        @Value("${app.connections.state-secret:}") String stateSecret,
        @Value("${app.ai-engine.shared-secret:}") String sharedSecret,
        @Value("${app.auth.jwt.secret}") String jwtSecret,
        ObjectMapper objectMapper
    ) {
        // Prioridad: OAUTH_STATE_SECRET > AI_ENGINE_SHARED_SECRET > secreto JWT (derivado con prefijo).
        String chosen = stateSecret != null && !stateSecret.isBlank()
            ? stateSecret
            : "oauth-state:" + (sharedSecret != null && !sharedSecret.isBlank() ? sharedSecret : jwtSecret);
        this.secret = chosen.getBytes(StandardCharsets.UTF_8);
        this.objectMapper = objectMapper;
    }

    public record State(String token, String nonce) {
    }

    public record Claims(String provider, String orgId, String companyId, String userId, String nonce) {
    }

    public State issue(String provider, String orgId, String companyId, String userId) {
        byte[] nonceBytes = new byte[18];
        random.nextBytes(nonceBytes);
        String nonce = Base64.getUrlEncoder().withoutPadding().encodeToString(nonceBytes);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("p", provider);
        payload.put("o", orgId);
        payload.put("c", companyId);
        payload.put("u", userId);
        payload.put("n", nonce);
        payload.put("e", Instant.now().getEpochSecond() + TTL_SECONDS);
        try {
            String body = Base64.getUrlEncoder().withoutPadding().encodeToString(objectMapper.writeValueAsBytes(payload));
            return new State(body + "." + sign(body), nonce);
        } catch (Exception exc) {
            throw new IllegalStateException("No se pudo firmar el state OAuth", exc);
        }
    }

    public Claims verify(String provider, String token) {
        if (token == null || token.isBlank() || !token.contains(".")) {
            throw invalid();
        }
        int dot = token.lastIndexOf('.');
        String body = token.substring(0, dot);
        String signature = token.substring(dot + 1);
        if (!MessageDigest.isEqual(sign(body).getBytes(StandardCharsets.UTF_8), signature.getBytes(StandardCharsets.UTF_8))) {
            throw invalid();
        }
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> payload = objectMapper.readValue(Base64.getUrlDecoder().decode(body), Map.class);
            long expires = ((Number) payload.get("e")).longValue();
            if (expires < Instant.now().getEpochSecond()) {
                throw new CatalogException(HttpStatus.BAD_REQUEST, "La autorizacion OAuth expiro; vuelve a conectar desde la consola");
            }
            if (!provider.equals(payload.get("p"))) {
                throw invalid();
            }
            return new Claims(
                (String) payload.get("p"),
                (String) payload.get("o"),
                (String) payload.get("c"),
                (String) payload.get("u"),
                (String) payload.get("n")
            );
        } catch (CatalogException exc) {
            throw exc;
        } catch (Exception exc) {
            throw invalid();
        }
    }

    private CatalogException invalid() {
        return new CatalogException(HttpStatus.BAD_REQUEST, "Estado OAuth invalido o alterado");
    }

    private String sign(String body) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret, "HmacSHA256"));
            byte[] digest = mac.doFinal(body.getBytes(StandardCharsets.UTF_8));
            StringBuilder builder = new StringBuilder(digest.length * 2);
            for (byte item : digest) {
                builder.append(String.format("%02x", item));
            }
            return builder.toString();
        } catch (Exception exc) {
            throw new IllegalStateException("No se pudo firmar el state OAuth", exc);
        }
    }
}
