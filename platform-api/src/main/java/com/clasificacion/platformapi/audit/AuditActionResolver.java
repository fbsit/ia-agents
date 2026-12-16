package com.clasificacion.platformapi.audit;

import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Traduce metodo + ruta del gateway a una accion de auditoria estable
 * (agent.create, document.upload, flow.publish...) y al recurso afectado.
 */
public final class AuditActionResolver {
    private AuditActionResolver() {
    }

    /**
     * Accion resuelta. resourceGroup indica de que grupo de la ruta sale el id del recurso
     * (0 = sin id en la ruta; se intenta leer de la respuesta con responseIdField).
     */
    public record Resolved(String action, String resourceType, String resourceId, String responseIdField) {
    }

    private record Rule(String method, Pattern pattern, String action, String resourceType, int idGroup, String responseIdField) {
    }

    private static Rule rule(String method, String regex, String action, String resourceType, int idGroup, String responseIdField) {
        return new Rule(method, Pattern.compile("^" + regex + "/?$"), action, resourceType, idGroup, responseIdField);
    }

    private static final String ID = "([^/]+)";

    private static final List<Rule> RULES = List.of(
        rule("POST", "/orgs", "org.create", "organization", 0, "org_id"),
        rule("PUT", "/settings/llm", "settings.llm.update", "settings", 0, null),
        rule("POST", "/agents", "agent.create", "agent", 0, "agent_id"),
        rule("PATCH", "/agents/" + ID, "agent.update", "agent", 1, null),
        rule("DELETE", "/agents/" + ID, "agent.delete", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/versions/" + ID + "/restore", "agent.version.restore", "agent", 1, null),
        rule("POST", "/billing/checkout", "billing.checkout", "billing", 0, null),
        rule("POST", "/billing/cancel", "billing.cancel", "billing", 0, null),
        rule("PUT", "/platform/tenants/" + ID, "platform.tenant.update", "tenant", 1, null),
        rule("POST", "/platform/tenants/" + ID + "/payments", "platform.payment.record", "tenant", 1, null),
        rule("POST", "/agents/" + ID + "/chat", "agent.chat", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/documents", "document.upload", "agent", 1, "document_id"),
        rule("DELETE", "/agents/" + ID + "/documents/" + ID, "document.delete", "document", 2, null),
        rule("POST", "/agents/" + ID + "/index/rebuild", "index.rebuild", "agent", 1, null),
        rule("PUT", "/agents/" + ID + "/channels/whatsapp/config", "channel.whatsapp.update", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/channels/whatsapp/validate", "channel.whatsapp.validate", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/conversations/" + ID + "/reply", "conversation.reply", "conversation", 2, null),
        rule("POST", "/agents/" + ID + "/conversations/" + ID + "/takeover", "conversation.takeover", "conversation", 2, null),
        rule("POST", "/agents/" + ID + "/conversations/" + ID + "/release", "conversation.release", "conversation", 2, null),
        rule("POST", "/agents/" + ID + "/evaluation/dataset", "evaluation.case.create", "agent", 1, "case_id"),
        rule("PUT", "/agents/" + ID + "/evaluation/dataset/" + ID, "evaluation.case.update", "evaluation_case", 2, null),
        rule("DELETE", "/agents/" + ID + "/evaluation/dataset/" + ID, "evaluation.case.delete", "evaluation_case", 2, null),
        rule("POST", "/agents/" + ID + "/evaluation/dataset/generate", "evaluation.dataset.generate", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/evaluation/dataset/sample-conversations", "evaluation.dataset.sample", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/evaluation/runs", "evaluation.run", "agent", 1, "run_id"),
        rule("POST", "/media/transcriptions", "media.transcribe", "media", 0, null),
        rule("POST", "/skills", "skill.create", "skill", 0, "skill_id"),
        rule("PATCH", "/skills/" + ID, "skill.update", "skill", 1, null),
        rule("POST", "/skills/" + ID + "/publish", "skill.publish", "skill", 1, null),
        rule("POST", "/skills/" + ID + "/execute", "skill.execute", "skill", 1, null),
        rule("POST", "/flows", "flow.create", "flow", 0, "flow_id"),
        rule("POST", "/flows/debug", "flow.debug", "flow", 0, null),
        rule("PATCH", "/flows/" + ID, "flow.update", "flow", 1, null),
        rule("POST", "/flows/" + ID + "/publish", "flow.publish", "flow", 1, null),
        rule("POST", "/flows/" + ID + "/execute", "flow.execute", "flow", 1, null),
        rule("POST", "/connections/(gmail|slack)/authorize", "connection.authorize", "connection", 0, null),
        rule("PUT", "/agents/" + ID + "/tools", "agent.tools.update", "agent", 1, null),
        rule("PUT", "/agents/" + ID + "/voice/config", "agent.voice.update", "agent", 1, null),
        // Biblioteca de conocimiento.
        rule("PUT", "/agents/" + ID + "/library/settings", "agent.library.settings.update", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/library/tokens", "agent.library.token.create", "agent", 1, "token_id"),
        rule("POST", "/agents/" + ID + "/library/tokens/" + ID + "/revoke", "agent.library.token.revoke", "library_token", 2, null),
        rule("POST", "/agents/" + ID + "/library/contributions", "agent.library.contribute", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/library/entries/" + ID + "/approve", "agent.library.entry.approve", "library_entry", 2, null),
        rule("POST", "/agents/" + ID + "/library/entries/" + ID + "/update", "agent.library.entry.update", "library_entry", 2, null),
        rule("POST", "/agents/" + ID + "/library/entries/" + ID + "/discard", "agent.library.entry.discard", "library_entry", 2, null),
        // Rutinas programadas.
        rule("POST", "/agents/" + ID + "/routines", "agent.routine.create", "agent", 1, "routine_id"),
        rule("PUT", "/agents/" + ID + "/routines/settings", "agent.routine.settings.update", "agent", 1, null),
        rule("PUT", "/agents/" + ID + "/routines/" + ID, "agent.routine.update", "routine", 2, null),
        rule("DELETE", "/agents/" + ID + "/routines/" + ID, "agent.routine.delete", "routine", 2, null),
        rule("POST", "/agents/" + ID + "/routines/" + ID + "/run", "agent.routine.run", "routine", 2, null),
        rule("POST", "/agents/" + ID + "/routines/proposals/resume", "agent.routine.proposals.resume", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/proposals/" + ID + "/approve", "agent.proposal.approve", "proposal", 2, null),
        rule("POST", "/agents/" + ID + "/proposals/" + ID + "/reject", "agent.proposal.reject", "proposal", 2, null),
        // Tareas largas en segundo plano.
        rule("POST", "/agents/" + ID + "/tasks", "agent.task.create", "agent", 1, "task_id"),
        rule("POST", "/agents/" + ID + "/tasks/" + ID + "/approve", "agent.task.approve", "task", 2, null),
        rule("POST", "/agents/" + ID + "/tasks/" + ID + "/reject", "agent.task.reject", "task", 2, null),
        rule("POST", "/agents/" + ID + "/tasks/" + ID + "/cancel", "agent.task.cancel", "task", 2, null),
        // Fase 24: WhatsApp como conexion del tenant.
        rule("POST", "/connections/whatsapp", "whatsapp.connection.create", "whatsapp_connection", 0, "connection_id"),
        rule("PUT", "/connections/whatsapp/" + ID, "whatsapp.connection.update", "whatsapp_connection", 1, null),
        rule("DELETE", "/connections/whatsapp/" + ID, "whatsapp.connection.delete", "whatsapp_connection", 1, null),
        rule("POST", "/connections/whatsapp/" + ID + "/test", "whatsapp.connection.test", "whatsapp_connection", 1, null),
        rule("POST", "/connections/whatsapp/" + ID + "/send-test", "whatsapp.connection.send_test", "whatsapp_connection", 1, null),
        // Fase 22: tiendas del tenant y comercio del agente.
        rule("POST", "/connections/stores", "connection.store.create", "store_connection", 0, "connection_id"),
        rule("POST", "/connections/stores/migrate-legacy", "connection.store.migrate", "store_connection", 0, null),
        rule("PUT", "/connections/stores/" + ID, "connection.store.update", "store_connection", 1, null),
        rule("DELETE", "/connections/stores/" + ID, "connection.store.delete", "store_connection", 1, null),
        rule("POST", "/connections/stores/" + ID + "/test-tool", "connection.store.test_tool", "store_connection", 1, null),
        rule("PUT", "/agents/" + ID + "/commerce", "agent.commerce.update", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/commerce/simulate", "agent.commerce.simulate", "agent", 1, null),
        // Fase 21: memoria por persona.
        rule("PUT", "/agents/" + ID + "/memory/config", "agent.memory.config.update", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/memory/identity-secret/rotate", "agent.memory.identity_secret.rotate", "agent", 1, null),
        rule("POST", "/agents/" + ID + "/memory/subjects/" + ID + "/(.+)/forget-all", "agent.memory.subject.forget_all", "memory_subject", 3, null),
        rule("POST", "/agents/" + ID + "/memory/items/" + ID + "/forget", "agent.memory.item.forget", "memory_item", 2, null),
        rule("POST", "/agents/" + ID + "/memory/items/" + ID, "agent.memory.item.update", "memory_item", 2, null),
        rule("POST", "/agents/" + ID + "/memory/sessions/" + ID + "/end", "agent.memory.session.end", "conversation", 2, null),
        rule("POST", "/connections/standard-actions", "connection.standard_actions.provision", "flow", 0, null),
        rule("POST", "/agents/" + ID + "/actions/" + ID + "/confirm", "agent.action.confirm", "agent_action", 2, null),
        rule("POST", "/agents/" + ID + "/actions/" + ID + "/cancel", "agent.action.cancel", "agent_action", 2, null),
        rule("PUT", "/connections/apps/(gmail|slack)", "connection.app.update", "connection_app", 1, null),
        rule("DELETE", "/connections/apps/(gmail|slack)", "connection.app.delete", "connection_app", 1, null),
        rule("POST", "/connections/" + ID + "/test", "connection.test", "connection", 1, null),
        rule("DELETE", "/connections/" + ID, "connection.delete", "connection", 1, null)
    );

    public static Resolved resolve(String method, String path) {
        String cleanPath = path == null ? "" : path;
        for (Rule rule : RULES) {
            if (!rule.method().equalsIgnoreCase(method)) {
                continue;
            }
            Matcher matcher = rule.pattern().matcher(cleanPath);
            if (matcher.matches()) {
                String id = rule.idGroup() > 0 && matcher.groupCount() >= rule.idGroup() ? matcher.group(rule.idGroup()) : null;
                return new Resolved(rule.action(), rule.resourceType(), id, rule.responseIdField());
            }
        }
        // Ruta mutante sin regla: se registra igual con una accion generica.
        String generic = method.toLowerCase() + " " + cleanPath.replaceAll("/[0-9a-fA-F-]{16,}", "/{id}");
        return new Resolved(generic.length() > 80 ? generic.substring(0, 80) : generic, null, null, null);
    }

    /** Id del flow / skill en la ruta (para resolver org_id con una consulta barata). */
    public static String[] catalogTarget(String path) {
        Matcher matcher = Pattern.compile("^/(flows|skills)/([^/]+)(/.*)?$").matcher(path == null ? "" : path);
        if (matcher.matches() && !"debug".equals(matcher.group(2))) {
            return new String[] {matcher.group(1), matcher.group(2)};
        }
        return null;
    }
}
