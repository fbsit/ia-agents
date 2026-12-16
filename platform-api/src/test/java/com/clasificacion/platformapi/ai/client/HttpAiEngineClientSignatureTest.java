package com.clasificacion.platformapi.ai.client;

import static org.assertj.core.api.Assertions.assertThat;

import com.clasificacion.platformapi.ai.config.AiEngineProperties;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.HexFormat;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.RestClient;

/**
 * Firma HMAC que HttpAiEngineClient manda al motor: HMAC-SHA256 hex sobre
 * "timestamp\ncompany_id\norg_id\nuser_id\nrequest_id" (contrato de backend/.../api/support/auth.py).
 * Se usa un servidor HTTP real del JDK para ver exactamente los headers y la ruta que salen.
 */
class HttpAiEngineClientSignatureTest {
    private static final String SECRET = "secreto-compartido-de-prueba";

    private HttpServer server;
    private final AtomicReference<Headers> lastHeaders = new AtomicReference<>();
    private final AtomicReference<String> lastPath = new AtomicReference<>();
    private final AtomicReference<String> lastMethod = new AtomicReference<>();
    private volatile int responseStatus = 200;
    private volatile String responseBody = "{\"ok\":true}";

    @BeforeEach
    void startServer() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            lastHeaders.set(exchange.getRequestHeaders());
            lastPath.set(exchange.getRequestURI().toString());
            lastMethod.set(exchange.getRequestMethod());
            exchange.getRequestBody().readAllBytes();
            byte[] bytes = responseBody.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(responseStatus, bytes.length);
            exchange.getResponseBody().write(bytes);
            exchange.close();
        });
        server.start();
    }

    @AfterEach
    void stopServer() {
        server.stop(0);
    }

    private HttpAiEngineClient client(String secret) {
        var properties = new AiEngineProperties(
            "http://127.0.0.1:" + server.getAddress().getPort(),
            "/api",
            Duration.ofSeconds(2),
            Duration.ofSeconds(5),
            secret
        );
        return new HttpAiEngineClient(RestClient.builder(), new ObjectMapper(), properties);
    }

    private static String expectedSignature(String timestamp, AiRequestContext context) throws Exception {
        String canonical = String.join("\n", timestamp, context.companyId(), context.orgId(), context.userId(), context.requestId());
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(SECRET.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        return HexFormat.of().formatHex(mac.doFinal(canonical.getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void signsCanonicalStringAndPropagatesTenantHeaders() throws Exception {
        var context = new AiRequestContext("empresa-a", "org-123", "user-9", "req-42");
        long before = Instant.now().getEpochSecond();

        client(SECRET).internalRequest(context, "GET", "/agents/a1/retrieval/decision-history", null);

        Headers headers = lastHeaders.get();
        assertThat(lastPath.get()).isEqualTo("/api/internal/ai/agents/a1/retrieval/decision-history");
        assertThat(headers.getFirst("X-Company-Id")).isEqualTo("empresa-a");
        assertThat(headers.getFirst("X-Org-Id")).isEqualTo("org-123");
        assertThat(headers.getFirst("X-User-Id")).isEqualTo("user-9");
        assertThat(headers.getFirst("X-Request-Id")).isEqualTo("req-42");

        String timestamp = headers.getFirst("X-Platform-Timestamp");
        assertThat(Long.parseLong(timestamp)).isBetween(before, Instant.now().getEpochSecond());
        String signature = headers.getFirst("X-Platform-Signature");
        assertThat(signature).matches("[0-9a-f]{64}");
        assertThat(signature).isEqualTo(expectedSignature(timestamp, context));
    }

    @Test
    void signatureChangesWithTenant() throws Exception {
        var client = client(SECRET);
        client.internalRequest(new AiRequestContext("empresa-a", "org-1", "u", "r"), "GET", "/x", null);
        String first = lastHeaders.get().getFirst("X-Platform-Signature");
        String ts = lastHeaders.get().getFirst("X-Platform-Timestamp");
        assertThat(first).isEqualTo(expectedSignature(ts, new AiRequestContext("empresa-a", "org-1", "u", "r")));
        assertThat(first).isNotEqualTo(expectedSignature(ts, new AiRequestContext("empresa-b", "org-1", "u", "r")));
    }

    @Test
    void withoutSecretNoSignatureHeadersAreSent() {
        client("").internalRequest(new AiRequestContext("empresa-a", "org-1", "u", "r"), "GET", "/x", null);
        assertThat(lastHeaders.get().getFirst("X-Platform-Signature")).isNull();
        assertThat(lastHeaders.get().getFirst("X-Platform-Timestamp")).isNull();
        assertThat(lastHeaders.get().getFirst("X-Company-Id")).isEqualTo("empresa-a");
    }

    @Test
    void internalExchangeKeepsEngineStatusCode() {
        responseStatus = 202;
        responseBody = "{\"build_id\":\"b1\",\"status\":\"queued\"}";
        var response = client(SECRET).internalExchange(
            new AiRequestContext("empresa-a", "org-1", "u", "r"), "POST", "/agents/a1/index/builds", Map.of()
        );
        assertThat(lastMethod.get()).isEqualTo("POST");
        assertThat(lastPath.get()).isEqualTo("/api/internal/ai/agents/a1/index/builds");
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.ACCEPTED);
        assertThat(response.getBody()).isEqualTo(Map.of("build_id", "b1", "status", "queued"));
    }
}
