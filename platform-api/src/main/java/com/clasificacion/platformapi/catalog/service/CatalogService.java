package com.clasificacion.platformapi.catalog.service;

import com.clasificacion.platformapi.auth.service.AuthService;
import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.ai.contract.AiFlowDebugRequest;
import com.clasificacion.platformapi.ai.contract.AiRuntimeExecuteRequest;
import com.clasificacion.platformapi.ai.contract.AiRuntimeExecuteResponse;
import com.clasificacion.platformapi.ai.exception.AiEngineException;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.clasificacion.platformapi.catalog.domain.Flow;
import com.clasificacion.platformapi.catalog.domain.PublishedSkillDefinition;
import com.clasificacion.platformapi.catalog.domain.Skill;
import com.clasificacion.platformapi.catalog.dto.CreateFlowRequest;
import com.clasificacion.platformapi.catalog.dto.CreateSkillRequest;
import com.clasificacion.platformapi.catalog.dto.FlowDebugRequest;
import com.clasificacion.platformapi.catalog.dto.RuntimeExecuteRequest;
import com.clasificacion.platformapi.catalog.dto.UpdateFlowRequest;
import com.clasificacion.platformapi.catalog.dto.UpdateSkillRequest;
import com.clasificacion.platformapi.catalog.exception.CatalogException;
import com.clasificacion.platformapi.catalog.repository.JdbcFlowRepository;
import com.clasificacion.platformapi.catalog.repository.JdbcSkillRepository;
import com.clasificacion.platformapi.tenancy.repository.JdbcOrganizationRepository;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.client.ResourceAccessException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

@Service
public class CatalogService {
    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(CatalogService.class);
    private static final String STATUS_DRAFT = "draft";
    private static final String STATUS_PUBLISHED = "published";
    private static final String STATUS_ARCHIVED = "archived";

    private final AuthService authService;
    private final JdbcOrganizationRepository organizations;
    private final JdbcSkillRepository skills;
    private final JdbcFlowRepository flows;
    private final AiEngineClient aiEngineClient;
    private final ObjectMapper objectMapper;

    public CatalogService(
        AuthService authService,
        JdbcOrganizationRepository organizations,
        JdbcSkillRepository skills,
        JdbcFlowRepository flows,
        AiEngineClient aiEngineClient,
        ObjectMapper objectMapper
    ) {
        this.authService = authService;
        this.organizations = organizations;
        this.skills = skills;
        this.flows = flows;
        this.aiEngineClient = aiEngineClient;
        this.objectMapper = objectMapper;
    }

    public Skill createSkill(String authorization, CreateSkillRequest request) {
        TenantScope scope = resolveScope(authorization, request.org_id(), request.company_id());
        return skills.create(
            scope.orgId(),
            scope.companyId(),
            request.name().trim(),
            normalizeText(request.description()),
            normalizeJson(request.definition_json(), "{}"),
            normalizeStatus(request.status())
        );
    }

    public List<Skill> listSkills(String authorization, String orgId, String companyId) {
        TenantScope scope = resolveScope(authorization, orgId, companyId);
        return skills.listByTenant(scope.orgId(), scope.companyId());
    }

    public Skill updateSkill(String authorization, String skillId, UpdateSkillRequest request) {
        TenantScope scope = resolveScope(authorization, request.org_id(), request.company_id());
        return skills.updateScoped(
            skillId,
            scope.orgId(),
            scope.companyId(),
            normalizeOptionalText(request.name()),
            normalizeOptionalText(request.description()),
            normalizeOptionalJson(request.definition_json()),
            normalizeOptionalStatus(request.status())
        ).orElseThrow(() -> new CatalogException(HttpStatus.NOT_FOUND, "Skill no encontrada"));
    }

    public Flow createFlow(String authorization, CreateFlowRequest request) {
        TenantScope scope = resolveScope(authorization, request.org_id(), request.company_id());
        return flows.create(
            scope.orgId(),
            scope.companyId(),
            request.name().trim(),
            normalizeText(request.description()),
            normalizeJson(request.graph_json(), "{}"),
            normalizeStatus(request.status())
        );
    }

    public List<Flow> listFlows(String authorization, String orgId, String companyId) {
        TenantScope scope = resolveScope(authorization, orgId, companyId);
        return flows.listByTenant(scope.orgId(), scope.companyId());
    }

    public Flow updateFlow(String authorization, String flowId, UpdateFlowRequest request) {
        TenantScope scope = resolveScope(authorization, request.org_id(), request.company_id());
        Flow updated = flows.updateScoped(
            flowId,
            scope.orgId(),
            scope.companyId(),
            normalizeOptionalText(request.name()),
            normalizeOptionalText(request.description()),
            normalizeOptionalJson(request.graph_json()),
            normalizeOptionalStatus(request.status())
        ).orElseThrow(() -> new CatalogException(HttpStatus.NOT_FOUND, "Flow no encontrado"));
        // Fase 16: un flujo que deja de estar publicado apaga sus disparadores Gmail/Slack.
        if (request.status() != null && !STATUS_PUBLISHED.equals(updated.status())) {
            try {
                Map<String, Object> body = new LinkedHashMap<>();
                body.put("version", 0);
                body.put("active", false);
                AiRequestContext context = resolveAiRequestContext(authorization, scope);
                aiEngineClient.internalRequest(context, "PUT", "/runtime/flows/" + encodePath(flowId) + "/triggers", body);
            } catch (RuntimeException exc) {
                log.warn("flow_trigger_deactivate_failed flow={} detail={}", flowId, exc.getMessage());
            }
        }
        return updated;
    }

    /**
     * Fase 16: registra en el AI Engine los disparadores por evento (trigger.gmail / trigger.slack)
     * de la version publicada, con las skills publicadas del tenant. Si la version ya no tiene
     * disparadores, el motor desactiva los registros previos. Devuelve avisos legibles.
     */
    public List<String> syncFlowTriggers(String authorization, String flowId, String orgId, String companyId, int version) {
        TenantScope scope = resolveScope(authorization, orgId, companyId);
        String graphJson = flows.findVersionGraph(flowId, version).orElse(null);
        boolean hasEventTrigger = graphJson != null && (graphJson.contains("\"trigger.gmail\"") || graphJson.contains("\"trigger.slack\"") || graphJson.contains("\"trigger.agent_tool\""));
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("version", version);
        body.put("definition", graphJson == null ? null : parseJson(graphJson, "El grafo publicado del flow no es JSON valido"));
        body.put("skills", publishedSkills(scope));
        body.put("active", graphJson != null);
        flows.findScoped(flowId, scope.orgId(), scope.companyId()).ifPresent(flow -> body.put("flow_name", flow.name()));
        List<String> warnings = new ArrayList<>();
        try {
            AiRequestContext context = resolveAiRequestContext(authorization, scope);
            Object result = aiEngineClient.internalRequest(context, "PUT", "/runtime/flows/" + encodePath(flowId) + "/triggers", body);
            if (result instanceof Map<?, ?> map && map.get("warnings") instanceof List<?> list) {
                list.forEach(item -> warnings.add(String.valueOf(item)));
            }
        } catch (RuntimeException exc) {
            log.warn("flow_trigger_sync_failed flow={} detail={}", flowId, exc.getMessage());
            if (hasEventTrigger) {
                warnings.add("No se pudieron registrar los disparadores en el AI Engine: " + exc.getMessage());
            }
        }
        return warnings;
    }

    public int publishSkill(String authorization, String skillId, String orgId, String companyId) {
        TenantScope scope = resolveScope(authorization, orgId, companyId);
        String userId = authService.me(authorization).user().userId();
        int version = skills.publishScoped(skillId, scope.orgId(), scope.companyId(), userId);
        if (version < 0) {
            throw new CatalogException(HttpStatus.NOT_FOUND, "Skill no encontrada");
        }
        // Fase 16: los disparadores activos guardan una copia de las skills publicadas; se refresca.
        for (Flow flow : flows.listByTenant(scope.orgId(), scope.companyId())) {
            if (!STATUS_PUBLISHED.equals(flow.status())) {
                continue;
            }
            Integer flowVersion = flows.latestVersion(flow.flowId());
            String graphJson = flowVersion == null ? null : flows.findVersionGraph(flow.flowId(), flowVersion).orElse(null);
            if (graphJson != null && (graphJson.contains("\"trigger.gmail\"") || graphJson.contains("\"trigger.slack\"") || graphJson.contains("\"trigger.agent_tool\""))) {
                syncFlowTriggers(authorization, flow.flowId(), orgId, companyId, flowVersion);
            }
        }
        return version;
    }

    public int publishFlow(String authorization, String flowId, String orgId, String companyId) {
        TenantScope scope = resolveScope(authorization, orgId, companyId);
        String userId = authService.me(authorization).user().userId();
        int version = flows.publishScoped(flowId, scope.orgId(), scope.companyId(), userId);
        if (version < 0) {
            throw new CatalogException(HttpStatus.NOT_FOUND, "Flow no encontrado");
        }
        return version;
    }

    public AiRuntimeExecuteResponse executePublishedSkill(
        String authorization,
        String skillId,
        RuntimeExecuteRequest request
    ) {
        TenantScope scope = resolveScope(authorization, request.org_id(), request.company_id());
        Skill skill = skills.findScoped(skillId, scope.orgId(), scope.companyId())
            .orElseThrow(() -> new CatalogException(HttpStatus.NOT_FOUND, "Skill no encontrada"));
        if (!STATUS_PUBLISHED.equals(skill.status())) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "La skill debe estar publicada antes de ejecutar");
        }

        Integer version = skills.latestVersion(skillId);
        if (version == null || version <= 0) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "No hay version publicada para la skill");
        }

        String definitionJson = skills.findVersionDefinition(skillId, version).orElse(skill.definitionJson());
        Object definition = parseJson(definitionJson, "La definicion publicada de la skill no es JSON valido");
        Map<String, Object> skillSnapshot = new LinkedHashMap<>();
        skillSnapshot.put("name", skill.name());
        skillSnapshot.put("version", version);
        skillSnapshot.put("definition", definition);
        Map<String, Object> skillMap = new LinkedHashMap<>();
        skillMap.put(skillId, skillSnapshot);

        AiRequestContext context = resolveAiRequestContext(authorization, scope);
        final int publishedVersion = version;
        return callAiEngine(() -> aiEngineClient.executePublishedSkill(
            context,
            skillId,
            new AiRuntimeExecuteRequest(publishedVersion, request.input(), definition, skillMap, request.options())
        ));
    }

    public AiRuntimeExecuteResponse executePublishedFlow(
        String authorization,
        String flowId,
        RuntimeExecuteRequest request
    ) {
        TenantScope scope = resolveScope(authorization, request.org_id(), request.company_id());
        Flow flow = flows.findScoped(flowId, scope.orgId(), scope.companyId())
            .orElseThrow(() -> new CatalogException(HttpStatus.NOT_FOUND, "Flow no encontrado"));
        if (!STATUS_PUBLISHED.equals(flow.status())) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "El flow debe estar publicado antes de ejecutar");
        }

        Integer version = flows.latestVersion(flowId);
        if (version == null || version <= 0) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "No hay version publicada para el flow");
        }

        String graphJson = flows.findVersionGraph(flowId, version).orElse(flow.graphJson());
        Object graph = parseJson(graphJson, "El grafo publicado del flow no es JSON valido");

        AiRequestContext context = resolveAiRequestContext(authorization, scope);
        final int publishedVersion = version;
        return callAiEngine(() -> aiEngineClient.executePublishedFlow(
            context,
            flowId,
            new AiRuntimeExecuteRequest(
                publishedVersion,
                request.input(),
                graph,
                publishedSkills(scope),
                request.options(),
                actorEmail(authorization)
            )
        ));
    }

    /** Ejecuta un grafo inline sin publicar (editor visual: depurar / probar nodo). */
    public AiRuntimeExecuteResponse debugFlow(String authorization, FlowDebugRequest request) {
        TenantScope scope = resolveScope(authorization, request.org_id(), request.company_id());
        String flowId = request.flow_id();
        if (flowId != null && !flowId.isBlank()) {
            flows.findScoped(flowId, scope.orgId(), scope.companyId())
                .orElseThrow(() -> new CatalogException(HttpStatus.NOT_FOUND, "Flow no encontrado"));
        }
        Object graph = request.graph();
        if (graph instanceof String raw) {
            graph = parseJson(raw, "graph no es JSON valido");
        }
        if (!(graph instanceof Map<?, ?>)) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "graph debe ser un objeto {nodes, edges}");
        }
        AiRequestContext context = resolveAiRequestContext(authorization, scope);
        final Object inlineGraph = graph;
        return callAiEngine(() -> aiEngineClient.debugFlow(
            context,
            new AiFlowDebugRequest(
                inlineGraph,
                request.input(),
                publishedSkills(scope),
                request.options(),
                flowId,
                actorEmail(authorization)
            )
        ));
    }

    /** Historial persistente de ejecuciones del flow (lo guarda el AI Engine en cada execute/debug). */
    public Object listFlowExecutions(String authorization, String flowId, String orgId, String companyId, int limit, Long beforeMs) {
        TenantScope scope = resolveScope(authorization, orgId, companyId);
        flows.findScoped(flowId, scope.orgId(), scope.companyId())
            .orElseThrow(() -> new CatalogException(HttpStatus.NOT_FOUND, "Flow no encontrado"));
        AiRequestContext context = resolveAiRequestContext(authorization, scope);
        String query = "?limit=" + Math.max(1, Math.min(limit, 200)) + (beforeMs == null ? "" : "&before_ms=" + beforeMs);
        return callAiEngineRaw(() -> aiEngineClient.internalGet(
            context,
            "/runtime/flows/" + encodePath(flowId) + "/executions" + query
        ));
    }

    public Object getFlowExecution(String authorization, String flowId, String executionId, String orgId, String companyId) {
        TenantScope scope = resolveScope(authorization, orgId, companyId);
        flows.findScoped(flowId, scope.orgId(), scope.companyId())
            .orElseThrow(() -> new CatalogException(HttpStatus.NOT_FOUND, "Flow no encontrado"));
        AiRequestContext context = resolveAiRequestContext(authorization, scope);
        return callAiEngineRaw(() -> aiEngineClient.internalGet(
            context,
            "/runtime/flows/" + encodePath(flowId) + "/executions/" + encodePath(executionId)
        ));
    }

    private static String encodePath(String value) {
        return java.net.URLEncoder.encode(value, java.nio.charset.StandardCharsets.UTF_8).replace("+", "%20");
    }

    private String actorEmail(String authorization) {
        try {
            return authService.me(authorization).user().email();
        } catch (RuntimeException exc) {
            return null;
        }
    }

    private Object callAiEngineRaw(Supplier<Object> call) {
        try {
            return call.get();
        } catch (AiEngineException exc) {
            HttpStatus status = HttpStatus.resolve(exc.statusCode());
            if (status == null || status.is5xxServerError()) {
                status = HttpStatus.BAD_GATEWAY;
            }
            throw new CatalogException(status, exc.getMessage());
        } catch (ResourceAccessException exc) {
            throw new CatalogException(HttpStatus.BAD_GATEWAY, "AI engine no disponible: " + exc.getMessage());
        }
    }

    private Map<String, Object> publishedSkills(TenantScope scope) {
        Map<String, Object> result = new LinkedHashMap<>();
        for (PublishedSkillDefinition item : skills.listPublishedDefinitions(scope.orgId(), scope.companyId())) {
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("name", item.name());
            snapshot.put("version", item.version());
            snapshot.put("definition_json", item.definitionJson());
            result.put(item.skillId(), snapshot);
        }
        return result;
    }

    private Object parseJson(String raw, String errorMessage) {
        if (raw == null || raw.isBlank()) {
            return new LinkedHashMap<String, Object>();
        }
        try {
            return objectMapper.readValue(raw, new TypeReference<Object>() { });
        } catch (Exception exc) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, errorMessage);
        }
    }

    private AiRuntimeExecuteResponse callAiEngine(Supplier<AiRuntimeExecuteResponse> call) {
        try {
            return call.get();
        } catch (AiEngineException exc) {
            HttpStatus status = HttpStatus.resolve(exc.statusCode());
            if (status == null || status.is5xxServerError()) {
                status = HttpStatus.BAD_GATEWAY;
            }
            throw new CatalogException(status, exc.getMessage());
        } catch (ResourceAccessException exc) {
            throw new CatalogException(HttpStatus.BAD_GATEWAY, "AI engine no disponible: " + exc.getMessage());
        }
    }

    private TenantScope resolveScope(String authorization, String orgId, String companyId) {
        var profile = authService.me(authorization);
        var organization = organizations.findById(orgId)
            .orElseThrow(() -> new CatalogException(HttpStatus.BAD_REQUEST, "org_id invalido"));

        if (!organization.companyId().equals(companyId)) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "company_id no coincide con org_id");
        }

        var membership = profile.memberships().stream()
            .filter(item -> item.orgId().equals(orgId))
            .findFirst()
            .orElseThrow(() -> new CatalogException(HttpStatus.FORBIDDEN, "No tienes acceso a ese org_id"));
        com.clasificacion.platformapi.security.OrgRoleGuard.enforce(membership.role());

        return new TenantScope(orgId, companyId);
    }

    private AiRequestContext resolveAiRequestContext(String authorization, TenantScope scope) {
        var profile = authService.me(authorization);
        return new AiRequestContext(
            scope.companyId(),
            scope.orgId(),
            profile.user().userId(),
            java.util.UUID.randomUUID().toString()
        );
    }

    private String normalizeText(String value) {
        if (value == null) {
            return "";
        }
        return value.trim();
    }

    private String normalizeOptionalText(String value) {
        if (value == null) {
            return null;
        }
        return value.trim();
    }

    private String normalizeJson(String value, String fallback) {
        if (value == null || value.isBlank()) {
            return fallback;
        }
        return value;
    }

    private String normalizeOptionalJson(String value) {
        if (value == null) {
            return null;
        }
        if (value.isBlank()) {
            return "{}";
        }
        return value;
    }

    private String normalizeStatus(String status) {
        if (status == null || status.isBlank()) {
            return STATUS_DRAFT;
        }
        return assertStatus(status);
    }

    private String normalizeOptionalStatus(String status) {
        if (status == null) {
            return null;
        }
        if (status.isBlank()) {
            return STATUS_DRAFT;
        }
        return assertStatus(status);
    }

    private String assertStatus(String status) {
        String normalized = status.trim().toLowerCase();
        if (!normalized.equals(STATUS_DRAFT) && !normalized.equals(STATUS_PUBLISHED) && !normalized.equals(STATUS_ARCHIVED)) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "status invalido. Usa draft, published o archived");
        }
        return normalized;
    }

    private record TenantScope(String orgId, String companyId) {
    }
}
