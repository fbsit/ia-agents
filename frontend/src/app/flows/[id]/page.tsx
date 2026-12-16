"use client";

import "../flows.css";
import "../flow-integrations.css";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { type CSSProperties, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  type AgentPayload,
  type FlowPayload,
  type RuntimeExecuteResultPayload,
  debugFlow,
  executeFlow,
  listAgents,
  listFlows,
  listOrganizations,
  listSkills,
  publishFlow,
  updateFlow,
} from "@/lib/platform-api";
import { getFlowExecution, listFlowExecutions, type FlowExecutionSummaryPayload } from "@/lib/observability-api";
import { type ConnectionPayload, listConnections, listSlackChannels } from "@/lib/connections-api";
import { readSession } from "@/lib/session";
import { FlowCanvas, type CanvasSelection, type NodeVisualState } from "../flow-canvas";
import { FlowDebugPanel, statusTone } from "../flow-debug";
import { isCommerceGraph } from "../flow-commerce";
import { ProviderBadge } from "@/components/provider-badge";
import { brandStyle, providerBrand, providerFromDescription } from "@/lib/commerce-providers";
import { CommerceSimulator } from "../flow-commerce-sim";
import { FlowInspector } from "../flow-inspector";
import {
  NODE_H,
  NODE_W,
  STATUS_LABEL,
  type FlowGraph,
  type FlowNode,
  type SkillInfo,
  type TraceEntry,
  defaultConfig,
  formatMs,
  connectorProvider,
  metaFor,
  newId,
  parseGraph,
  renameReferences,
  serializeGraph,
  skillInfo,
  snap,
  uniqueName,
} from "../flow-model";
import { FlowPalette, type PaletteItem, paletteItemByKey } from "../flow-palette";
import { FlowTemplatesModal } from "../flow-templates-modal";

type Org = { org_id: string; company_id: string; name: string };

type HistoryItem = {
  id: string;
  at: Date;
  mode: string;
  status: string;
  durationMs: number | null;
  actor: string | null;
  /** Resultado completo (con traza). En filas persistidas se pide al abrirlas. */
  result: RuntimeExecuteResultPayload | null;
};

/** Etiqueta del modo para una ejecucion guardada en el historial persistente. */
function persistedMode(row: FlowExecutionSummaryPayload): string {
  if (row.mode === "trigger") {
    const origin = row.origin ?? "";
    const source = origin.endsWith("slack") ? "Slack" : origin.endsWith("gmail") ? "Gmail" : "por evento";
    return `Disparador ${source} · ${row.version_label}`;
  }
  if (row.mode === "execute") {
    return `Versión publicada ${row.version_label}`;
  }
  return row.stop_after_node_id ? "Depuración parcial (borrador)" : "Ejecutar todo (borrador)";
}

function fromPersisted(row: FlowExecutionSummaryPayload, cached: RuntimeExecuteResultPayload | undefined): HistoryItem {
  return {
    id: row.execution_id,
    at: new Date(row.created_at_ms),
    mode: persistedMode(row),
    status: row.status,
    durationMs: row.duration_ms,
    actor: row.actor_email,
    result: cached ?? null,
  };
}

/* Media query sin setState en efectos. */
function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const media = window.matchMedia(query);
      media.addEventListener("change", onChange);
      return () => media.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    () => false,
  );
}

/* Orden topologico equivalente al del motor (disparadores primero, luego y, x). */
function topoOrder(graph: FlowGraph): string[] {
  const indegree = new Map(graph.nodes.map((node) => [node.id, 0]));
  graph.edges.forEach((edge) => indegree.set(edge.target, (indegree.get(edge.target) ?? 0) + 1));
  const index = new Map(graph.nodes.map((node, i) => [node.id, i]));
  const key = (id: string) => {
    const node = graph.nodes[index.get(id) ?? 0];
    return [node.type.startsWith("trigger.") ? 0 : 1, node.position.y, node.position.x, index.get(id) ?? 0];
  };
  const compare = (a: string, b: string) => {
    const ka = key(a);
    const kb = key(b);
    for (let i = 0; i < ka.length; i += 1) {
      if (ka[i] !== kb[i]) {
        return ka[i] - kb[i];
      }
    }
    return 0;
  };
  const ready = graph.nodes.filter((node) => (indegree.get(node.id) ?? 0) === 0).map((node) => node.id).sort(compare);
  const order: string[] = [];
  while (ready.length > 0) {
    const current = ready.shift() as string;
    order.push(current);
    graph.edges
      .filter((edge) => edge.source === current)
      .forEach((edge) => {
        const next = (indegree.get(edge.target) ?? 0) - 1;
        indegree.set(edge.target, next);
        if (next === 0) {
          ready.push(edge.target);
        }
      });
    ready.sort(compare);
  }
  return order;
}

function pinnedFrom(result: RuntimeExecuteResultPayload | null, only?: Set<string>): Record<string, unknown> {
  const pinned: Record<string, unknown> = {};
  result?.trace?.forEach((entry) => {
    if ((entry.status === "ok" || entry.status === "blocked") && entry.output !== null && entry.output !== undefined) {
      if (!only || only.has(entry.node_id)) {
        pinned[entry.node_id] = entry.output;
      }
    }
  });
  return pinned;
}

/* Forma del evento que entrega cada disparador (valores vacios: la persona los completa). */
const GMAIL_EVENT_SHAPE = { message_id: "", thread_id: "", from: "", to: "", subject: "", snippet: "", body_text: "", date: "", labels: ["INBOX"] };
const MEMORY_DUE_SHAPE = {
  memory: { id: "", type: "evento", topic: "", content: "", value: { date: "", time: "" } },
  subject: { kind: "", subject_id: "", display_name: "", email: "" },
  agent_id: "",
  due_at: "",
  due_label: "",
  lead_minutes: 1440,
};
const SLACK_EVENT_SHAPE = { text: "", user: "", channel: "", ts: "", thread_ts: "", event_type: "app_mention", channel_type: "channel" };

function inputHintFor(graph: FlowGraph): string | null {
  if (graph.nodes.some((node) => node.type === "trigger.agent_tool")) {
    return "Entrada editable con los argumentos que enviará el agente (valores vacíos, no son datos): complétalos para probar la herramienta.";
  }
  if (graph.nodes.some((node) => node.type === "trigger.memory_due")) {
    return "Entrada editable con la forma del recordatorio (valores vacíos, no son datos): en producción la entrega el programador cuando una memoria con fecha está por vencer.";
  }
  if (graph.nodes.some((node) => node.type === "trigger.slack")) {
    return "Entrada editable con la forma del evento de Slack (valores vacíos, no son datos): complétala para simular el evento. En producción la entrega la Events API firmada.";
  }
  if (graph.nodes.some((node) => node.type === "trigger.gmail")) {
    return "Entrada editable con la forma del correo que entrega el disparador de Gmail (valores vacíos, no son datos): complétala para simularlo.";
  }
  return null;
}

function defaultInputFor(graph: FlowGraph): string {
  const tool = graph.nodes.find((node) => node.type === "trigger.agent_tool");
  if (tool) {
    const fields = Array.isArray(tool.config.fields) ? (tool.config.fields as Array<{ name?: string }>) : [];
    return JSON.stringify(Object.fromEntries(fields.filter((item) => item.name).map((item) => [item.name as string, ""])), null, 2);
  }
  if (graph.nodes.some((node) => node.type === "trigger.slack")) {
    return JSON.stringify(SLACK_EVENT_SHAPE, null, 2);
  }
  if (graph.nodes.some((node) => node.type === "trigger.memory_due")) {
    return JSON.stringify(MEMORY_DUE_SHAPE, null, 2);
  }
  if (graph.nodes.some((node) => node.type === "trigger.gmail")) {
    return JSON.stringify(GMAIL_EVENT_SHAPE, null, 2);
  }
  const chat = graph.nodes.find((node) => node.type === "trigger.chat");
  if (chat) {
    return JSON.stringify({ message: "", channel: typeof chat.config.channel === "string" ? chat.config.channel : "web" }, null, 2);
  }
  return "{}";
}

export default function FlowEditorPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const flowId = params.id;
  const isMobile = useMediaQuery("(max-width: 767px)");
  const isDrawer = useMediaQuery("(max-width: 1279px)");
  const readOnly = isMobile;

  const [org, setOrg] = useState<Org | null>(null);
  const [flow, setFlow] = useState<FlowPayload | null>(null);
  const [graph, setGraph] = useState<FlowGraph>({ nodes: [], edges: [] });
  const [savedSnapshot, setSavedSnapshot] = useState("");
  const [agents, setAgents] = useState<AgentPayload[]>([]);
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [connections, setConnections] = useState<ConnectionPayload[]>([]);
  const [connectionsError, setConnectionsError] = useState("");
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const [publishWarnings, setPublishWarnings] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [warning, setWarning] = useState("");
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [selection, setSelection] = useState<CanvasSelection>(null);
  const [fitKey, setFitKey] = useState(0);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const [debugOpen, setDebugOpen] = useState(false);
  const [debugInput, setDebugInput] = useState("{}");
  const [debugInputError, setDebugInputError] = useState<string | null>(null);
  const [debugMode, setDebugMode] = useState<"idle" | "running" | "stepping">("idle");
  const [busy, setBusy] = useState(false);
  const [runningNodes, setRunningNodes] = useState<string[]>([]);
  const [result, setResult] = useState<RuntimeExecuteResultPayload | null>(null);
  const [resultLabel, setResultLabel] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  // "persisted": historial del servidor; "local": fallback de sesion si la API fallo.
  const [historySource, setHistorySource] = useState<"loading" | "persisted" | "local">("loading");
  const [historyError, setHistoryError] = useState("");
  const [historyOpening, setHistoryOpening] = useState<string | null>(null);
  const resultCacheRef = useRef<Map<string, RuntimeExecuteResultPayload>>(new Map());
  const [testingNodeId, setTestingNodeId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const dirty = flow !== null && serializeGraph(graph) !== savedSnapshot;

  /* ---------------- Carga ---------------- */
  useEffect(() => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    const bootstrap = async () => {
      try {
        const orgs = await listOrganizations(session.accessToken);
        const preferred = searchParams.get("org");
        const ordered = [...orgs].sort((a, b) => (a.org_id === preferred ? -1 : b.org_id === preferred ? 1 : 0));
        let found: { org: Org; flow: FlowPayload } | null = null;
        for (const candidate of ordered) {
          const rows = await listFlows(session.accessToken, { orgId: candidate.org_id, companyId: candidate.company_id });
          const match = rows.find((row) => row.flow_id === flowId);
          if (match) {
            found = { org: candidate, flow: match };
            break;
          }
        }
        if (!found) {
          setError("No se encontró el flujo en tus organizaciones.");
          return;
        }
        const [agentRows, skillRows] = await Promise.all([
          listAgents(session.accessToken, { orgId: found.org.org_id, companyId: found.org.company_id }),
          listSkills(session.accessToken, { orgId: found.org.org_id, companyId: found.org.company_id }),
        ]);
        try {
          const page = await listConnections(session.accessToken, { orgId: found.org.org_id, companyId: found.org.company_id });
          setConnections(page.items);
        } catch (exc) {
          setConnectionsError(exc instanceof Error ? exc.message : "sin respuesta");
        }
        const parsed = parseGraph(found.flow.graph_json);
        setOrg(found.org);
        setFlow(found.flow);
        setGraph(parsed.graph);
        setSavedSnapshot(serializeGraph(parsed.graph));
        setWarning(parsed.warning ?? "");
        setAgents(agentRows.filter((agent) => agent.org_id === found.org.org_id || !agent.org_id));
        setSkills(skillRows.map(skillInfo));
        setDebugInput(defaultInputFor(parsed.graph));
        setFitKey((value) => value + 1);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "No se pudo cargar el flujo");
      } finally {
        setLoading(false);
      }
    };
    void bootstrap();
  }, [flowId, router, searchParams]);

  useEffect(() => {
    if (!notice) {
      return undefined;
    }
    const timer = window.setTimeout(() => setNotice(""), 3500);
    return () => window.clearTimeout(timer);
  }, [notice]);

  /* ---------------- Edicion del grafo ---------------- */

  const selectedNode = selection?.kind === "node" ? graph.nodes.find((node) => node.id === selection.id) ?? null : null;
  const selectedEdge = selection?.kind === "edge" ? graph.edges.find((edge) => edge.id === selection.id) ?? null : null;

  const select = useCallback(
    (next: CanvasSelection) => {
      setSelection(next);
      if (next?.kind === "node" && isDrawer) {
        setDrawerOpen(true);
      }
    },
    [isDrawer],
  );

  const addNode = useCallback(
    (item: PaletteItem, position?: { x: number; y: number }) => {
      if (readOnly || item.disabled) {
        return;
      }
      setGraph((current) => {
        const fallback = (() => {
          if (current.nodes.length === 0) {
            return { x: 80, y: 160 };
          }
          const bottom = Math.max(...current.nodes.map((node) => node.position.y));
          const last = current.nodes.find((node) => node.position.y === bottom) as FlowNode;
          return { x: snap(last.position.x), y: snap(bottom + NODE_H + 60) };
        })();
        const node: FlowNode = {
          id: newId("n"),
          type: item.type,
          name: uniqueName(item.preset?.agent_id || item.preset?.skill_id ? item.title : metaFor(item.type).label, current.nodes),
          position: position ?? fallback,
          config: defaultConfig(item.type, item.preset),
        };
        window.setTimeout(() => select({ kind: "node", id: node.id }), 0);
        return { ...current, nodes: [...current.nodes, node] };
      });
    },
    [readOnly, select],
  );

  const deleteSelection = useCallback(
    (target: NonNullable<CanvasSelection>) => {
      if (readOnly) {
        return;
      }
      setGraph((current) =>
        target.kind === "node"
          ? {
              nodes: current.nodes.filter((node) => node.id !== target.id),
              edges: current.edges.filter((edge) => edge.source !== target.id && edge.target !== target.id),
            }
          : { ...current, edges: current.edges.filter((edge) => edge.id !== target.id) },
      );
      setSelection(null);
      setDrawerOpen(false);
    },
    [readOnly],
  );

  const updateNodeConfig = (nodeId: string, config: Record<string, unknown>) => {
    setGraph((current) => ({ ...current, nodes: current.nodes.map((node) => (node.id === nodeId ? { ...node, config } : node)) }));
  };

  const renameNode = (nodeId: string, name: string) => {
    setGraph((current) => {
      const node = current.nodes.find((item) => item.id === nodeId);
      if (!node) {
        return current;
      }
      const unique = uniqueName(name, current.nodes, nodeId);
      const renamed = renameReferences(current, node.name, unique);
      return { ...renamed, nodes: renamed.nodes.map((item) => (item.id === nodeId ? { ...item, name: unique } : item)) };
    });
  };

  const duplicateNode = (nodeId: string) => {
    setGraph((current) => {
      const node = current.nodes.find((item) => item.id === nodeId);
      if (!node) {
        return current;
      }
      const copy: FlowNode = {
        ...node,
        id: newId("n"),
        name: uniqueName(node.name, current.nodes),
        position: { x: node.position.x + NODE_W + 40, y: node.position.y },
        config: JSON.parse(JSON.stringify(node.config)) as Record<string, unknown>,
      };
      window.setTimeout(() => select({ kind: "node", id: copy.id }), 0);
      return { ...current, nodes: [...current.nodes, copy] };
    });
  };

  const describeNode = useCallback(
    (node: FlowNode): string => {
      const config = node.config;
      switch (node.type) {
        case "agent.rag": {
          const agent = agents.find((item) => item.agent_id === config.agent_id);
          return agent ? agent.name : config.agent_id ? "Agente no disponible" : "Sin agente seleccionado";
        }
        case "skill.http":
        case "skill.prompt": {
          const info = skills.find((item) => item.skill.skill_id === config.skill_id);
          if (!info) {
            return config.skill_id ? "Skill no disponible" : "Sin skill seleccionada";
          }
          const method = info.definition && typeof info.definition.method === "string" ? `${info.definition.method.toUpperCase()} · ` : "";
          return `${method}${info.skill.name}`;
        }
        case "logic.if":
          return `${typeof config.left === "string" ? config.left.replace(/\{\{\s*|\s*\}\}/g, "") : ""} ${config.op ?? ""} ${config.op === "exists" || config.op === "not_exists" ? "" : String(config.right ?? "")}`.trim();
        case "logic.guardrail": {
          const rules: string[] = [];
          if (typeof config.max_length === "number" && config.max_length > 0) {
            rules.push(`máx ${config.max_length}`);
          }
          const terms = Array.isArray(config.forbidden_terms) ? config.forbidden_terms.filter((term) => String(term).trim()) : [];
          if (terms.length > 0) {
            rules.push(`${terms.length} términos`);
          }
          if (config.require_sources) {
            rules.push("exige fuentes");
          }
          return rules.length > 0 ? rules.join(" · ") : "Sin reglas";
        }
        case "logic.handoff":
          return typeof config.reason === "string" && config.reason ? config.reason : "Derivar a humano";
        case "trigger.chat":
          return `Canal por defecto: ${typeof config.channel === "string" ? config.channel : "web"}`;
        case "trigger.agent_tool":
          return config.tool_name
            ? `${String(config.tool_name)} · ${config.side_effect === "write" ? `escritura${config.action ? ` · ${String(config.action)}` : ""}` : "lectura"}`
            : "Sin nombre de herramienta";
        case "commerce.stage": {
          const parts = [config.enabled === false ? "apagada" : "activa"];
          if (config.tool) parts.push(String(config.tool));
          if (config.message) parts.push("mensaje propio");
          if (config.stage === "order" && config.channel_behavior && typeof config.channel_behavior === "object") {
            parts.push((config.channel_behavior as Record<string, string>).web === "redirect_checkout_link" ? "web: redirige" : "web: link en el chat");
          }
          return parts.join(" · ");
        }
        case "trigger.memory_due": {
          const lead = Number(config.lead_minutes ?? 1440);
          const label = lead % 1440 === 0 ? `${lead / 1440} día(s) antes` : `${lead} min antes`;
          return `${label} · ${Array.isArray(config.types) ? config.types.join(", ") : "evento, pendiente"}${config.agent_id ? " · un agente" : " · todos los agentes"}`;
        }
        case "logic.policy": {
          const allowed = Array.isArray(config.allowed_recipients) ? config.allowed_recipients.length : 0;
          const required = Array.isArray(config.required) ? config.required.length : 0;
          return `${required} requeridos · ${allowed ? `${allowed} destinos permitidos` : "cualquier destino"}`;
        }
        default: {
          const provider = connectorProvider(node.type);
          if (provider) {
            const connection = connections.find((item) => item.connection_id === config.connection_id);
            const account = connection ? connection.account_label : config.connection_id ? "Conexión no disponible" : "Sin conexión";
            const detail =
              node.type === "trigger.gmail" || node.type === "gmail.search"
                ? String(config.query ?? "")
                : node.type === "trigger.slack"
                  ? (Array.isArray(config.events) ? config.events.join(", ") : "")
                  : node.type === "slack.post_message" || node.type === "slack.reply_thread"
                    ? String(config.channel ?? "")
                    : node.type === "gmail.send"
                      ? String(config.mode === "draft" ? "borrador" : config.to ?? "")
                      : "";
            return detail ? `${account} · ${detail}` : account;
          }
          return metaFor(node.type).summary;
        }
      }
    },
    [agents, skills, connections],
  );

  /* ---------------- Guardar / publicar ---------------- */

  const save = useCallback(async (): Promise<boolean> => {
    const session = readSession();
    if (!session || !org || !flow) {
      return false;
    }
    setSaving(true);
    setError("");
    try {
      const serialized = serializeGraph(graph);
      const updated = await updateFlow(session.accessToken, flow.flow_id, {
        org_id: org.org_id,
        company_id: org.company_id,
        graph_json: serialized,
      });
      setFlow(updated);
      setSavedSnapshot(serialized);
      setNotice("Cambios guardados");
      return true;
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar el flujo");
      return false;
    } finally {
      setSaving(false);
    }
  }, [flow, graph, org]);

  const publish = async () => {
    const session = readSession();
    if (!session || !org || !flow) {
      return;
    }
    setPublishing(true);
    setError("");
    try {
      if (dirty && !(await save())) {
        return;
      }
      const published = await publishFlow(session.accessToken, flow.flow_id, { org_id: org.org_id, company_id: org.company_id });
      setFlow((current) => (current ? { ...current, status: "published", published_version: published.published_version } : current));
      setPublishWarnings(published.warnings ?? []);
      setNotice(`Flujo publicado en versión v${published.published_version}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo publicar el flujo");
    } finally {
      setPublishing(false);
    }
  };

  // Ctrl/Cmd + S guarda.
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (dirty && !readOnly) {
          void save();
        }
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [dirty, readOnly, save]);

  /* ---------------- Ejecucion / depuracion ---------------- */

  const parseInput = (): Record<string, unknown> | null => {
    try {
      const parsed: unknown = JSON.parse(debugInput || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setDebugInputError("La entrada debe ser un objeto JSON");
        return null;
      }
      setDebugInputError(null);
      return parsed as Record<string, unknown>;
    } catch (exc) {
      setDebugInputError(`JSON no válido: ${exc instanceof Error ? exc.message : ""}`);
      return null;
    }
  };

  /* Historial persistente (GET /flows/{id}/executions): sobrevive a recargas y reinicios. */
  const refreshHistory = useCallback(async () => {
    const session = readSession();
    if (!session || !org || !flow) {
      return;
    }
    try {
      const page = await listFlowExecutions(session.accessToken, flow.flow_id, { orgId: org.org_id, companyId: org.company_id }, 30);
      setHistory(page.items.map((row) => fromPersisted(row, resultCacheRef.current.get(row.execution_id))));
      setHistorySource("persisted");
      setHistoryError("");
    } catch (exc) {
      // Fallback: conservar lo ejecutado en esta sesion del navegador.
      setHistorySource("local");
      setHistoryError(exc instanceof Error ? exc.message : "sin respuesta");
    }
  }, [org, flow]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refreshHistory(), 0);
    return () => window.clearTimeout(timer);
  }, [refreshHistory]);

  const pushHistory = (mode: string, payload: RuntimeExecuteResultPayload) => {
    resultCacheRef.current.set(payload.execution_id, payload);
    const local: HistoryItem = {
      id: payload.execution_id,
      at: new Date(),
      mode,
      status: payload.status,
      durationMs: payload.duration_ms ?? null,
      actor: readSession()?.email ?? null,
      result: payload,
    };
    setHistory((current) => [local, ...current.filter((item) => item.id !== local.id)].slice(0, 30));
    void refreshHistory();
  };

  const openHistoryItem = async (item: HistoryItem) => {
    let payload = item.result ?? resultCacheRef.current.get(item.id) ?? null;
    if (!payload) {
      const session = readSession();
      if (!session || !org || !flow) {
        return;
      }
      setHistoryOpening(item.id);
      try {
        const detail = await getFlowExecution(session.accessToken, flow.flow_id, item.id, { orgId: org.org_id, companyId: org.company_id });
        payload = {
          execution_id: detail.execution_id,
          type: "flow",
          id: detail.flow_id,
          version: detail.version,
          status: detail.status,
          output: detail.output ?? {},
          trace: detail.trace as unknown as RuntimeExecuteResultPayload["trace"],
          error: detail.error,
          order: detail.order,
          pending_node_ids: detail.pending_node_ids,
          started_at: detail.started_at,
          duration_ms: detail.duration_ms,
        };
        resultCacheRef.current.set(item.id, payload);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "No se pudo abrir la ejecución");
        return;
      } finally {
        setHistoryOpening(null);
      }
    }
    setResult(payload);
    setResultLabel(`${item.mode} · ${payload.execution_id}`);
    setDebugOpen(true);
    setDebugMode("idle");
    setHistoryOpen(false);
  };

  const runDebug = async (
    options: { stop_after_node_id?: string; pinned_outputs?: Record<string, unknown> },
    running: string[],
  ): Promise<RuntimeExecuteResultPayload | null> => {
    const session = readSession();
    const input = parseInput();
    if (!session || !org || !flow || !input) {
      return null;
    }
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy(true);
    setRunningNodes(running);
    setError("");
    try {
      const payload = await debugFlow(
        session.accessToken,
        {
          org_id: org.org_id,
          company_id: org.company_id,
          flow_id: flow.flow_id,
          graph: JSON.parse(serializeGraph(graph)) as Record<string, unknown>,
          input,
          options,
        },
        controller.signal,
      );
      return payload;
    } catch (exc) {
      if (exc instanceof DOMException && exc.name === "AbortError") {
        setNotice("Depuración detenida");
      } else {
        setError(exc instanceof Error ? exc.message : "No se pudo ejecutar el flujo");
      }
      return null;
    } finally {
      setBusy(false);
      setRunningNodes([]);
      abortRef.current = null;
    }
  };

  const runAll = async () => {
    setDebugMode("running");
    setResult(null);
    const payload = await runDebug({}, graph.nodes.map((node) => node.id));
    setDebugMode("idle");
    if (payload) {
      setResult(payload);
      setResultLabel(`Ejecutar todo · ${payload.execution_id} · ${formatMs(payload.duration_ms)}`);
      pushHistory("Ejecutar todo", payload);
    }
  };

  const stepTo = async (previous: RuntimeExecuteResultPayload | null) => {
    const order = previous?.order?.length ? previous.order : topoOrder(graph);
    const done = new Set(previous?.trace?.map((entry) => entry.node_id) ?? []);
    const next = previous ? previous.pending_node_ids?.[0] : order.find((id) => !done.has(id));
    if (!next) {
      setDebugMode("idle");
      return;
    }
    const payload = await runDebug({ stop_after_node_id: next, pinned_outputs: pinnedFrom(previous) }, [next]);
    if (!payload) {
      return;
    }
    setResult(payload);
    const stepNumber = (payload.trace ?? []).filter((entry) => entry.status !== "skipped").length;
    setResultLabel(`Paso ${stepNumber} de ${order.length} · ${payload.execution_id}`);
    const nextEntry = [...(payload.trace ?? [])].reverse().find((entry) => entry.status !== "skipped" && !entry.pinned);
    if (nextEntry) {
      select({ kind: "node", id: nextEntry.node_id });
    }
    if (payload.status !== "paused") {
      setDebugMode("idle");
      pushHistory("Paso a paso", payload);
    }
  };

  const stepStart = async () => {
    setDebugMode("stepping");
    setResult(null);
    await stepTo(null);
  };

  const stepNext = async () => {
    await stepTo(result);
  };

  const stop = () => {
    abortRef.current?.abort();
    if (debugMode === "stepping" && result) {
      pushHistory("Paso a paso", result);
    }
    setDebugMode("idle");
  };

  const testNode = async (nodeId: string) => {
    setTestingNodeId(nodeId);
    // Reutiliza las salidas reales de la ultima ejecucion solo para los nodos anteriores.
    const upstream = new Set<string>();
    const stack = graph.edges.filter((edge) => edge.target === nodeId).map((edge) => edge.source);
    while (stack.length > 0) {
      const current = stack.pop() as string;
      if (!upstream.has(current)) {
        upstream.add(current);
        graph.edges.filter((edge) => edge.target === current).forEach((edge) => stack.push(edge.source));
      }
    }
    const payload = await runDebug({ stop_after_node_id: nodeId, pinned_outputs: pinnedFrom(result, upstream) }, [nodeId]);
    setTestingNodeId(null);
    if (payload) {
      setResult(payload);
      const entry = payload.trace?.find((item) => item.node_id === nodeId);
      setResultLabel(`Probar nodo · ${entry?.name ?? nodeId} · ${payload.execution_id}`);
      pushHistory("Probar nodo", payload);
      setDebugMode("idle");
    }
  };

  const runPublished = async () => {
    const session = readSession();
    const input = parseInput();
    if (!session || !org || !flow || !input) {
      return;
    }
    setBusy(true);
    setDebugMode("running");
    setRunningNodes(graph.nodes.map((node) => node.id));
    setError("");
    try {
      const payload = await executeFlow(session.accessToken, flow.flow_id, { org_id: org.org_id, company_id: org.company_id, input });
      setResult(payload);
      setResultLabel(`Versión publicada v${payload.version} · ${payload.execution_id}`);
      pushHistory("Versión publicada", payload);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo ejecutar la versión publicada");
    } finally {
      setBusy(false);
      setRunningNodes([]);
      setDebugMode("idle");
    }
  };

  /* ---------------- Estado visual derivado de la traza real ---------------- */

  const entriesById = useMemo(() => {
    const map = new Map<string, TraceEntry>();
    result?.trace?.forEach((entry) => map.set(entry.node_id, entry));
    return map;
  }, [result]);

  const nodeStates = useMemo(() => {
    const states: Record<string, NodeVisualState> = {};
    entriesById.forEach((entry, nodeId) => {
      states[nodeId] = { status: entry.status, durationMs: entry.duration_ms, attempts: entry.attempts, pinned: entry.pinned };
    });
    result?.pending_node_ids?.forEach((nodeId) => {
      states[nodeId] = { status: "pending" };
    });
    runningNodes.forEach((nodeId) => {
      states[nodeId] = { status: "running" };
    });
    return states;
  }, [entriesById, result, runningNodes]);

  const takenEdgeIds = useMemo(() => {
    const taken = new Set<string>();
    graph.edges.forEach((edge) => {
      const source = entriesById.get(edge.source);
      const target = entriesById.get(edge.target);
      if (!source || !target || source.status !== "ok" || target.status === "skipped") {
        return;
      }
      if (edge.sourceHandle && source.branch !== edge.sourceHandle) {
        return;
      }
      taken.add(edge.id);
    });
    return taken;
  }, [entriesById, graph.edges]);

  const cursorNodeId = useMemo(() => {
    if (result?.status !== "paused") {
      return null;
    }
    const last = [...(result.trace ?? [])].reverse().find((entry) => entry.status !== "skipped");
    return last?.node_id ?? null;
  }, [result]);

  const lastOutputs = useMemo(() => {
    const outputs: Record<string, unknown> = {};
    entriesById.forEach((entry, nodeId) => {
      if (entry.output !== null && entry.output !== undefined) {
        outputs[nodeId] = entry.output;
      }
    });
    return outputs;
  }, [entriesById]);

  const handleDropItem = (key: string, position: { x: number; y: number }) => {
    const item = paletteItemByKey(key, agents, skills, connections);
    if (item) {
      addNode(item, position);
    }
  };

  const lastRun = history[0] ?? null;
  const successCount = history.filter((item) => item.status === "completed" || item.status === "handoff").length;
  const nameOf = (nodeId: string) => graph.nodes.find((node) => node.id === nodeId)?.name ?? nodeId;

  const flowStatus = flow
    ? flow.status === "published"
      ? { tone: "ok", label: `Publicado v${flow.published_version ?? "?"}` }
      : flow.status === "archived"
        ? { tone: "muted", label: "Archivado" }
        : { tone: "warn", label: flow.published_version ? `Borrador · última v${flow.published_version}` : "Borrador" }
    : null;

  /* ---------------- Render ---------------- */

  const inspector = selectedNode ? (
    <FlowInspector
      key={selectedNode.id}
      node={selectedNode}
      graph={graph}
      agents={agents}
      skills={skills}
      connections={connections}
      orgId={org?.org_id ?? null}
      loadSlackChannels={(connectionId) => {
        const session = readSession();
        if (!session || !org) {
          return Promise.reject(new Error("Sin sesión"));
        }
        return listSlackChannels(session.accessToken, connectionId, { orgId: org.org_id, companyId: org.company_id });
      }}
      lastEntry={entriesById.get(selectedNode.id) ?? null}
      lastOutputs={lastOutputs}
      readOnly={readOnly}
      testing={testingNodeId === selectedNode.id}
      saving={saving}
      dirty={dirty}
      onConfigChange={(config) => updateNodeConfig(selectedNode.id, config)}
      onRename={(name) => renameNode(selectedNode.id, name)}
      onDelete={() => deleteSelection({ kind: "node", id: selectedNode.id })}
      onDuplicate={() => duplicateNode(selectedNode.id)}
      onTest={() => void testNode(selectedNode.id)}
      onSave={() => void save()}
      onClose={isDrawer ? () => setDrawerOpen(false) : undefined}
    />
  ) : (
    <div className="fl-inspector fl-inspector--empty" data-testid="flow-inspector">
      <header className="fl-insp-head">
        <span className="fl-insp-icon fl-insp-icon--cyan" aria-hidden="true">
          <i className={`pi ${selectedEdge ? "pi-arrow-right" : "pi-sliders-h"}`} />
        </span>
        <div className="fl-insp-title">
          <h2>{selectedEdge ? "Conexión" : "Inspector del nodo"}</h2>
          <p className="ds-mono-muted">{selectedEdge ? selectedEdge.id : "Sin selección"}</p>
        </div>
        {isDrawer ? (
          <button type="button" className="fl-icon-btn fl-drawer-close" onClick={() => setDrawerOpen(false)} aria-label="Cerrar inspector">
            <i className="pi pi-times" aria-hidden="true" />
          </button>
        ) : null}
      </header>
      <div className="fl-insp-body">
        {selectedEdge ? (
          <section className="fl-insp-section">
            <p className="fl-hint">
              {nameOf(selectedEdge.source)}
              {selectedEdge.sourceHandle ? ` (${selectedEdge.sourceHandle === "true" ? "Verdadero" : "Falso"})` : ""} → {nameOf(selectedEdge.target)}
            </p>
            {!readOnly ? (
              <button type="button" className="ds-btn ds-btn--outline fl-btn" onClick={() => deleteSelection({ kind: "edge", id: selectedEdge.id })}>
                <i className="pi pi-trash" aria-hidden="true" /> Eliminar conexión
              </button>
            ) : null}
          </section>
        ) : (
          <section className="fl-insp-section">
            <p className="fl-hint">Selecciona un nodo del lienzo para editar su configuración, mapear variables y ver la salida real de su última ejecución.</p>
            <ul className="fl-shortcuts">
              <li>
                <kbd>Arrastrar fondo</kbd> mover el lienzo
              </li>
              <li>
                <kbd>Rueda</kbd> zoom
              </li>
              <li>
                <kbd>Puerto inferior → nodo</kbd> conectar
              </li>
              <li>
                <kbd>Supr</kbd> eliminar selección
              </li>
              <li>
                <kbd>Ctrl + S</kbd> guardar
              </li>
            </ul>
          </section>
        )}
      </div>
      {!readOnly ? (
        <footer className="fl-insp-foot">
          <button type="button" className="ds-btn ds-btn--primary fl-btn" onClick={() => void save()} disabled={saving || !dirty}>
            <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" />
            {dirty ? "Guardar cambios" : "Sin cambios por guardar"}
          </button>
        </footer>
      ) : null}
    </div>
  );

  // Fase 25: flujo de compra -> proveedor por el marcador de la descripcion ([flujo-compra:shopify]).
  const commerceProviderKey = providerFromDescription(flow?.description);
  const commerceBrand = commerceProviderKey !== null ? providerBrand(commerceProviderKey) : null;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page ds-grid-surface fl-page" aria-busy={loading}>
          <section className={`ds-panel ds-toolbar-12 fl-toolbar${commerceBrand ? " fl-toolbar--provider" : ""}`} aria-label="Barra del editor de flujos"
            style={commerceBrand ? (brandStyle(commerceBrand) as CSSProperties) : undefined}>
            <div className="fl-toolbar-title ds-toolbar-start">
              <Link href="/flows" className="fl-icon-btn" aria-label="Volver a flujos">
                <i className="pi pi-arrow-left" aria-hidden="true" />
              </Link>
              <div className="fl-title-copy">
                <div className="fl-title-meta">
                  <p className="ds-kicker">
                    <span className="ds-kicker-dot" aria-hidden="true" /> Flows · {org?.name ?? "…"}
                  </p>
                  {flowStatus ? (
                    <span className={`ds-status ds-status--${flowStatus.tone}`}>
                      <span className="ds-status-dot" aria-hidden="true" />
                      {flowStatus.label}
                    </span>
                  ) : null}
                  {dirty ? <span className="fl-dirty">Cambios sin guardar</span> : null}
                  {commerceBrand ? <ProviderBadge brand={commerceBrand} size="sm" warning={commerceBrand.key ? undefined : "Asigna una tienda"} /> : null}
                </div>
                <h1 title={flow?.name}>{flow?.name ?? (loading ? "Cargando flujo…" : "Flujo")}</h1>
              </div>
            </div>
            <div className="fl-stats" aria-label="Estadísticas del flujo">
              <span className="fl-stat">
                <span className="ds-label">Nodos</span>
                <strong className="ds-mono">{graph.nodes.length}</strong>
              </span>
              {lastRun ? (
                <span className="fl-stat">
                  <span className="ds-label">Latencia</span>
                  <strong className="ds-mono fl-stat--cyan">{formatMs(lastRun.durationMs)}</strong>
                </span>
              ) : null}
              {history.length > 0 ? (
                <span
                  className="fl-stat"
                  title={
                    historySource === "persisted"
                      ? "Tasa de éxito de las últimas ejecuciones guardadas: completadas o derivadas sobre el total"
                      : "Tasa de éxito de esta sesión: ejecuciones completadas o derivadas sobre el total"
                  }
                >
                  <span className="ds-label">Éxito</span>
                  <strong className="ds-mono">
                    {Math.round((successCount / history.length) * 100)}% <small>de {history.length}</small>
                  </strong>
                </span>
              ) : null}
            </div>
            <div className="fl-toolbar-actions ds-toolbar-end">
              <div className="fl-history-wrap">
                <button type="button" className="ds-btn ds-btn--outline fl-btn" onClick={() => setHistoryOpen((open) => !open)} aria-expanded={historyOpen}>
                  <i className="pi pi-history" aria-hidden="true" />
                  Historial
                  {history.length > 0 ? <span className="fl-count">{history.length}</span> : null}
                </button>
                {historyOpen ? (
                  <div className="fl-history" role="dialog" aria-label="Historial de ejecuciones">
                    <header>
                      <span className="ds-label">
                        {historySource === "local" ? "Ejecuciones de esta sesión" : "Historial de ejecuciones"}
                      </span>
                      <button type="button" className="fl-icon-btn fl-icon-btn--sm" onClick={() => setHistoryOpen(false)} aria-label="Cerrar historial">
                        <i className="pi pi-times" aria-hidden="true" />
                      </button>
                    </header>
                    {historySource === "local" ? (
                      <p className="fl-hint fl-hint--warn">
                        No se pudo leer el historial guardado ({historyError}). Se muestran solo las ejecuciones de esta sesión.
                      </p>
                    ) : null}
                    {history.length === 0 ? (
                      <p className="fl-hint">
                        {historySource === "loading"
                          ? "Cargando historial…"
                          : "Aún no hay ejecuciones de este flujo. Cada ejecución o depuración queda guardada aquí."}
                      </p>
                    ) : (
                      <ul>
                        {history.map((item) => (
                          <li key={`${item.id}-${item.at.getTime()}`}>
                            <button
                              type="button"
                              className="fl-history-row"
                              disabled={historyOpening === item.id}
                              onClick={() => void openHistoryItem(item)}
                            >
                              <span className={`fl-hist-dot fl-hist-dot--${statusTone(item.status)}`} aria-hidden="true" />
                              <span className="fl-hist-main">
                                <strong>{item.mode}</strong>
                                <span className="ds-mono">
                                  {item.at.toLocaleString("es-CL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })} ·{" "}
                                  {item.actor ?? "--"}
                                </span>
                                <span className="ds-mono">{item.id}</span>
                              </span>
                              <span className="fl-hist-meta ds-mono">
                                {historyOpening === item.id ? <i className="pi pi-spin pi-spinner" aria-hidden="true" /> : STATUS_LABEL[item.status] ?? item.status}
                                <br />
                                {formatMs(item.durationMs)}
                              </span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                ) : null}
              </div>
              <button type="button" className="ds-btn ds-btn--outline fl-btn" onClick={() => setTemplatesOpen(true)} disabled={!org || readOnly}>
                <i className="pi pi-clone" aria-hidden="true" />
                Plantillas
              </button>
              <button
                type="button"
                className="ds-btn ds-btn--secondary fl-btn"
                onClick={() => {
                  setDebugOpen((open) => !open);
                  setFitKey((value) => value + 1);
                }} disabled={!flow || readOnly} aria-pressed={debugOpen}>
                <i className="pi pi-wrench" aria-hidden="true" />
                Depurar flujo
              </button>
              <button type="button" className="ds-btn ds-btn--primary fl-btn" onClick={() => void publish()} disabled={!flow || publishing || readOnly}>
                <i className={publishing ? "pi pi-spin pi-spinner" : "pi pi-bolt"} aria-hidden="true" />
                Publicar cambios
              </button>
            </div>
          </section>

          {error ? (
            <div className="ds-alert ds-alert--danger" role="alert">
              <i className="pi pi-exclamation-triangle" aria-hidden="true" />
              <div>
                <strong>Error en el editor</strong>
                <p>{error}</p>
              </div>
            </div>
          ) : null}
          {warning ? (
            <div className="ds-alert fl-alert--warn" role="status">
              <i className="pi pi-info-circle" aria-hidden="true" />
              <div>
                <p>{warning}</p>
              </div>
            </div>
          ) : null}
          {publishWarnings.length > 0 ? (
            <div className="ds-alert fl-alert--warn" role="status" data-testid="publish-warnings">
              <i className="pi pi-exclamation-circle" aria-hidden="true" />
              <div>
                <strong>Disparadores pendientes</strong>
                <ul className="fi-warnings">
                  {publishWarnings.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            </div>
          ) : null}
          {connectionsError ? (
            <div className="ds-alert fl-alert--warn" role="status">
              <i className="pi pi-info-circle" aria-hidden="true" />
              <div>
                <p>No se pudieron cargar las conexiones de Gmail/Slack ({connectionsError}); sus nodos quedan deshabilitados.</p>
              </div>
            </div>
          ) : null}
          {isMobile ? (
            <div className="ds-alert fl-alert--warn" role="status">
              <i className="pi pi-desktop" aria-hidden="true" />
              <div>
                <strong>Solo lectura en móvil</strong>
                <p>Para editar, conectar nodos y depurar abre el editor en una pantalla de al menos 768 px.</p>
              </div>
            </div>
          ) : null}
          {notice ? (
            <div className="fl-toast" role="status">
              <i className="pi pi-check-circle" aria-hidden="true" />
              {notice}
            </div>
          ) : null}

          <div className={`ds-grid-12 fl-layout${debugOpen ? " has-debug" : ""}`}>
            {!isMobile ? (
              <aside className="ds-col-3 ds-col-md-3 ds-panel fl-col fl-col--palette" aria-label="Paleta de nodos">
                <FlowPalette agents={agents} skills={skills} connections={connections} orgId={org?.org_id ?? null} readOnly={readOnly} onAdd={(item) => addNode(item)} />
              </aside>
            ) : null}

            <section className="ds-col-6 ds-col-md-5 fl-col fl-col--canvas" aria-label="Lienzo">
              {loading ? (
                <div className="fl-canvas fl-canvas--loading">
                  <span className="ds-skel ds-skel--title" />
                </div>
              ) : (
                <FlowCanvas
                  graph={graph}
                  onGraphChange={setGraph}
                  selection={selection}
                  onSelect={select}
                  onDelete={deleteSelection}
                  onDropItem={handleDropItem}
                  describeNode={describeNode}
                  nodeStates={nodeStates}
                  takenEdgeIds={takenEdgeIds}
                  cursorNodeId={cursorNodeId}
                  readOnly={readOnly}
                  fitKey={fitKey}
                  onNotice={setNotice}
                  providerColor={commerceBrand?.color ?? null}
                />
              )}
              {debugOpen && !readOnly && isCommerceGraph(graph) ? (
                <CommerceSimulator
                  agents={agents}
                  orgId={org?.org_id ?? null}
                  companyId={org?.company_id ?? null}
                  onSelectNode={(nodeId) => select({ kind: "node", id: nodeId })}
                  onClose={() => {
                    setDebugOpen(false);
                    setFitKey((value) => value + 1);
                  }}
                />
              ) : debugOpen && !readOnly ? (
                <FlowDebugPanel
                  inputText={debugInput}
                  onInputChange={setDebugInput}
                  inputError={debugInputError}
                  inputHint={inputHintFor(graph)}
                  mode={debugMode}
                  busy={busy}
                  result={result}
                  resultLabel={resultLabel}
                  canStepNext={result?.status === "paused"}
                  published={flow?.status === "published"}
                  onRunAll={() => void runAll()}
                  onStepStart={() => void stepStart()}
                  onStepNext={() => void stepNext()}
                  onStop={stop}
                  onRunPublished={() => void runPublished()}
                  onSelectNode={(nodeId) => select({ kind: "node", id: nodeId })}
                  nameOf={nameOf}
                  onClose={() => {
                    setDebugOpen(false);
                    setFitKey((value) => value + 1);
                  }}
                />
              ) : null}
            </section>

            <aside
              className={`ds-col-3 ds-panel fl-col fl-col--inspector${isDrawer ? " is-drawer" : ""}${isDrawer && drawerOpen ? " is-open" : ""}`}
              aria-label="Inspector del nodo"
            >
              {inspector}
            </aside>
            {isDrawer && drawerOpen ? <button type="button" className="fl-scrim" aria-label="Cerrar inspector" onClick={() => setDrawerOpen(false)} /> : null}
          </div>
          {templatesOpen ? <FlowTemplatesModal org={org} onClose={() => setTemplatesOpen(false)} /> : null}
        </main>
      </div>
    </div>
  );
}
