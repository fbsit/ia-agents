package com.clasificacion.platformapi.connections;

import com.clasificacion.platformapi.ai.client.AiEngineClient;
import com.clasificacion.platformapi.ai.exception.AiEngineException;
import com.clasificacion.platformapi.ai.service.AiRequestContext;
import com.clasificacion.platformapi.audit.AuditRecord;
import com.clasificacion.platformapi.audit.AuditService;
import com.clasificacion.platformapi.auth.service.AuthService;
import com.clasificacion.platformapi.catalog.domain.Flow;
import com.clasificacion.platformapi.catalog.exception.CatalogException;
import com.clasificacion.platformapi.catalog.repository.JdbcFlowRepository;
import com.clasificacion.platformapi.catalog.service.CatalogService;
import com.clasificacion.platformapi.tenancy.repository.JdbcOrganizationRepository;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.client.ResourceAccessException;

/**
 * Fase 23: flujos de compra propios de cada proveedor de tienda.
 *
 * - provisionForTenant: al crear o activar una tienda cuyo proveedor declara un flujo propio (p. ej. Shopify),
 *   crea y publica ese flujo en el catalogo del tenant UNA vez (idempotente por el marcador [flujo-compra:proveedor]
 *   de la descripcion). Si ya existe (aunque el usuario lo haya editado) no se toca. El grafo lo genera el AI Engine.
 *   Los agentes con esa tienda y sin flujo elegido lo usan automaticamente (lo resuelve el motor).
 * - list: flujos de compra del tenant (catalogo + proveedor, version, tiendas y agentes vinculados que informa el motor).
 */
@Service
public class CommerceWorkflowService {
    private static final String MARKER_PREFIX = "[flujo-compra";

    private final AuthService authService;
    private final JdbcOrganizationRepository organizations;
    private final JdbcFlowRepository flows;
    private final CatalogService catalogService;
    private final AiEngineClient aiEngineClient;
    private final ObjectMapper objectMapper;
    private final AuditService auditService;

    public CommerceWorkflowService(
        AuthService authService,
        JdbcOrganizationRepository organizations,
        JdbcFlowRepository flows,
        CatalogService catalogService,
        AiEngineClient aiEngineClient,
        ObjectMapper objectMapper,
        AuditService auditService
    ) {
        this.authService = authService;
        this.organizations = organizations;
        this.flows = flows;
        this.catalogService = catalogService;
        this.aiEngineClient = aiEngineClient;
        this.objectMapper = objectMapper;
        this.auditService = auditService;
    }

    /** Se llama despues de guardar una tienda. Nunca falla la operacion de la tienda: los errores vuelven como avisos. */
    public Map<String, Object> provisionForTenant(String authorization, String orgId, String companyId) {
        Map<String, Object> response = new LinkedHashMap<>();
        List<Map<String, Object>> results = new ArrayList<>();
        List<String> warnings = new ArrayList<>();
        response.put("items", results);
        response.put("warnings", warnings);
        try {
            AiRequestContext context = context(authorization, orgId, companyId);
            response.put("migrated", migrateLegacy(context, orgId, companyId));
            Object payload = call(() -> aiEngineClient.internalRequest(context, "GET", "/commerce/workflow/provider-graphs", null));
            if (!(payload instanceof Map<?, ?> graphs) || !(graphs.get("items") instanceof List<?> list)) {
                warnings.add("Respuesta inesperada del AI Engine al preparar el flujo de compra");
                return response;
            }
            for (Object raw : list) {
                if (!(raw instanceof Map<?, ?> item)) {
                    continue;
                }
                String marker = String.valueOf(item.get("marker"));
                String name = String.valueOf(item.get("name"));
                Optional<Flow> current = find(flows.listByTenant(orgId, companyId), marker);
                Map<String, Object> result = new LinkedHashMap<>();
                result.put("provider_key", item.get("provider_key"));
                result.put("name", name);
                if (current.isPresent()) {
                    result.put("flow_id", current.get().flowId());
                    result.put("outcome", "existing");
                    result.put("published_version", current.get().publishedVersion());
                    results.add(result);
                    continue;
                }
                Flow created = flows.create(orgId, companyId, name, String.valueOf(item.get("description")), toJson(item.get("graph")), "draft");
                int version = flows.publishScoped(created.flowId(), orgId, companyId, context.userId());
                List<String> syncWarnings = catalogService.syncFlowTriggers(authorization, created.flowId(), orgId, companyId, version);
                result.put("flow_id", created.flowId());
                result.put("outcome", "created");
                result.put("published_version", version);
                result.put("warnings", syncWarnings);
                results.add(result);
                audit(context, created.flowId(), name, version);
            }
        } catch (CatalogException exc) {
            warnings.add("No se pudo preparar el flujo de compra del proveedor: " + exc.getMessage());
        } catch (RuntimeException exc) {
            warnings.add("No se pudo preparar el flujo de compra del proveedor: " + exc.getMessage());
        }
        return response;
    }

    public Object list(String authorization, String orgId, String companyId) {
        AiRequestContext context = context(authorization, orgId, companyId);
        try {
            migrateLegacy(context, orgId, companyId);
        } catch (RuntimeException exc) {
            // la migracion nunca impide listar
        }
        Object payload = call(() -> aiEngineClient.internalRequest(context, "GET", "/commerce/workflows", null));
        Map<String, Map<?, ?>> engine = new LinkedHashMap<>();
        Object labels = Map.of();
        if (payload instanceof Map<?, ?> map) {
            labels = map.get("provider_labels") == null ? Map.of() : map.get("provider_labels");
            if (map.get("items") instanceof List<?> list) {
                for (Object raw : list) {
                    if (raw instanceof Map<?, ?> item) {
                        engine.put(String.valueOf(item.get("flow_id")), item);
                    }
                }
            }
        }
        List<Map<String, Object>> items = new ArrayList<>();
        for (Flow flow : flows.listByTenant(orgId, companyId)) {
            if (flow.description() == null || !flow.description().contains(MARKER_PREFIX) || "archived".equals(flow.status())) {
                continue;
            }
            Map<?, ?> info = engine.getOrDefault(flow.flowId(), Map.of());
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("flow_id", flow.flowId());
            row.put("name", flow.name());
            row.put("status", flow.status());
            row.put("published_version", flow.publishedVersion());
            row.put("provider_key", info.containsKey("provider_key") ? info.get("provider_key") : providerFromMarker(flow.description()));
            row.put("provider_label", info.get("provider_label"));
            row.put("description", flow.description());
            row.put("connections", info.containsKey("connections") ? info.get("connections") : List.of());
            row.put("agents", info.containsKey("agents") ? info.get("agents") : List.of());
            row.put("org_id", orgId);
            row.put("company_id", companyId);
            items.add(row);
        }
        Map<String, Object> response = new LinkedHashMap<>();
        response.put("items", items);
        response.put("provider_labels", labels);
        response.put("brands", payload instanceof Map<?, ?> map2 && map2.get("brands") != null ? map2.get("brands") : Map.of());
        return response;
    }

    /**
     * Fase 25 (idempotente): los flujos genericos heredados "[flujo-compra]" pasan a ser de un proveedor (o quedan
     * "Sin proveedor"). El motor decide el proveedor (agente con tienda / unica tienda del tenant); aqui se renombra el
     * flujo y se cambia el marcador de su descripcion. Solo escribe si algo cambia.
     */
    private List<Map<String, Object>> migrateLegacy(AiRequestContext context, String orgId, String companyId) {
        List<Map<String, Object>> changed = new ArrayList<>();
        Object payload = call(() -> aiEngineClient.internalRequest(context, "POST", "/commerce/workflows/migrate-legacy", Map.of()));
        if (!(payload instanceof Map<?, ?> map) || !(map.get("items") instanceof List<?> list)) {
            return changed;
        }
        List<Flow> rows = flows.listByTenant(orgId, companyId);
        for (Object raw : list) {
            if (!(raw instanceof Map<?, ?> item)) {
                continue;
            }
            String flowId = String.valueOf(item.get("flow_id"));
            String name = String.valueOf(item.get("name"));
            String marker = String.valueOf(item.get("marker"));
            Optional<Flow> flow = rows.stream().filter(row -> row.flowId().equals(flowId)).findFirst();
            if (flow.isEmpty()) {
                continue;
            }
            String description = flow.get().description() == null ? "" : flow.get().description();
            String newDescription = description.contains("[flujo-compra]") && !"[flujo-compra]".equals(marker)
                ? description.replace("[flujo-compra]", marker)
                : description;
            if (name.equals(flow.get().name()) && newDescription.equals(description)) {
                continue;
            }
            flows.updateScoped(flowId, orgId, companyId, name, newDescription, null, null);
            Map<String, Object> result = new LinkedHashMap<>();
            result.put("flow_id", flowId);
            result.put("name", name);
            result.put("provider_key", item.get("provider_key"));
            changed.add(result);
            try {
                auditService.record(new AuditRecord(context.userId(), null, orgId, companyId, "commerce.workflow.migrate", "flow", flowId, 200,
                    "success", null, null, null, "Flujo de compra heredado: " + flow.get().name() + " -> " + name));
            } catch (RuntimeException ignored) {
                // la auditoria nunca rompe la migracion
            }
        }
        return changed;
    }

    private void audit(AiRequestContext context, String flowId, String name, int version) {
        try {
            auditService.record(new AuditRecord(context.userId(), null, context.orgId(), context.companyId(), "commerce.workflow.provision",
                "flow", flowId, 200, "success", null, null, null, "Flujo de compra del proveedor publicado: " + name + " (v" + version + ")"));
        } catch (RuntimeException ignored) {
            // la auditoria nunca rompe el guardado de la tienda
        }
    }

    private static String providerFromMarker(String description) {
        int start = description.indexOf("[flujo-compra:");
        if (start < 0) {
            return null;
        }
        int end = description.indexOf(']', start);
        return end > start ? description.substring(start + "[flujo-compra:".length(), end) : null;
    }

    private Optional<Flow> find(List<Flow> rows, String marker) {
        return rows.stream()
            .filter(flow -> flow.description() != null && flow.description().contains(marker) && !"archived".equals(flow.status()))
            .findFirst();
    }

    private String toJson(Object value) {
        try {
            return objectMapper.writeValueAsString(value);
        } catch (Exception exc) {
            throw new CatalogException(HttpStatus.BAD_GATEWAY, "Grafo del flujo de compra invalido");
        }
    }

    private AiRequestContext context(String authorization, String orgId, String companyId) {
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
        com.clasificacion.platformapi.security.OrgRoleGuard.enforce(membership.role());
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
}
