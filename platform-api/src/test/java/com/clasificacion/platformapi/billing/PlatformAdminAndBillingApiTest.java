package com.clasificacion.platformapi.billing;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.clasificacion.platformapi.support.ApiTestSupport;
import com.fasterxml.jackson.databind.JsonNode;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

/** Panel de plataforma (solo PLATFORM_ADMIN_EMAILS, contexto __platform__) y plan de la empresa (checkout solo admin). */
@SpringBootTest
@AutoConfigureMockMvc
class PlatformAdminAndBillingApiTest extends ApiTestSupport {
    private static final String ROOT = uniqueEmail("root");

    @MockitoBean
    AiEngineClient aiEngineClient;

    @DynamicPropertySource
    static void platformAdmins(DynamicPropertyRegistry registry) {
        registry.add("app.platform.admin-emails", () -> ROOT);
    }

    @Test
    void onlyPlatformAdminsReachThePlatformPanel() throws Exception {
        String regular = registerAndLogin(uniqueEmail("regular"));
        mvc.perform(get("/platform/me").header("Authorization", regular))
            .andExpect(status().isOk()).andExpect(jsonPath("$.platform_admin").value(false));
        mvc.perform(get("/platform/tenants").header("Authorization", regular)).andExpect(status().isForbidden());
        verifyNoInteractions(aiEngineClient);

        String root = registerAndLogin(ROOT);
        when(aiEngineClient.internalRequest(any(), eq("GET"), eq("/platform/tenants"), isNull())).thenReturn(Map.of("items", java.util.List.of()));
        mvc.perform(get("/platform/me").header("Authorization", root)).andExpect(jsonPath("$.platform_admin").value(true));
        mvc.perform(get("/platform/tenants").header("Authorization", root)).andExpect(status().isOk());
        ArgumentCaptor<AiRequestContext> context = ArgumentCaptor.forClass(AiRequestContext.class);
        verify(aiEngineClient).internalRequest(context.capture(), eq("GET"), eq("/platform/tenants"), isNull());
        assertThat(context.getValue().companyId()).isEqualTo("__platform__");
    }

    @Test
    void checkoutRequiresOrgAdminAndOnlyForwardsKnownFields() throws Exception {
        String admin = registerAndLogin(uniqueEmail("owner"));
        JsonNode org = createOrg(admin, "Org Cobro");
        String orgId = org.path("org_id").asText();
        when(aiEngineClient.internalRequest(any(), eq("POST"), eq("/billing/checkout"), any())).thenReturn(Map.of("url", "https://pago"));
        mvc.perform(post("/billing/checkout").param("org_id", orgId).header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("plan_key", "inicial", "currency", "CLP", "success_url", "https://ok", "cancel_url", "https://no",
                    "status", "active"))))
            .andExpect(status().isOk()).andExpect(jsonPath("$.url").value("https://pago"));
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Object> body = ArgumentCaptor.forClass(Object.class);
        verify(aiEngineClient).internalRequest(any(), eq("POST"), eq("/billing/checkout"), body.capture());
        assertThat((Map<String, Object>) body.getValue()).containsKeys("plan_key", "currency").doesNotContainKey("status");
    }
}
