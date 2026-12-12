package com.clasificacion.platformapi.tenancy;

import static org.hamcrest.Matchers.hasSize;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.support.ApiTestSupport;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

@SpringBootTest
@AutoConfigureMockMvc
class OrgMembersApiTest extends ApiTestSupport {
    @MockitoBean
    AiEngineClient aiEngineClient;

    @Test
    void creatorIsAdminAndListsItself() throws Exception {
        String admin = registerAndLogin(uniqueEmail("admin"));
        String orgId = createOrg(admin, "Org Miembros").path("org_id").asText();

        mvc.perform(get("/orgs").header("Authorization", admin))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$[0].role").value("admin"));
        mvc.perform(get("/me").header("Authorization", admin))
            .andExpect(jsonPath("$.memberships[0].org_id").value(orgId))
            .andExpect(jsonPath("$.memberships[0].role").value("admin"));
        mvc.perform(get("/orgs/" + orgId + "/members").header("Authorization", admin))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$", hasSize(1)))
            .andExpect(jsonPath("$[0].role").value("admin"));
    }

    @Test
    void adminAddsChangesAndRemovesMembers() throws Exception {
        String admin = registerAndLogin(uniqueEmail("admin"));
        String operatorEmail = uniqueEmail("op");
        String operator = registerAndLogin(operatorEmail);
        String operatorId = userId(operator);
        String orgId = createOrg(admin, "Org Alta").path("org_id").asText();

        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", operatorEmail.toUpperCase(), "role", "operator"))))
            .andExpect(status().isCreated())
            .andExpect(jsonPath("$.user_id").value(operatorId))
            .andExpect(jsonPath("$.email").value(operatorEmail))
            .andExpect(jsonPath("$.role").value("operator"));

        // Duplicado, email inexistente y rol invalido.
        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", operatorEmail, "role", "operator"))))
            .andExpect(status().isConflict());
        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", uniqueEmail("nadie"), "role", "operator"))))
            .andExpect(status().isNotFound())
            .andExpect(jsonPath("$.detail").exists());
        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", operatorEmail, "role", "owner"))))
            .andExpect(status().isBadRequest());

        // El operador ve la org con su rol y puede listar miembros.
        mvc.perform(get("/orgs").header("Authorization", operator))
            .andExpect(jsonPath("$[0].role").value("operator"));
        mvc.perform(get("/orgs/" + orgId + "/members").header("Authorization", operator))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$", hasSize(2)));

        mvc.perform(patch("/orgs/" + orgId + "/members/" + operatorId).header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("role", "admin"))))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.role").value("admin"));

        mvc.perform(delete("/orgs/" + orgId + "/members/" + operatorId).header("Authorization", admin))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.status").value("removed"));
        mvc.perform(get("/orgs/" + orgId + "/members").header("Authorization", admin))
            .andExpect(jsonPath("$", hasSize(1)));
        // Ya no es miembro: sin acceso.
        mvc.perform(get("/orgs/" + orgId + "/members").header("Authorization", operator))
            .andExpect(status().isForbidden());
    }

    @Test
    void organizationNeverLosesItsLastAdmin() throws Exception {
        String admin = registerAndLogin(uniqueEmail("admin"));
        String adminId = userId(admin);
        String secondEmail = uniqueEmail("second");
        String second = registerAndLogin(secondEmail);
        String secondId = userId(second);
        String orgId = createOrg(admin, "Org Admin Unico").path("org_id").asText();

        mvc.perform(patch("/orgs/" + orgId + "/members/" + adminId).header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("role", "operator"))))
            .andExpect(status().isConflict())
            .andExpect(jsonPath("$.detail").value("La organizacion debe conservar al menos un admin"));
        mvc.perform(delete("/orgs/" + orgId + "/members/" + adminId).header("Authorization", admin))
            .andExpect(status().isConflict());

        // Con un segundo admin, el primero si puede degradarse.
        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", secondEmail, "role", "admin"))))
            .andExpect(status().isCreated());
        mvc.perform(patch("/orgs/" + orgId + "/members/" + adminId).header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("role", "operator"))))
            .andExpect(status().isOk());

        // Ahora el segundo es el unico admin: no puede quitarse ni degradarse.
        mvc.perform(delete("/orgs/" + orgId + "/members/" + secondId).header("Authorization", second))
            .andExpect(status().isConflict());
        mvc.perform(patch("/orgs/" + orgId + "/members/" + secondId).header("Authorization", second)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("role", "operator"))))
            .andExpect(status().isConflict());
    }

    @Test
    void operatorCannotManageMembers() throws Exception {
        String admin = registerAndLogin(uniqueEmail("admin"));
        String adminId = userId(admin);
        String operatorEmail = uniqueEmail("op");
        String operator = registerAndLogin(operatorEmail);
        String orgId = createOrg(admin, "Org Operador").path("org_id").asText();
        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", admin)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", operatorEmail, "role", "operator"))))
            .andExpect(status().isCreated());

        mvc.perform(post("/orgs/" + orgId + "/members").header("Authorization", operator)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("email", uniqueEmail("x"), "role", "admin"))))
            .andExpect(status().isForbidden())
            .andExpect(jsonPath("$.code").value("ROLE_FORBIDDEN"))
            .andExpect(jsonPath("$.required_role").value("admin"));
        mvc.perform(patch("/orgs/" + orgId + "/members/" + userId(operator)).header("Authorization", operator)
                .contentType(MediaType.APPLICATION_JSON)
                .content(toJson(Map.of("role", "admin"))))
            .andExpect(status().isForbidden());
        mvc.perform(delete("/orgs/" + orgId + "/members/" + adminId).header("Authorization", operator))
            .andExpect(status().isForbidden());
    }

    @Test
    void outsidersAndUnknownOrgsAreRejected() throws Exception {
        String admin = registerAndLogin(uniqueEmail("admin"));
        String outsider = registerAndLogin(uniqueEmail("out"));
        String orgId = createOrg(admin, "Org Cerrada").path("org_id").asText();

        mvc.perform(get("/orgs/" + orgId + "/members").header("Authorization", outsider))
            .andExpect(status().isForbidden());
        mvc.perform(get("/orgs/no-existe/members").header("Authorization", admin))
            .andExpect(status().isNotFound());
        mvc.perform(get("/orgs/" + orgId + "/members"))
            .andExpect(status().isUnauthorized());
    }
}
