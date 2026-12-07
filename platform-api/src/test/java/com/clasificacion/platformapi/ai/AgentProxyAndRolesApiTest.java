package com.clasificacion.platformapi.ai;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.ai.contract.AiAgentIndexBuildResponse;
import com.clasificacion.platformapi.ai.contract.AiAgentIndexStatusResponse;
import com.clasificacion.platformapi.ai.contract.AiDeleteResponse;
import com.clasificacion.platformapi.ai.exception.AiEngineException;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.clasificacion.platformapi.support.ApiTestSupport;
import com.fasterxml.jackson.databind.JsonNode;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

/**
 * Proxies nuevos hacia el motor (feedback, retrieval, reindexado asincrono) y autorizacion
 * por rol: el operador recibe 403 en escrituras de configuracion (sin tocar el motor) y el
 * admin pasa; el operador si puede dejar feedback y leer.
 */
@SpringBootTest
@AutoConfigureMockMvc
class AgentProxyAndRolesApiTest extends ApiTestSupport {
    @MockitoBean
    AiEngineClient aiEngineClient;

    private String admin;
    private String operator;
    private String orgId;
    private String companyId;

    @BeforeEach
    void tenantWithAdminAndOperator() throws Exception {
        admin = registerAndLogin(uniqueEmail("admin"));
        String operatorEmail = uniqueEmail("op");
        operator = registerAndLogin(operatorEmail);
        JsonNode org = createOrg(admin, "Org Proxies");
        orgId = org.path("org_id").asText();
        companyId = org.path("company_id").asText();
        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", operatorEmail, "role", "operator"))))
            .andExpect(status().isCreated());
    }

    // --- Autorizacion por rol ---------------------------------------------------

    @Test
    void operatorGets403OnAgentWriteAndEngineIsNeverCalled() throws Exception {
        mvc.perform(delete("/agents/a1").param("org_id", orgId).header("Authorization", operator))
            .andExpect(status().isForbidden())
            .andExpect(jsonPath("$.code").value("ROLE_FORBIDDEN"))
            .andExpect(jsonPath("$.required_role").value("admin"));
        verifyNoInteractions(aiEngineClient);
    }

    @Test
    void adminPassesOnAgentWrite() throws Exception {
        when(aiEngineClient.deleteAgent(any(), eq("a1"))).thenReturn(new AiDeleteResponse("deleted", "a1"));
        mvc.perform(delete("/agents/a1").param("org_id", orgId).header("Authorization", admin))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.status").value("deleted"));

        ArgumentCaptor<AiRequestContext> context = ArgumentCaptor.forClass(AiRequestContext.class);
        verify(aiEngineClient).deleteAgent(context.capture(), eq("a1"));
        assertThat(context.getValue().orgId()).isEqualTo(orgId);
        assertThat(context.getValue().companyId()).isEqualTo(companyId);
        assertThat(context.getValue().userId()).isEqualTo(userId(admin));
    }

    @Test
    void operatorCanReadAgents() throws Exception {
        when(aiEngineClient.listAgents(any())).thenReturn(List.of());
        mvc.perform(get("/agents").param("org_id", orgId).header("Authorization", operator))
            .andExpect(status().isOk());
    }

    @Test
    void roleIsEnforcedInCatalogAndConnectorsToo() throws Exception {
        mvc.perform(put("/connections/apps/gmail").header("Authorization", operator)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("org_id", orgId, "company_id", companyId, "client_id", "x"))))
            .andExpect(status().isForbidden());
        mvc.perform(post("/skills").header("Authorization", operator)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("org_id", orgId, "company_id", companyId, "name", "skill"))))
            .andExpect(status().isForbidden());
        mvc.perform(get("/skills").param("org_id", orgId).param("company_id", companyId)
                .header("Authorization", operator))
            .andExpect(status().isOk());
        mvc.perform(put("/settings/llm").header("Authorization", operator)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("org_id", orgId, "company_id", companyId, "generation_provider", "openai"))))
            .andExpect(status().isForbidden());
        verifyNoInteractions(aiEngineClient);
    }

    @Test
    void demotedAdminLosesWriteAccessImmediately() throws Exception {
        String second = uniqueEmail("second");
        String secondAuth = registerAndLogin(second);
        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", second, "role", "admin"))))
            .andExpect(status().isCreated());
        when(aiEngineClient.deleteAgent(any(), eq("a1"))).thenReturn(new AiDeleteResponse("deleted", "a1"));
        mvc.perform(delete("/agents/a1").param("org_id", orgId).header("Authorization", secondAuth))
            .andExpect(status().isOk());

        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                .patch("/orgs/" + orgId + "/members/" + userId(secondAuth)).header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("role", "operator"))))
            .andExpect(status().isOk());
        // El cache de identidad del gateway se invalida al cambiar la membresia.
        mvc.perform(delete("/agents/a1").param("org_id", orgId).header("Authorization", secondAuth))
            .andExpect(status().isForbidden());
    }

    // --- Proxies nuevos -----------------------------------------------------------

    @Test
    void operatorRecordsFeedbackThroughProxy() throws Exception {
        Map<String, Object> summary = Map.of("agent_id", "a1", "feedback_total", 1, "thumbs_up", 1);
        when(aiEngineClient.internalRequest(any(), eq("POST"), eq("/agents/a1/feedback"), any())).thenReturn(summary);

        mvc.perform(post("/agents/a1/feedback").header("Authorization", operator)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("org_id", orgId, "rating", "up", "question", "q", "answer", "a"))))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.feedback_total").value(1));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Object> body = ArgumentCaptor.forClass(Object.class);
        ArgumentCaptor<AiRequestContext> context = ArgumentCaptor.forClass(AiRequestContext.class);
        verify(aiEngineClient).internalRequest(context.capture(), eq("POST"), eq("/agents/a1/feedback"), body.capture());
        assertThat(context.getValue().orgId()).isEqualTo(orgId);
        // El tenant viaja en headers firmados, no en el cuerpo.
        @SuppressWarnings("unchecked")
        Map<String, Object> sent = (Map<String, Object>) body.getValue();
        assertThat(sent).containsEntry("rating", "up").doesNotContainKey("org_id");
    }

    @Test
    void retrievalReadsAreProxiedForOperator() throws Exception {
        when(aiEngineClient.internalRequest(any(), eq("GET"), eq("/agents/a1/retrieval/compare?since_days=7"), any()))
            .thenReturn(Map.of("current_backend", "tfidf"));
        when(aiEngineClient.internalRequest(any(), eq("GET"), eq("/agents/a1/retrieval/decision-history"), any()))
            .thenReturn(List.of(Map.of("decision", "mantener")));

        mvc.perform(get("/agents/a1/retrieval/compare").param("org_id", orgId).param("since_days", "7")
                .header("Authorization", operator))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.current_backend").value("tfidf"));
        mvc.perform(get("/agents/a1/retrieval/decision-history").param("org_id", orgId)
                .header("Authorization", operator))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$[0].decision").value("mantener"));
    }

    @Test
    void ragDecisionRequiresAdmin() throws Exception {
        Map<String, Object> decision = Map.of("org_id", orgId, "decision", "mantener", "current_backend", "tfidf",
            "reason", "sin diferencias relevantes");
        mvc.perform(post("/agents/a1/retrieval/decision").header("Authorization", operator)
                .contentType(MediaType.APPLICATION_JSON).content(toJson(decision)))
            .andExpect(status().isForbidden());
        verify(aiEngineClient, never()).internalRequest(any(), anyString(), anyString(), any());

        when(aiEngineClient.internalRequest(any(), eq("POST"), eq("/agents/a1/retrieval/decision"), any()))
            .thenReturn(Map.of("decision", "mantener"));
        mvc.perform(post("/agents/a1/retrieval/decision").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON).content(toJson(decision)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.decision").value("mantener"));
    }

    @Test
    void indexBuildsKeepEngineStatusCodes() throws Exception {
        when(aiEngineClient.internalExchange(any(), eq("POST"), eq("/agents/a1/index/builds"), any()))
            .thenReturn(ResponseEntity.status(202).body(Map.of("build_id", "b1", "status", "queued")));
        when(aiEngineClient.internalExchange(any(), eq("GET"), eq("/agents/a1/index/builds/b1"), any()))
            .thenReturn(ResponseEntity.ok(Map.of("build_id", "b1", "status", "done", "total_chunks", 12)));
        when(aiEngineClient.internalExchange(any(), eq("GET"), eq("/agents/a1/index/builds/nope"), any()))
            .thenThrow(new AiEngineException(404, "NOT_FOUND", "Build no encontrado", "r1"));

        mvc.perform(post("/agents/a1/index/builds").param("org_id", orgId).header("Authorization", operator))
            .andExpect(status().isForbidden());
        mvc.perform(post("/agents/a1/index/builds").param("org_id", orgId).header("Authorization", admin))
            .andExpect(status().isAccepted())
            .andExpect(jsonPath("$.build_id").value("b1"))
            .andExpect(jsonPath("$.status").value("queued"));
        mvc.perform(get("/agents/a1/index/builds/b1").param("org_id", orgId).header("Authorization", operator))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.status").value("done"));
        mvc.perform(get("/agents/a1/index/builds/nope").param("org_id", orgId).header("Authorization", operator))
            .andExpect(status().isNotFound())
            .andExpect(jsonPath("$.detail").value("Build no encontrado"));
    }

    @Test
    void indexStatusExposesLatestBuild() throws Exception {
        var build = new AiAgentIndexBuildResponse("b1", "a1", "running", "tfidf", 3, null, null,
            "2026-12-07T10:00:00Z", "2026-12-07T10:00:01Z", null, null);
        when(aiEngineClient.getAgentIndexStatus(any(), eq("a1")))
            .thenReturn(new AiAgentIndexStatusResponse("a1", true, "2026-12-06T10:00:00Z", 3, 3, 0, 0, null, build, 240000L));

        mvc.perform(get("/agents/a1/index/status").param("org_id", orgId).header("Authorization", operator))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.latest_build.build_id").value("b1"))
            .andExpect(jsonPath("$.latest_build.status").value("running"))
            .andExpect(jsonPath("$.time_to_ready_ms").value(240000));
    }
}
