package com.clasificacion.platformapi.support;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Path;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

/**
 * Base de los tests de API: contexto Spring completo sobre una SQLite temporal propia de la
 * clase (el motor Python se reemplaza con un mock en cada test) y helpers para registrar
 * usuarios, loguear y crear organizaciones.
 */
public abstract class ApiTestSupport {
    @Autowired
    protected MockMvc mvc;

    @Autowired
    protected ObjectMapper json;

    @DynamicPropertySource
    static void isolatedDatabase(DynamicPropertyRegistry registry) {
        Path db = Path.of(System.getProperty("java.io.tmpdir"), "platform-api-test-" + UUID.randomUUID() + ".db");
        registry.add("spring.datasource.url", () -> "jdbc:sqlite:" + db.toString().replace('\\', '/'));
        registry.add("app.ai-engine.identity-cache-seconds", () -> "30");
    }

    protected static String uniqueEmail(String prefix) {
        return prefix + "-" + UUID.randomUUID().toString().substring(0, 8) + "@test.io";
    }

    /** Registra y loguea; devuelve el header Authorization ("Bearer ..."). */
    protected String registerAndLogin(String email) throws Exception {
        String credentials = json.writeValueAsString(Map.of("email", email, "password", "password123"));
        mvc.perform(post("/auth/register").contentType(MediaType.APPLICATION_JSON).content(credentials))
            .andExpect(status().isOk());
        String body = mvc.perform(post("/auth/login").contentType(MediaType.APPLICATION_JSON).content(credentials))
            .andExpect(status().isOk())
            .andReturn().getResponse().getContentAsString();
        return "Bearer " + json.readTree(body).path("tokens").path("access_token").asText();
    }

    /** Crea una org con el usuario dado (que queda como admin); devuelve {org_id, company_id}. */
    protected JsonNode createOrg(String authorization, String name) throws Exception {
        String companyId = "co-" + UUID.randomUUID().toString().substring(0, 8);
        String body = mvc.perform(post("/orgs")
                .header("Authorization", authorization)
                .contentType(MediaType.APPLICATION_JSON)
                .content(json.writeValueAsString(Map.of("organization_name", name, "company_id", companyId))))
            .andExpect(status().isOk())
            .andReturn().getResponse().getContentAsString();
        return json.readTree(body);
    }

    protected String userId(String authorization) throws Exception {
        String body = mvc.perform(get("/me").header("Authorization", authorization))
            .andExpect(status().isOk())
            .andReturn().getResponse().getContentAsString();
        return json.readTree(body).path("user_id").asText();
    }

    protected String toJson(Object value) throws Exception {
        return json.writeValueAsString(value);
    }
}
