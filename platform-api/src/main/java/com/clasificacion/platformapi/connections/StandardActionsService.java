package com.clasificacion.platformapi.connections;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.ai.exception.AiEngineException;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.clasificacion.platformapi.auth.service.AuthService;
import com.clasificacion.platformapi.catalog.domain.Flow;
import com.clasificacion.platformapi.catalog.exception.CatalogException;
import com.clasificacion.platformapi.catalog.repository.JdbcFlowRepository;
import com.clasificacion.platformapi.catalog.service.CatalogService;
import com.clasificacion.platformapi.tenancy.repository.JdbcOrganizationRepository;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.client.ResourceAccessException;

/**
 * Fase 19: "herramientas sueltas para CONSULTAR, flujos para ACTUAR".
 *
 * Aprovisiona por tenant los flujos de acciones estandar (uno por accion de escritura:
 * Gmail, Slack, Calendar, Drive, Sheets). Los grafos los genera el AI Engine (fuente unica,
 * con la cuenta del tenant ya elegida); aqui se crean o actualizan en el catalogo y se
 * publican. Idempotente: cada flujo se reconoce por el marcador [accion-estandar:...] en su
 * descripcion y no se republica si el grafo publicado ya es igual.
 */
@Service
public class StandardActionsService {
    private static final Set<String> ADMIN_ROLES = Set.of("owner", "admin");

    private final AuthService authService;
    private final JdbcOrganizationRepository organizations;
    private final JdbcFlowRepository flows;
    private final CatalogService catalogService;
    private final AiEngineClient aiEngineClient;
    private final ObjectMapper objectMapper;

    public StandardActionsService(
        AuthService authService,
        JdbcOrganizationRepository organizations,
        JdbcFlowRepository flows,
        CatalogService catalogService,
        AiEngineClient aiEngineClient,
        ObjectMapper objectMapper
    ) {
        this.authService = authService;
        this.organizations = organizations;
        this.flows = flows;
        this.catalogService = catalogService;
        this.aiEngineClient = aiEngineClient;
        this.objectMapper = objectMapper;
    }

    public Object list(String authorization, String orgId, String companyId) {
        AiRequestContext context = context(authorization, orgId, companyId, false);
        Object payload = call(() -> aiEngineClient.internalRequest(context, "GET", "/standard-actions", null));
        List<Map<String, Object>> items = new ArrayList<>();
        List<Flow> existing = flows.listByTenant(orgId, companyId);
        if (payload instanceof Map<?, ?> map && map.get("items") instanceof List<?> list) {
            for (Object raw : list) {
                if (!(raw instanceof Map<?, ?> item)) {
                    continue;
                }
                Map<String, Object> row = new LinkedHashMap<>();
                item.forEach((key, value) -> row.put(String.valueOf(key), value));
                find(existing, String.valueOf(item.get("marker"))).ifPresent(flow -> {
                    row.put("flow_id", flow.flowId());
                    row.put("flow_status", flow.status());
                    row.put("published_version", flow.publishedVersion());
                });
                items.add(row);
            }
        }
        return Map.of("items", items);
    }

    public Object provision(String authorization, Map<String, Object> body) {
        String orgId = text(body, "org_id");
        String companyId = text(body, "company_id");
        AiRequestContext context = context(authorization, orgId, companyId, true);
        Map<String, Object> request = new LinkedHashMap<>();
        request.put("connections", body.getOrDefault("connections", Map.of()));
        if (body.get("actions") instanceof List<?> actions && !actions.isEmpty()) {
            request.put("actions", actions);
        }
        Object payload = call(() -> aiEngineClient.internalRequest(context, "POST", "/standard-actions/graphs", request));
        if (!(payload instanceof Map<?, ?> graphs) || !(graphs.get("items") instanceof List<?> list)) {
            throw new CatalogException(HttpStatus.BAD_GATEWAY, "Respuesta inesperada del AI Engine");
        }
        String userId = authService.me(authorization).user().userId();
        List<Map<String, Object>> results = new ArrayList<>();
        for (Object raw : list) {
            if (!(raw instanceof Map<?, ?> item)) {
                continue;
            }
            String marker = String.valueOf(item.get("marker"));
            String name = String.valueOf(item.get("name"));
            String description = String.valueOf(item.get("description"));
            String graphJson = toJson(item.get("graph"));
            Optional<Flow> current = find(flows.listByTenant(orgId, companyId), marker);
            String outcome;
            String flowId;
            if (current.isEmpty()) {
                Flow created = flows.create(orgId, companyId, name, description, graphJson, "draft");
                flowId = created.flowId();
                outcome = "created";
            } else {
                flowId = current.get().flowId();
                Integer version = flows.latestVersion(flowId);
                String published = version == null ? null : flows.findVersionGraph(flowId, version).orElse(null);
                if ("published".equals(current.get().status()) && sameJson(published, graphJson)) {
                    outcome = "unchanged";
                } else {
                    flows.updateScoped(flowId, orgId, companyId, name, description, graphJson, null);
                    outcome = "updated";
                }
            }
            Map<String, Object> result = new LinkedHashMap<>();
            result.put("action", item.get("action"));
            result.put("tool_name", item.get("tool_name"));
            result.put("flow_id", flowId);
            result.put("name", name);
            result.put("outcome", outcome);
            if (!"unchanged".equals(outcome)) {
                int version = flows.publishScoped(flowId, orgId, companyId, userId);
                result.put("published_version", version);
                result.put("warnings", catalogService.syncFlowTriggers(authorization, flowId, orgId, companyId, version));
            } else {
                result.put("published_version", flows.latestVersion(flowId));
                result.put("warnings", List.of());
            }
            results.add(result);
        }
        Map<String, Object> response = new LinkedHashMap<>();
        response.put("items", results);
        response.put("skipped", graphs.get("skipped"));
        return response;
    }

    private Optional<Flow> find(List<Flow> rows, String marker) {
        return rows.stream()
            .filter(flow -> flow.description() != null && flow.description().contains(marker) && !"archived".equals(flow.status()))
            .findFirst();
    }

    private boolean sameJson(String left, String right) {
        if (left == null || right == null) {
            return false;
        }
        try {
            JsonNode a = objectMapper.readTree(left);
            JsonNode b = objectMapper.readTree(right);
            return a.equals(b);
        } catch (Exception exc) {
            return false;
        }
    }

    private String toJson(Object value) {
        try {
            return objectMapper.writeValueAsString(value);
        } catch (Exception exc) {
            throw new CatalogException(HttpStatus.BAD_GATEWAY, "Grafo de accion estandar invalido");
        }
    }

    private AiRequestContext context(String authorization, String orgId, String companyId, boolean requireAdmin) {
        if (orgId == null || orgId.isBlank() || companyId == null || companyId.isBlank()) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "Faltan org_id y company_id");
        }
        var profile = authService.me(authorization);
        var organization = organizations.findById(orgId)
            .orElseThrow(() -> new CatalogException(HttpStatus.BAD_REQUEST, "org_id invalido"));
        if (!organization.companyId().equals(companyId)) {
            throw new CatalogException(HttpStatus.BAD_REQUEST, "company_id no coincide con org_id");
        }
        var membership = profile.memberships().stream().filter(item -> item.orgId().equals(orgId)).findFirst()
            .orElseThrow(() -> new CatalogException(HttpStatus.FORBIDDEN, "No tienes acceso a ese org_id"));
        if (requireAdmin && (membership.role() == null || !ADMIN_ROLES.contains(membership.role().toLowerCase()))) {
            throw new CatalogException(HttpStatus.FORBIDDEN, "Solo owner o admin del tenant pueden crear acciones estandar");
        }
        return new AiRequestContext(companyId, orgId, profile.user().userId(), UUID.randomUUID().toString());
    }

    private Object call(java.util.function.Supplier<Object> supplier) {
        try {
            return supplier.get();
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

    private static String text(Map<String, Object> body, String key) {
        Object value = body == null ? null : body.get(key);
        return value == null ? null : String.valueOf(value).trim();
    }
}
