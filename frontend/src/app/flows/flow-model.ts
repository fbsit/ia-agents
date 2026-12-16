/* Modelo del editor de flujos: tipos, catalogo de nodos y utilidades de grafo. */

import type { FlowTraceEntryPayload, SkillPayload } from "@/lib/platform-api";
import { WORKSPACE_BY_TYPE, WORKSPACE_NODES } from "./flow-workspace";

export type FlowNodeType =
  | "trigger.webhook"
  | "trigger.chat"
  | "agent.rag"
  | "skill.http"
  | "skill.prompt"
  | "logic.if"
  | "logic.guardrail"
  | "logic.handoff"
  | "logic.end"
  | "trigger.gmail"
  | "trigger.slack"
  | "gmail.send"
  | "gmail.reply"
  | "gmail.search"
  | "gmail.get"
  | "gmail.label"
  | "slack.post_message"
  | "slack.reply_thread"
  | "slack.list_channels"
  | "slack.get_user"
  | "trigger.agent_tool"
  | "trigger.memory_due"
  | "commerce.stage"
  | "logic.policy"
  | "google.calendar.list_events"
  | "google.calendar.create_event"
  | "google.calendar.update_event"
  | "google.calendar.cancel_event"
  | "google.calendar.find_free_slots"
  | "google.drive.search_files"
  | "google.drive.get_file_text"
  | "google.drive.create_text_file"
  | "google.sheets.read_range"
  | "google.sheets.append_rows"
  | "google.sheets.update_range"
  | "google.sheets.find_rows";

export type FlowNode = {
  id: string;
  type: string;
  name: string;
  position: { x: number; y: number };
  config: Record<string, unknown>;
};

export type FlowEdge = {
  id: string;
  source: string;
  target: string;
  sourceHandle?: "true" | "false";
};

export type FlowGraph = { nodes: FlowNode[]; edges: FlowEdge[] };

export type NodeRunStatus = "ok" | "error" | "skipped" | "blocked" | "running" | "pending";

export type TraceEntry = FlowTraceEntryPayload;

export const GRID = 20;
export const NODE_W = 220;
export const NODE_H = 80;

type NodeMeta = {
  label: string;
  icon: string;
  tone: "cyan" | "violet" | "emerald" | "amber" | "rose";
  category: "trigger" | "agent" | "skill" | "logic" | "gmail" | "slack" | "google";
  summary: string;
};

export const NODE_META = {
  "trigger.webhook": { label: "Webhook entrante", icon: "pi-globe", tone: "cyan", category: "trigger", summary: "Payload JSON de la ejecución" },
  "trigger.chat": { label: "Mensaje de chat", icon: "pi-comments", tone: "cyan", category: "trigger", summary: "input.message · canal" },
  "agent.rag": { label: "Agente RAG", icon: "pi-microchip-ai", tone: "violet", category: "agent", summary: "Respuesta con fuentes del índice" },
  "skill.http": { label: "Skill HTTP", icon: "pi-bolt", tone: "cyan", category: "skill", summary: "Llamada HTTP publicada" },
  "skill.prompt": { label: "Skill prompt", icon: "pi-align-left", tone: "violet", category: "skill", summary: "Plantilla ejecutada por el LLM" },
  "logic.if": { label: "Condición", icon: "pi-directions-alt", tone: "amber", category: "logic", summary: "Ramas verdadero / falso" },
  "logic.guardrail": { label: "Guardrail", icon: "pi-shield", tone: "emerald", category: "logic", summary: "Bloquea respuestas que no cumplen reglas" },
  "logic.handoff": { label: "Derivar a humano", icon: "pi-user", tone: "rose", category: "logic", summary: "Detiene el flujo y escala" },
  "logic.end": { label: "Respuesta final", icon: "pi-flag", tone: "emerald", category: "logic", summary: "Salida de la ejecución" },
  "trigger.gmail": { label: "Correo nuevo (Gmail)", icon: "pi-inbox", tone: "rose", category: "gmail", summary: "Historial incremental · filtro de búsqueda" },
  "trigger.slack": { label: "Evento de Slack", icon: "pi-at", tone: "violet", category: "slack", summary: "Mención, mensaje de canal o directo" },
  "gmail.send": { label: "Enviar correo", icon: "pi-send", tone: "rose", category: "gmail", summary: "Envío o borrador con hilo opcional" },
  "gmail.reply": { label: "Responder correo", icon: "pi-reply", tone: "rose", category: "gmail", summary: "Respuesta en el mismo hilo" },
  "gmail.search": { label: "Buscar correos", icon: "pi-search", tone: "rose", category: "gmail", summary: "Consulta Gmail · hasta 50 resultados" },
  "gmail.get": { label: "Leer correo", icon: "pi-envelope", tone: "rose", category: "gmail", summary: "Cabeceras y cuerpo en texto" },
  "gmail.label": { label: "Etiquetas de correo", icon: "pi-tags", tone: "rose", category: "gmail", summary: "Agregar / quitar etiquetas, marcar leído" },
  "slack.post_message": { label: "Publicar en Slack", icon: "pi-comment", tone: "violet", category: "slack", summary: "Mensaje en canal (bloques opcionales)" },
  "slack.reply_thread": { label: "Responder en hilo", icon: "pi-comments", tone: "violet", category: "slack", summary: "Respuesta en el hilo del evento" },
  "slack.list_channels": { label: "Listar canales", icon: "pi-list", tone: "violet", category: "slack", summary: "Canales visibles para el bot" },
  "slack.get_user": { label: "Leer usuario", icon: "pi-user", tone: "violet", category: "slack", summary: "Perfil del usuario de Slack" },
  "logic.policy": { label: "Validar política", icon: "pi-verified", tone: "emerald", category: "logic", summary: "Requeridos, largo y destinatarios permitidos" },
  "trigger.agent_tool": { label: "Herramienta del agente", icon: "pi-wrench", tone: "amber", category: "trigger", summary: "El agente invoca el flujo con argumentos" },
  "commerce.stage": { label: "Etapa de compra", icon: "pi-shopping-cart", tone: "emerald", category: "logic", summary: "Etapa del checkout conversacional" },
  "trigger.memory_due": { label: "Recordatorio de memoria", icon: "pi-bell", tone: "amber", category: "trigger", summary: "Un evento o pendiente recordado está por vencer" },
  ...(Object.fromEntries(
    WORKSPACE_NODES.map((spec) => [spec.type, { label: spec.label, icon: spec.icon, tone: "emerald", category: "google", summary: spec.summary }]),
  ) as Record<string, NodeMeta>),
} as Record<FlowNodeType, NodeMeta>;

/** Proveedor de conexión que usa un tipo de nodo (null si no usa conexiones). */
export function connectorProvider(type: string): "gmail" | "slack" | null {
  if (type === "trigger.gmail" || type.startsWith("gmail.") || type.startsWith("google.")) {
    return "gmail";
  }
  if (type === "trigger.slack" || type.startsWith("slack.")) {
    return "slack";
  }
  return null;
}

export function isEventTrigger(type: string): boolean {
  return type === "trigger.gmail" || type === "trigger.slack";
}

export const IF_OPERATORS: Array<{ value: string; label: string; unary?: boolean }> = [
  { value: "==", label: "es igual a" },
  { value: "!=", label: "es distinto de" },
  { value: "contains", label: "contiene" },
  { value: ">", label: "mayor que" },
  { value: "<", label: "menor que" },
  { value: "exists", label: "existe / no vacío", unary: true },
  { value: "not_exists", label: "no existe / vacío", unary: true },
];

export const STATUS_LABEL: Record<string, string> = {
  ok: "OK",
  error: "Error",
  skipped: "Omitido",
  blocked: "Bloqueado",
  running: "Ejecutando",
  pending: "Pendiente",
  completed: "Completado",
  failed: "Fallido",
  paused: "En pausa",
  handoff: "Derivado",
};

export function isKnownType(type: string): type is FlowNodeType {
  return type in NODE_META;
}

export function metaFor(type: string): NodeMeta {
  return isKnownType(type)
    ? NODE_META[type]
    : { label: "Tipo no soportado", icon: "pi-question-circle", tone: "rose", category: "logic", summary: type };
}

export function snap(value: number): number {
  return Math.round(value / GRID) * GRID;
}

export function newId(prefix: string): string {
  const random = Math.random().toString(36).slice(2, 8);
  return `${prefix}_${random}`;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

/** Lee graph_json de forma defensiva (flows antiguos pueden traer otro formato). */
export function parseGraph(raw: string | null | undefined): { graph: FlowGraph; warning: string | null } {
  if (!raw || !raw.trim()) {
    return { graph: { nodes: [], edges: [] }, warning: null };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { graph: { nodes: [], edges: [] }, warning: "El graph_json guardado no es JSON válido; se abrió un lienzo vacío." };
  }
  const root = asRecord(parsed);
  if (!root) {
    return { graph: { nodes: [], edges: [] }, warning: "El graph_json guardado no es un objeto." };
  }
  const nodes: FlowNode[] = [];
  const rawNodes = Array.isArray(root.nodes) ? root.nodes : [];
  rawNodes.forEach((item, index) => {
    const node = asRecord(item);
    if (!node) {
      return;
    }
    const id = typeof node.id === "string" && node.id ? node.id : `n_${index + 1}`;
    const position = asRecord(node.position);
    nodes.push({
      id,
      type: typeof node.type === "string" ? node.type : "desconocido",
      name: typeof node.name === "string" && node.name ? node.name : id,
      position: {
        x: typeof position?.x === "number" ? position.x : 80 + index * 260,
        y: typeof position?.y === "number" ? position.y : 120,
      },
      config: asRecord(node.config) ?? {},
    });
  });
  const ids = new Set(nodes.map((node) => node.id));
  const edges: FlowEdge[] = [];
  const rawEdges = Array.isArray(root.edges) ? root.edges : [];
  rawEdges.forEach((item, index) => {
    const edge = asRecord(item);
    if (!edge) {
      return;
    }
    const source = typeof edge.source === "string" ? edge.source : "";
    const target = typeof edge.target === "string" ? edge.target : "";
    if (!ids.has(source) || !ids.has(target)) {
      return;
    }
    const handle = edge.sourceHandle === "true" || edge.sourceHandle === "false" ? edge.sourceHandle : undefined;
    edges.push({ id: typeof edge.id === "string" && edge.id ? edge.id : `e_${index + 1}`, source, target, ...(handle ? { sourceHandle: handle } : {}) });
  });
  const unknown = nodes.filter((node) => !isKnownType(node.type)).length;
  return {
    graph: { nodes, edges },
    warning: unknown > 0 ? `${unknown} nodo(s) tienen un tipo no soportado por el motor.` : null,
  };
}

export function serializeGraph(graph: FlowGraph): string {
  return JSON.stringify({
    nodes: graph.nodes.map((node) => ({
      id: node.id,
      type: node.type,
      name: node.name,
      position: { x: Math.round(node.position.x), y: Math.round(node.position.y) },
      config: node.config,
    })),
    edges: graph.edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      ...(edge.sourceHandle ? { sourceHandle: edge.sourceHandle } : {}),
    })),
  });
}

export function uniqueName(base: string, nodes: FlowNode[], ignoreId?: string): string {
  const taken = new Set(nodes.filter((node) => node.id !== ignoreId).map((node) => node.name));
  if (!taken.has(base)) {
    return base;
  }
  let index = 2;
  while (taken.has(`${base} ${index}`)) {
    index += 1;
  }
  return `${base} ${index}`;
}

/** Puertos (flujo vertical): entrada arriba; salida abajo (la condicion tiene dos: verdadero / falso). */
export function inputPort(node: FlowNode): { x: number; y: number } {
  return { x: node.position.x + NODE_W / 2, y: node.position.y };
}

export function outputPort(node: FlowNode, handle?: string): { x: number; y: number } {
  if (node.type === "logic.if") {
    const ratio = handle === "false" ? 0.75 : 0.25;
    return { x: node.position.x + NODE_W * ratio, y: node.position.y + NODE_H };
  }
  return { x: node.position.x + NODE_W / 2, y: node.position.y + NODE_H };
}

export function hasOutputs(type: string): boolean {
  return type !== "logic.handoff" && type !== "logic.end";
}

export function hasInput(type: string): boolean {
  return !type.startsWith("trigger.");
}

export function edgePath(from: { x: number; y: number }, to: { x: number; y: number }): string {
  const dy = Math.max(40, Math.abs(to.y - from.y) / 2);
  return `M ${from.x} ${from.y} C ${from.x} ${from.y + dy}, ${to.x} ${to.y - dy}, ${to.x} ${to.y}`;
}

/** true si existe camino from -> to (para impedir ciclos al conectar). */
export function reaches(edges: FlowEdge[], from: string, to: string): boolean {
  const stack = [from];
  const seen = new Set<string>();
  while (stack.length > 0) {
    const current = stack.pop() as string;
    if (current === to) {
      return true;
    }
    if (seen.has(current)) {
      continue;
    }
    seen.add(current);
    edges.filter((edge) => edge.source === current).forEach((edge) => stack.push(edge.target));
  }
  return false;
}

export function upstreamNodes(graph: FlowGraph, nodeId: string): FlowNode[] {
  const result: FlowNode[] = [];
  const seen = new Set<string>();
  const stack = graph.edges.filter((edge) => edge.target === nodeId).map((edge) => edge.source);
  while (stack.length > 0) {
    const current = stack.pop() as string;
    if (seen.has(current)) {
      continue;
    }
    seen.add(current);
    const node = graph.nodes.find((item) => item.id === current);
    if (node) {
      result.push(node);
    }
    graph.edges.filter((edge) => edge.target === current).forEach((edge) => stack.push(edge.source));
  }
  return result;
}

/** Al renombrar un nodo se actualizan las referencias $node['Viejo'] en todo el grafo. */
export function renameReferences(graph: FlowGraph, oldName: string, newName: string): FlowGraph {
  if (!oldName || oldName === newName) {
    return graph;
  }
  const escaped = newName.replace(/'/g, "\\'");
  const replaceIn = (value: unknown): unknown => {
    if (typeof value === "string") {
      return value.split(`$node['${oldName}']`).join(`$node['${escaped}']`).split(`$node["${oldName}"]`).join(`$node['${escaped}']`);
    }
    if (Array.isArray(value)) {
      return value.map(replaceIn);
    }
    const record = asRecord(value);
    if (record) {
      return Object.fromEntries(Object.entries(record).map(([key, item]) => [key, replaceIn(item)]));
    }
    return value;
  };
  return { ...graph, nodes: graph.nodes.map((node) => ({ ...node, config: replaceIn(node.config) as Record<string, unknown> })) };
}

/* ---------------- Skills ---------------- */

export type SkillInfo = {
  skill: SkillPayload;
  definition: Record<string, unknown> | null;
  kind: "http" | "prompt" | "other";
  executable: boolean;
  params: Array<{ name: string; type: string; required: boolean; description: string; enumValues: string[] }>;
};

export function skillInfo(skill: SkillPayload): SkillInfo {
  let definition: Record<string, unknown> | null = null;
  try {
    definition = asRecord(JSON.parse(skill.definition_json));
  } catch {
    definition = null;
  }
  const rawType = typeof definition?.type === "string" ? definition.type.toLowerCase() : "http";
  const kind: SkillInfo["kind"] = rawType === "prompt" ? "prompt" : rawType === "http" && typeof definition?.url === "string" ? "http" : rawType === "http" ? "http" : "other";
  const schema = asRecord(definition?.input_schema);
  const properties = asRecord(schema?.properties) ?? {};
  const required = Array.isArray(schema?.required) ? schema.required.map(String) : [];
  const params = Object.entries(properties).map(([name, value]) => {
    const prop = asRecord(value) ?? {};
    return {
      name,
      type: typeof prop.type === "string" ? prop.type : "string",
      required: required.includes(name),
      description: typeof prop.description === "string" ? prop.description : "",
      enumValues: Array.isArray(prop.enum) ? prop.enum.map(String) : [],
    };
  });
  const executable = skill.status === "published" && (kind === "prompt" || (kind === "http" && typeof definition?.url === "string"));
  return { skill, definition, kind, executable, params };
}

/* ---------------- Configuracion por defecto ---------------- */

export function defaultConfig(type: FlowNodeType, preset?: Record<string, unknown>): Record<string, unknown> {
  switch (type) {
    case "trigger.chat":
      return { channel: "web", ...preset };
    case "agent.rag":
      return { agent_id: "", message: "{{ $input.message }}", timeout_ms: 30000, retries: 0, ...preset };
    case "skill.http":
    case "skill.prompt":
      return { skill_id: "", mapping: {}, timeout_ms: 10000, retries: 0, ...preset };
    case "logic.if":
      return { left: "{{ $input.sources }}", op: "exists", right: "", ...preset };
    case "logic.guardrail":
      return {
        text: "{{ $input.answer }}",
        max_length: 1200,
        forbidden_terms: [],
        require_non_empty: true,
        require_sources: false,
        sources: "{{ $input.sources }}",
        ...preset,
      };
    case "logic.handoff":
      return { reason: "Derivado a un agente humano", ...preset };
    case "logic.end":
      return { response: "", ...preset };
    case "trigger.gmail":
      return { connection_id: "", query: "is:unread", labels: ["INBOX"], ...preset };
    case "trigger.slack":
      return { connection_id: "", events: ["app_mention"], channels: [], text_contains: "", ...preset };
    case "gmail.send":
      return { connection_id: "", to: "", cc: "", subject: "", body: "", body_format: "text", reply_to_message_id: "", mode: "send", timeout_ms: 20000, retries: 1, ...preset };
    case "gmail.reply":
      return { connection_id: "", message_id: "{{ $input.message_id }}", body: "", body_format: "text", reply_all: false, mode: "send", timeout_ms: 20000, retries: 1, ...preset };
    case "gmail.search":
      return { connection_id: "", query: "is:unread newer_than:1d", max_results: 10, include_body: false, body_max_chars: 1500, timeout_ms: 30000, retries: 1, ...preset };
    case "gmail.get":
      return { connection_id: "", message_id: "{{ $input.message_id }}", body_max_chars: 8000, timeout_ms: 20000, retries: 1, ...preset };
    case "gmail.label":
      return { connection_id: "", message_id: "{{ $input.message_id }}", add_labels: [], remove_labels: [], mark_as: "read", timeout_ms: 20000, retries: 1, ...preset };
    case "slack.post_message":
      return { connection_id: "", channel: "", text: "", thread_ts: "", blocks: "", timeout_ms: 15000, retries: 1, ...preset };
    case "slack.reply_thread":
      return { connection_id: "", channel: "{{ $input.channel }}", thread_ts: "{{ $input.reply_thread_ts }}", text: "", timeout_ms: 15000, retries: 1, ...preset };
    case "slack.list_channels":
      return { connection_id: "", query: "", timeout_ms: 15000, retries: 0, ...preset };
    case "slack.get_user":
      return { connection_id: "", user_id: "{{ $input.user }}", timeout_ms: 15000, retries: 0, ...preset };
    case "trigger.agent_tool":
      return { tool_name: "", description: "", side_effect: "read", action: "", fields: [], ...preset };
    case "trigger.memory_due":
      return { agent_id: "", lead_minutes: 1440, types: ["evento", "pendiente"], ...preset };
    case "commerce.stage":
      return { stage: "discovery", enabled: true, order: 0, required_slots: [], tool: "", guards: {}, message: "", channel_behavior: {}, default_value: "", ...preset };
    case "logic.policy":
      return { required: [], max_length: 20000, recipient_fields: [], allowed_recipients: [], max_recipients: 10, ...preset };
    default:
      if (WORKSPACE_BY_TYPE[type]) {
        const fields = Object.fromEntries(WORKSPACE_BY_TYPE[type].fields.map((field) => [field.name, field.type === "boolean" ? false : ""]));
        return { connection_id: "", ...fields, timeout_ms: 30000, retries: WORKSPACE_BY_TYPE[type].sideEffect === "read" ? 1 : 0, ...preset };
      }
      return { ...preset };
  }
}

export function prettyJson(value: unknown): string {
  if (value === undefined) {
    return "";
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) {
    return "—";
  }
  if (ms >= 1000) {
    return `${(ms / 1000).toFixed(2)} s`;
  }
  return `${Math.round(ms)} ms`;
}
