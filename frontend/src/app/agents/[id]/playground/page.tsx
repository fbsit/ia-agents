"use client";

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { AnswerFeedback } from "@/components/answer-feedback";
import { type FormEvent, type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { AgentDetailHeader, agentDetailStatus } from "@/components/agent-detail-header";
import { agentModuleHref } from "@/components/agent-module-tabs";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { DisplayBlocks } from "@/components/display-blocks";
import { MemoryStrip } from "@/components/memory-strip";
import { type MemoryExtraction, endMemorySession, getSessionExtraction } from "@/lib/memory-api";
import { PendingActionCard, ToolCallsStrip } from "@/components/pending-action-card";
import { resolveAgentAction } from "@/lib/agent-tools-api";
import {
  chatWithAgent,
  getAgentDocuments,
  getTenantLlmSettings,
  listAgents,
  type AgentChatPayload,
  type AgentDocumentPayload,
  type AgentPayload,
  type TenantLlmSettingsPayload,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";

/* ---------- Tipos ---------- */

type ChannelKey = "whatsapp" | "web";

type ChatRow = {
  id: string;
  question: string;
  answer: string;
  route?: string | null;
  modelLabel: string;
  /** Payload crudo tal como lo devolvio la API. */
  payload: AgentChatPayload;
  /** Parametros reales enviados en la peticion. */
  request: { channel: string; channelLabel: string; topK: number; sessionId: string; model: string };
  /** Ida y vuelta medida en el navegador (ms). */
  latencyMs: number;
  askedAt: number;
};

type PendingRow = { question: string; channelLabel: string; startedAt: number };

type PlaygroundModelOption = {
  id: string;
  label: string;
  generationProvider?: "auto" | "openai" | "anthropic";
  generationModel?: string;
  useOpenAiGeneration?: boolean;
};

type InspectorTab = "fuentes" | "traza" | "json";

/* ---------- Constantes ---------- */

const MODEL_OPTIONS: PlaygroundModelOption[] = [
  { id: "auto", label: "Automatico (config del agente)" },
  {
    id: "openai-gpt-4o-mini",
    label: "OpenAI - gpt-4o-mini",
    generationProvider: "openai",
    generationModel: "gpt-4o-mini",
    useOpenAiGeneration: true,
  },
  {
    id: "anthropic-claude-sonnet-4-6",
    label: "Anthropic - claude-sonnet-4-6",
    generationProvider: "anthropic",
    generationModel: "claude-sonnet-4-6",
    useOpenAiGeneration: true,
  },
];

/**
 * Canales que acepta el motor. "widget_public" es el mismo alias que usa el widget web publicado,
 * por lo que la respuesta sigue el contrato del canal web; "whatsapp" aplica el contrato corto.
 */
const CHANNELS: Record<ChannelKey, { label: string; short: string; icon: string; apiValue: string; hint: string }> = {
  whatsapp: {
    label: "WhatsApp Business",
    short: "WhatsApp",
    icon: "pi pi-whatsapp",
    apiValue: "whatsapp",
    hint: "El motor aplica el contrato de respuesta de WhatsApp (más breve, menos líneas).",
  },
  web: {
    label: "Webchat",
    short: "Webchat",
    icon: "pi pi-globe",
    apiValue: "widget_public",
    hint: "Mismo canal que usa el widget web publicado (contrato de respuesta web).",
  },
};

const TOP_K_MIN = 1;
const TOP_K_MAX = 8;
const TOP_K_DEFAULT = 4;

const DOC_STATUS_META: Record<AgentDocumentPayload["status"], { label: string; tone: string }> = {
  indexed: { label: "Indexado", tone: "ok" },
  uploaded: { label: "Pendiente", tone: "warn" },
  failed: { label: "Con error", tone: "danger" },
};

const SECTION_LABELS: Record<string, string> = {
  general: "General",
  facts: "Facts",
  rules: "Rules",
  contracts: "Contracts",
  permissions: "Permissions",
  feedback: "Feedback",
};

const BACKEND_LABELS: Record<string, string> = {
  auto: "Auto",
  tfidf: "TF-IDF",
  dense_openai: "Dense · OpenAI",
  hybrid: "Híbrido",
};

/** Etiqueta compacta del estado para la barra superior (el texto completo queda en el title). */
const STATUS_SHORT: Partial<Record<string, string>> = {
  ok: "Operativo",
  warn: "Pendiente",
  danger: "Con error",
};

/** Campos opcionales que la API puede incluir en el payload aunque el tipo no los declare. */
const EXTRA_ACTION_FIELDS: Array<{ key: string; label: string }> = [
  { key: "redirect_to", label: "Redirección" },
  { key: "workflow_action", label: "Acción de workflow" },
  { key: "cart_action", label: "Acción de carrito" },
  { key: "cart_actions", label: "Acciones de carrito" },
  { key: "products", label: "Productos" },
];

/* ---------- Utilidades ---------- */

function newSessionId(): string {
  const random = Math.random().toString(36).slice(2, 8);
  return `playground-${Date.now().toString(36)}-${random}`;
}

function sectionLabel(section: string | null | undefined): string {
  const key = (section || "").trim().toLowerCase();
  return SECTION_LABELS[key] ?? "General";
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toLocaleString("es-CL", { maximumFractionDigits: 1 })} KB`;
  }
  return `${(bytes / (1024 * 1024)).toLocaleString("es-CL", { maximumFractionDigits: 1 })} MB`;
}

function formatMs(ms: number): string {
  return `${Math.round(ms).toLocaleString("es-CL")} ms`;
}

function formatTime(ts: number): string {
  return new Date(ts).toLocaleTimeString("es-CL", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}

function fileIcon(filename: string): string {
  const ext = filename.split(".").pop()?.toLowerCase() ?? "";
  if (ext === "pdf") return "pi pi-file-pdf";
  if (ext === "docx" || ext === "doc") return "pi pi-file-word";
  if (ext === "csv" || ext === "xlsx") return "pi pi-file-excel";
  if (ext === "json") return "pi pi-code";
  if (ext === "md" || ext === "txt") return "pi pi-file-edit";
  return "pi pi-file";
}

function sourceKey(source: string): string {
  return (source.split("/").pop() ?? source).toLowerCase();
}

function docTitle(filename: string): string {
  return filename.replace(/\.[^.]+$/, "").replace(/[-_]+/g, " ").trim();
}

/** Escenarios sugeridos a partir de los documentos reales del agente (nombres y resúmenes de aprendizaje). */
function buildScenarios(docs: AgentDocumentPayload[]): string[] {
  const out: string[] = [];
  const push = (value: string) => {
    const clean = value.replace(/\s+/g, " ").trim();
    if (clean && !out.some((item) => item.toLowerCase() === clean.toLowerCase())) {
      out.push(clean);
    }
  };
  const usable = docs.filter((doc) => doc.status !== "failed");
  for (const doc of usable) {
    const questions = doc.learning_summary?.match(/¿[^?¿.\n]{6,80}[?.]/g) ?? [];
    for (const question of questions.slice(0, 1)) {
      push(`${question.slice(0, -1)}?`);
    }
  }
  for (const doc of usable.slice(0, 2)) {
    push(`¿Qué información clave contiene «${docTitle(doc.filename)}»?`);
  }
  push("¿Qué puedes hacer?");
  push("¿Sobre qué temas puedes responder?");
  return out.slice(0, 4);
}

function hasValue(value: unknown): boolean {
  if (value === null || value === undefined || value === "") {
    return false;
  }
  if (Array.isArray(value)) {
    return value.length > 0;
  }
  return true;
}

function renderValue(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  return JSON.stringify(value);
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error ? exc.message : fallback;
}

/* ---------- Pagina ---------- */

export default function AgentPlaygroundPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const searchParams = useSearchParams();
  const companyId = searchParams.get("company_id") ?? undefined;
  const orgId = searchParams.get("org_id") ?? undefined;

  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<ChatRow[]>([]);
  const [pending, setPending] = useState<PendingRow | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [selectedModelId, setSelectedModelId] = useState("auto");
  const [tenantLlmSettings, setTenantLlmSettings] = useState<TenantLlmSettingsPayload | null>(null);
  const [channel, setChannel] = useState<ChannelKey>("web");
  const [topK, setTopK] = useState(TOP_K_DEFAULT);
  /** Se asigna al primer envío y se reutiliza hasta "Limpiar sesión". */
  const [sessionId, setSessionId] = useState<string | null>(null);
  // Fase 18: acciones de escritura ya confirmadas o canceladas en esta sesion.
  const [resolvedActions, setResolvedActions] = useState<Record<string, "confirm" | "cancel">>({});
  // Fase 21: memorias nuevas extraidas (en segundo plano) de cada turno.
  const [memoryNews, setMemoryNews] = useState<Record<string, MemoryExtraction>>({});
  const [agents, setAgents] = useState<AgentPayload[] | null>(null);
  const [documents, setDocuments] = useState<AgentDocumentPayload[] | null>(null);
  const [selectedRowId, setSelectedRowId] = useState<string | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("fuentes");
  const [copied, setCopied] = useState<{ key: string; ok: boolean } | null>(null);

  const logRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const selectedModel = useMemo(
    () => MODEL_OPTIONS.find((item) => item.id === selectedModelId) ?? MODEL_OPTIONS[0],
    [selectedModelId]
  );

  useEffect(() => {
    const loadSettings = async () => {
      const session = readSession();
      if (!session || !companyId) {
        return;
      }
      try {
        const payload = await getTenantLlmSettings(session.accessToken, { companyId, orgId });
        setTenantLlmSettings(payload);
      } catch {
        setTenantLlmSettings(null);
      }
    };

    void loadSettings();
  }, [companyId, orgId]);

  // Agentes del mismo contexto (selector) y documentos del agente (fuentes y escenarios).
  useEffect(() => {
    let cancelled = false;
    const loadContext = async () => {
      const session = readSession();
      if (!session) {
        return;
      }
      const [agentsRes, docsRes] = await Promise.allSettled([
        listAgents(session.accessToken, { companyId, orgId }),
        getAgentDocuments(session.accessToken, params.id, { companyId, orgId }),
      ]);
      if (cancelled) {
        return;
      }
      setAgents(agentsRes.status === "fulfilled" ? agentsRes.value : []);
      setDocuments(docsRes.status === "fulfilled" ? docsRes.value : []);
    };
    void loadContext();
    return () => {
      cancelled = true;
    };
  }, [params.id, companyId, orgId]);

  useEffect(() => {
    const node = logRef.current;
    if (node) {
      node.scrollTop = node.scrollHeight;
    }
  }, [history.length, pending]);

  useEffect(
    () => () => {
      if (copyTimer.current) {
        clearTimeout(copyTimer.current);
      }
    },
    []
  );

  const agent = useMemo(() => agents?.find((item) => item.agent_id === params.id) ?? null, [agents, params.id]);
  const status = agentDetailStatus(agent);
  const docsByName = useMemo(() => {
    const map = new Map<string, AgentDocumentPayload>();
    for (const doc of documents ?? []) {
      map.set(doc.filename.toLowerCase(), doc);
    }
    return map;
  }, [documents]);
  const scenarios = useMemo(() => (documents ? buildScenarios(documents) : []), [documents]);

  const selectedRow = useMemo(
    () => history.find((row) => row.id === selectedRowId) ?? history[history.length - 1] ?? null,
    [history, selectedRowId]
  );
  const lastRow = history[history.length - 1] ?? null;
  const avgLatency = history.length > 0 ? history.reduce((acc, row) => acc + row.latencyMs, 0) / history.length : 0;
  const maxLatency = history.reduce((acc, row) => Math.max(acc, row.latencyMs), 0);
  const knowledgeHref = agentModuleHref(params.id, "knowledge", { companyId: companyId ?? agent?.company_id, orgId });

  const canAsk = useMemo(() => question.trim().length > 0 && !loading, [question, loading]);

  /* Fase 18: confirmar / cancelar una accion de escritura del agente. */
  const resolvePending = async (row: ChatRow, decision: "confirm" | "cancel", edits: Record<string, string> | undefined) => {
    const session = readSession();
    const action = row.payload.pending_action;
    if (!session || !action) {
      return;
    }
    const startedAt = performance.now();
    const askedAt = Date.now();
    const payload = await resolveAgentAction(session.accessToken, params.id, action.action_id, decision, { companyId: companyId ?? row.payload.company_id, orgId }, {
      sessionId: row.request.sessionId,
      args: edits,
    });
    setResolvedActions((current) => ({ ...current, [action.action_id]: decision }));
    const id = `action-${askedAt}`;
    setHistory((prev) => [
      ...prev,
      {
        id,
        question: decision === "confirm" ? `Confirmar: ${action.tool_label ?? action.tool}` : `Cancelar: ${action.tool_label ?? action.tool}`,
        answer: payload.answer,
        route: payload.route,
        modelLabel: row.modelLabel,
        payload,
        request: row.request,
        latencyMs: performance.now() - startedAt,
        askedAt,
      },
    ]);
    setSelectedRowId(id);
  };

  const sendMessage = async (override?: string) => {
    const clean = (override ?? question).trim();
    if (!clean) {
      return;
    }

    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }

    setLoading(true);
    setError("");

    if (selectedModel.generationProvider === "openai" && !tenantLlmSettings?.has_openai_api_key) {
      setError("No hay API key de OpenAI guardada para este tenant. Cargala en Configuracion.");
      setLoading(false);
      return;
    }

    if (selectedModel.generationProvider === "anthropic" && !tenantLlmSettings?.has_anthropic_api_key) {
      setError("No hay API key de Anthropic guardada para este tenant. Cargala en Configuracion.");
      setLoading(false);
      return;
    }

    // Fase 20: el campo se limpia al enviar; si la consulta falla se restaura para reintentar.
    // Los envios desde tarjetas (Leer, Marcar leido, Ver mas) no tocan lo que el usuario este escribiendo.
    const fromComposer = override === undefined;
    if (fromComposer) {
      setQuestion("");
    }
    const restoreInput = () => {
      if (fromComposer) {
        setQuestion((current) => (current.trim() ? current : clean));
      }
    };

    const activeSessionId = sessionId ?? newSessionId();
    if (!sessionId) {
      setSessionId(activeSessionId);
    }
    const channelMeta = CHANNELS[channel];
    const startedAt = performance.now();
    const askedAt = Date.now();
    setPending({ question: clean, channelLabel: channelMeta.short, startedAt: askedAt });

    const pushRow = (payload: AgentChatPayload, modelLabel: string, model: string) => {
      const latencyMs = performance.now() - startedAt;
      const id = `chat-${askedAt}`;
      setHistory((prev) => [
        ...prev,
        {
          id,
          question: clean,
          answer: payload.answer,
          route: payload.route,
          modelLabel,
          payload,
          request: { channel: channelMeta.apiValue, channelLabel: channelMeta.short, topK, sessionId: activeSessionId, model },
          latencyMs,
          askedAt,
        },
      ]);
      setSelectedRowId(id);
      if (payload.memory && payload.memory.mode !== "off") {
        // La extraccion corre despues de responder: se consulta un par de veces.
        [2500, 6000].forEach((delay) =>
          window.setTimeout(() => {
            void getSessionExtraction(session.accessToken, params.id, { companyId, orgId }, activeSessionId)
              .then((result) => {
                if (result.at && result.at * 1000 >= askedAt - 2000) {
                  setMemoryNews((current) => ({ ...current, [id]: result }));
                }
              })
              .catch(() => undefined);
          }, delay)
        );
      }
    };

    console.info("[playground] send:start", {
      model: selectedModel.label,
      provider: selectedModel.generationProvider ?? "agent-default",
      generationModel: selectedModel.generationModel ?? "agent-default",
      channel: channelMeta.apiValue,
      topK,
    });
    try {
      const payload = await chatWithAgent(session.accessToken, params.id, {
        message: clean,
        sessionId: activeSessionId,
        companyId,
        orgId,
        generationProvider: selectedModel.generationProvider,
        generationModel: selectedModel.generationModel,
        useOpenAiGeneration: selectedModel.useOpenAiGeneration,
        channel: channelMeta.apiValue,
        topK,
      });
      pushRow(payload, selectedModel.label, selectedModel.generationModel ?? "config del agente");
      console.info("[playground] send:ok", {
        route: payload.route,
        answerChars: payload.answer.length,
      });
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "No se pudo consultar al agente";
      console.error("[playground] send:error", { message });
      const normalized = message.toLowerCase();

      if (normalized.includes("internal server error") && selectedModel.id !== "auto") {
        try {
          console.warn("[playground] send:retry-auto", {
            fromModel: selectedModel.label,
          });
          const fallbackPayload = await chatWithAgent(session.accessToken, params.id, {
            message: clean,
            sessionId: activeSessionId,
            companyId,
            orgId,
            channel: channelMeta.apiValue,
            topK,
          });

          pushRow(fallbackPayload, `${selectedModel.label} -> Automatico`, "config del agente (fallback)");
          setError("El modelo seleccionado fallo; se uso fallback automatico del agente.");
          return;
        } catch (retryExc) {
          const retryMessage = retryExc instanceof Error ? retryExc.message : "No se pudo consultar al agente";
          console.error("[playground] send:retry-auto:error", { retryMessage });
          if (isAuthSessionError(retryMessage)) {
            clearSession();
            window.location.assign("/");
            return;
          }
          restoreInput();
          setError(retryMessage);
          return;
        }
      }

      if (isAuthSessionError(message)) {
        clearSession();
        window.location.assign("/");
        return;
      }
      restoreInput();
      setError(message);
    } finally {
      setPending(null);
      setLoading(false);
    }
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    await sendMessage();
  };

  const handleComposerKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (canAsk) {
        void sendMessage();
      }
    }
  };

  const handleClearSession = () => {
    const session = readSession();
    if (session && sessionId) {
      // Fase 21: cerrar la sesion borra las memorias de modo sesion y su resumen compacto.
      void endMemorySession(session.accessToken, params.id, { companyId, orgId }, sessionId).catch(() => undefined);
    }
    setMemoryNews({});
    setHistory([]);
    setSelectedRowId(null);
    setError("");
    setSessionId(newSessionId());
    setCopied(null);
  };

  const handleAgentChange = (nextId: string) => {
    if (!nextId || nextId === params.id) {
      return;
    }
    const query = searchParams.toString();
    router.push(`/agents/${encodeURIComponent(nextId)}/playground${query ? `?${query}` : ""}`);
  };

  const applyScenario = (text: string) => {
    setQuestion(text);
    inputRef.current?.focus();
  };

  const copyText = async (key: string, text: string) => {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch (exc) {
      console.warn("[playground] copy:error", { message: errorText(exc, "clipboard no disponible") });
    }
    setCopied({ key, ok });
    if (copyTimer.current) {
      clearTimeout(copyTimer.current);
    }
    copyTimer.current = setTimeout(() => setCopied(null), 2200);
  };

  const transcript = () => {
    const header = [
      `Playground · ${agent?.name ?? params.id}`,
      `Sesión: ${sessionId ?? "—"}`,
      `Exportado: ${new Date().toLocaleString("es-CL")}`,
      "",
    ];
    const body = history.flatMap((row) => [
      `[${formatTime(row.askedAt)}] Usuario (${row.request.channelLabel}): ${row.question}`,
      `[${formatTime(row.askedAt)}] Agente · ${formatMs(row.latencyMs)} · ruta ${row.route ?? "—"} · top_k ${row.request.topK}: ${row.answer}`,
      row.payload.sources?.length ? `  Fuentes: ${row.payload.sources.join(", ")}` : "  Fuentes: ninguna",
      "",
    ]);
    const json = JSON.stringify(
      history.map((row) => ({ question: row.question, request: row.request, latency_ms: Math.round(row.latencyMs), response: row.payload })),
      null,
      2
    );
    return `${[...header, ...body].join("\n")}\n--- JSON ---\n${json}\n`;
  };

  const copyLabel = (key: string, idle: string) => {
    if (copied?.key !== key) {
      return idle;
    }
    return copied.ok ? "Copiado" : "No se pudo copiar";
  };

  const channelMeta = CHANNELS[channel];
  const rawSelected = selectedRow ? (selectedRow.payload as unknown as Record<string, unknown>) : null;
  const extraActions = rawSelected ? EXTRA_ACTION_FIELDS.filter((field) => hasValue(rawSelected[field.key])) : [];

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main">
          <section className="agent-module-surface pg-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} orgId={orgId} active="playground" />

            {/* Barra superior */}
            <section className="ds-panel pg-topbar" aria-label="Controles del playground">
              <div className="pg-topbar-title">
                <h2>Playground interactivo</h2>
                <p className="ds-mono-muted">Consultas reales contra el agente; quedan registradas en Conversaciones.</p>
              </div>
              <div className="pg-agent-picker">
                <label className="pg-select">
                  <i className="pi pi-microchip-ai" aria-hidden="true" />
                  <span className="kb-sr-only">Agente</span>
                  <select
                    id="pg-agent"
                    value={params.id}
                    onChange={(event) => handleAgentChange(event.target.value)}
                    disabled={!agents || agents.length === 0}
                  >
                    {!agents || !agents.some((item) => item.agent_id === params.id) ? (
                      <option value={params.id}>{agents ? `agt_${params.id.slice(0, 6)}` : "Cargando agentes…"}</option>
                    ) : null}
                    {(agents ?? []).map((item) => (
                      <option key={item.agent_id} value={item.agent_id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                  <i className="pi pi-chevron-down pg-select-caret" aria-hidden="true" />
                </label>
                <span className={`ds-status ds-status--${status.tone} pg-status`} title={status.label} aria-label={`Estado: ${status.label}`}>
                  <span className="ds-status-dot" aria-hidden="true" />
                  <span className="pg-status-text">{STATUS_SHORT[status.tone] ?? status.label}</span>
                </span>
              </div>

              <div className="pg-topbar-side">
                <div className="pg-segmented" role="radiogroup" aria-label="Canal simulado">
                  {(Object.keys(CHANNELS) as ChannelKey[]).map((key) => (
                    <button
                      key={key}
                      type="button"
                      role="radio"
                      aria-checked={channel === key}
                      className={channel === key ? "is-active" : undefined}
                      onClick={() => setChannel(key)}
                    >
                      <i className={CHANNELS[key].icon} aria-hidden="true" />
                      <span className="pg-lbl-long">{CHANNELS[key].label}</span>
                      <span className="pg-lbl-short">{CHANNELS[key].short}</span>
                    </button>
                  ))}
                </div>
                <div className="pg-topbar-actions">
                  <button
                    type="button"
                    className="ds-btn ds-btn--outline pg-act"
                    onClick={handleClearSession}
                    disabled={loading}
                    aria-label="Limpiar sesión"
                    title="Limpiar sesión"
                  >
                    <i className="pi pi-refresh" aria-hidden="true" />
                    <span className="pg-act-full">Limpiar sesión</span>
                    <span className="pg-act-short">Limpiar</span>
                  </button>
                  <button
                    type="button"
                    className="ds-btn ds-btn--primary pg-act"
                    onClick={() => void copyText("conv", transcript())}
                    disabled={history.length === 0}
                    aria-label={copyLabel("conv", "Copiar conversación")}
                    title="Copiar conversación: transcripción en texto y detalle en JSON"
                  >
                    <i className={copied?.key === "conv" && copied.ok ? "pi pi-check" : "pi pi-copy"} aria-hidden="true" />
                    <span className="pg-act-full">{copyLabel("conv", "Copiar conversación")}</span>
                    <span className="pg-act-short">{copied?.key === "conv" ? (copied.ok ? "Copiado" : "Error") : "Copiar"}</span>
                  </button>
                </div>
              </div>
            </section>

            <div className="pg-layout">
              {/* Columna izquierda: configuracion */}
              <aside className="ds-panel pg-settings" aria-label="Inferencia y RAG">
                <header className="pg-panel-head">
                  <h2>
                    <i className="pi pi-sliders-h" aria-hidden="true" /> Inferencia y RAG
                  </h2>
                </header>

                <div className="pg-field">
                  <label className="ds-label" htmlFor="pg-model">
                    Modelo de generación
                  </label>
                  <label className="pg-select pg-select--block">
                    <select id="pg-model" value={selectedModelId} onChange={(event) => setSelectedModelId(event.target.value)} aria-label="Modelo de generacion">
                      {MODEL_OPTIONS.map((option) => (
                        <option key={option.id} value={option.id}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                    <i className="pi pi-chevron-down pg-select-caret" aria-hidden="true" />
                  </label>
                  {tenantLlmSettings ? (
                    <div className="pg-keys">
                      <span className={tenantLlmSettings.has_openai_api_key ? "is-on" : undefined}>
                        <span className="pg-dot" aria-hidden="true" /> OpenAI {tenantLlmSettings.has_openai_api_key ? "con key" : "sin key"}
                      </span>
                      <span className={tenantLlmSettings.has_anthropic_api_key ? "is-on" : undefined}>
                        <span className="pg-dot" aria-hidden="true" /> Anthropic {tenantLlmSettings.has_anthropic_api_key ? "con key" : "sin key"}
                      </span>
                    </div>
                  ) : null}
                </div>

                <div className="pg-field pg-box">
                  <span className="ds-label">Canal</span>
                  <strong className="pg-box-value">
                    <i className={channelMeta.icon} aria-hidden="true" /> {channelMeta.label}
                    <code className="pg-code">channel: {channelMeta.apiValue}</code>
                  </strong>
                  <p className="pg-hint">{channelMeta.hint}</p>
                </div>

                <div className="pg-field pg-box">
                  <div className="pg-range-head">
                    <label className="ds-label" htmlFor="pg-topk">
                      Top-K de recuperación
                    </label>
                    <strong className="pg-range-value">{topK}</strong>
                  </div>
                  <input
                    id="pg-topk"
                    type="range"
                    min={TOP_K_MIN}
                    max={TOP_K_MAX}
                    step={1}
                    value={topK}
                    onChange={(event) => setTopK(Number(event.target.value))}
                    className="pg-range"
                    style={{ ["--pg-fill" as string]: `${((topK - TOP_K_MIN) / (TOP_K_MAX - TOP_K_MIN)) * 100}%` }}
                  />
                  <div className="pg-range-scale ds-mono-muted">
                    <span>{TOP_K_MIN}</span>
                    <span>top_k</span>
                    <span>{TOP_K_MAX}</span>
                  </div>
                </div>

                <div className="pg-field">
                  <span className="ds-label">Configuración del agente</span>
                  {agent ? (
                    <dl className="pg-config">
                      <div>
                        <dt>Objetivo</dt>
                        <dd>{agent.objective || "—"}</dd>
                      </div>
                      <div>
                        <dt>Tono</dt>
                        <dd>{agent.tone || "—"}</dd>
                      </div>
                      <div className="pg-config-inline">
                        <dt>RAG</dt>
                        <dd className="ds-mono">{BACKEND_LABELS[agent.rag_backend] ?? agent.rag_backend}</dd>
                      </div>
                      <div className="pg-config-inline">
                        <dt>Modelo</dt>
                        <dd className="ds-mono">
                          {agent.openai_model} <span className="pg-dim">· {agent.generation_provider}</span>
                        </dd>
                      </div>
                    </dl>
                  ) : agents ? (
                    <p className="pg-hint">No se pudo cargar la configuración del agente.</p>
                  ) : (
                    <div className="pg-skel-stack">
                      <span className="ds-skel ds-skel--line" />
                      <span className="ds-skel ds-skel--short" />
                    </div>
                  )}
                  <p className="pg-hint">Solo lectura. Se edita en Setup y configuración.</p>
                </div>

                <div className="pg-field">
                  <span className="ds-label">Escenarios rápidos</span>
                  <div className="pg-scenarios">
                    {documents === null ? (
                      <span className="ds-skel ds-skel--short" />
                    ) : (
                      scenarios.map((item) => (
                        <button key={item} type="button" className="pg-scenario" onClick={() => applyScenario(item)} title="Completar el mensaje">
                          {item}
                        </button>
                      ))
                    )}
                  </div>
                </div>
              </aside>

              {/* Columna central: chat */}
              <section className="ds-panel pg-chat" aria-label="Sesión de prueba">
                <header className="pg-chat-head">
                  <span className="kb-sim-icon" aria-hidden="true">
                    <i className="pi pi-comments" />
                  </span>
                  <div className="pg-chat-head-copy">
                    <h2>Sesión de prueba</h2>
                    <p className="ds-mono-muted">
                      <span className="pg-session-id" title={sessionId ?? undefined}>
                        {sessionId ?? "nueva · se asigna al primer envío"}
                      </span>
                      {" · "}Canal: {channelMeta.short}
                    </p>
                  </div>
                  <span className="ds-tag ds-tag--violet">top_k {topK}</span>
                </header>

                <div className="pg-log" ref={logRef} role="log" aria-live="polite" aria-busy={loading}>
                  {history.length === 0 && !pending ? (
                    <div className="pg-empty">
                      <span className="pg-empty-icon" aria-hidden="true">
                        <i className="pi pi-sparkles" />
                      </span>
                      <h3>Todavía no hay conversación</h3>
                      <p>Escribe una pregunta o elige un escenario rápido. Cada respuesta muestra su latencia medida, la ruta y las fuentes citadas.</p>
                    </div>
                  ) : null}

                  {history.map((row) => {
                    const isSelected = selectedRow?.id === row.id;
                    return (
                      <article key={row.id} className="pg-turn">
                        <div className="pg-msg pg-msg--user">
                          <div className="pg-bubble">
                            <p className="pg-bubble-text">{row.question}</p>
                          </div>
                          <span className="pg-msg-foot ds-mono-muted">
                            Usuario · {row.request.channelLabel} · {formatTime(row.askedAt)}
                          </span>
                        </div>

                        <div className={`pg-msg pg-msg--agent${isSelected ? " is-selected" : ""}`}>
                          <span className="pg-avatar" aria-hidden="true">
                            <i className="pi pi-microchip-ai" />
                          </span>
                          <div className="pg-msg-body">
                            <div className="pg-msg-meta">
                              <strong>{agent?.name ?? "Agente"}</strong>
                              <span className="kb-chip" title="Ida y vuelta medida en el navegador">
                                <strong>{formatMs(row.latencyMs)}</strong>
                              </span>
                              {row.route ? (
                                <span className="kb-chip" title={row.payload.route_reason ?? undefined}>
                                  ruta <strong>{row.route}</strong>
                                </span>
                              ) : null}
                              {row.payload.fallback_applied ? (
                                <span className="kb-chip kb-chip--warn">
                                  <strong>fallback</strong>
                                </span>
                              ) : null}
                              <button
                                type="button"
                                className="pg-inspect"
                                onClick={() => setSelectedRowId(row.id)}
                                aria-pressed={isSelected}
                                title="Ver fuentes, trazabilidad y JSON de esta respuesta"
                              >
                                <i className="pi pi-search" aria-hidden="true" />
                                {isSelected ? "Inspeccionando" : "Inspeccionar"}
                              </button>
                            </div>
                            <div className="pg-bubble">
                              <p className="pg-bubble-text">{row.answer}</p>
                              {row.payload.sources && row.payload.sources.length > 0 ? (
                                <div className="pg-cites" aria-label="Fuentes citadas">
                                  {row.payload.sources.map((source, index) => (
                                    <button
                                      key={`${source}-${index}`}
                                      type="button"
                                      className="pg-cite"
                                      onClick={() => {
                                        setSelectedRowId(row.id);
                                        setInspectorTab("fuentes");
                                      }}
                                      title={`Ver fuente ${source}`}
                                    >
                                      [{index + 1}] {source}
                                    </button>
                                  ))}
                                </div>
                              ) : (
                                <span className="pg-nocite">Sin fuentes citadas</span>
                              )}
                              {row.payload.tool_calls?.length ? <ToolCallsStrip calls={row.payload.tool_calls} /> : null}
                              {row.payload.display_blocks?.length ? (
                                <DisplayBlocks
                                  blocks={row.payload.display_blocks}
                                  onFollowUp={(text, sendNow) => {
                                    if (sendNow) {
                                      if (!loading) {
                                        void sendMessage(text);
                                      }
                                    } else {
                                      setQuestion(text);
                                      window.setTimeout(() => {
                                        const node = inputRef.current;
                                        if (node) {
                                          node.focus();
                                          node.setSelectionRange(node.value.length, node.value.length);
                                        }
                                      }, 0);
                                    }
                                  }}
                                />
                              ) : null}
                              {row.route === "tool_agent" &&
                              !("display_blocks" in row.payload) &&
                              row.payload.tool_calls?.some((call) => call.status === "ok" && call.side_effect !== "write") ? (
                                <p className="pg-tools-hint" role="note">
                                  <i className="pi pi-info-circle" aria-hidden="true" />
                                  La respuesta llegó sin el campo display_blocks: platform-api está corriendo una versión anterior a la fase 19.
                                  Recompila y reinicia platform-api para ver las tarjetas.
                                </p>
                              ) : null}
                              <MemoryStrip memory={row.payload.memory} extraction={memoryNews[row.id]} />
                              {row.payload.pending_action ? (
                                <PendingActionCard
                                  action={row.payload.pending_action}
                                  resolved={resolvedActions[row.payload.pending_action.action_id] ?? null}
                                  onResolve={(decision, edits) => resolvePending(row, decision, edits)}
                                />
                              ) : null}
                              <AnswerFeedback
                                agentId={params.id}
                                companyId={companyId}
                                orgId={orgId}
                                question={row.question}
                                answer={row.answer}
                                sources={row.payload.sources}
                                sessionId={row.request.sessionId}
                                channel={row.request.channel}
                              />
                            </div>
                            <span className="pg-msg-foot ds-mono-muted">
                              {row.modelLabel} · {formatTime(row.askedAt)}
                            </span>
                          </div>
                        </div>
                      </article>
                    );
                  })}

                  {pending ? (
                    <article className="pg-turn">
                      <div className="pg-msg pg-msg--user">
                        <div className="pg-bubble">
                          <p className="pg-bubble-text">{pending.question}</p>
                        </div>
                        <span className="pg-msg-foot ds-mono-muted">
                          Usuario · {pending.channelLabel} · {formatTime(pending.startedAt)}
                        </span>
                      </div>
                      <div className="pg-msg pg-msg--typing">
                        <span className="pg-avatar" aria-hidden="true">
                          <i className="pi pi-microchip-ai" />
                        </span>
                        <div className="pg-typing" role="status">
                          <span />
                          <span />
                          <span />
                          <em>El agente está respondiendo…</em>
                        </div>
                      </div>
                    </article>
                  ) : null}
                </div>

                {error ? (
                  <div className="ds-alert ds-alert--danger pg-error" role="alert">
                    <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                    <div>
                      <strong>No se pudo completar la consulta</strong>
                      <span>{error}</span>
                    </div>
                  </div>
                ) : null}

                <form className="pg-composer" onSubmit={handleSubmit}>
                  <label className="pg-composer-input">
                    <span className="kb-sr-only">Mensaje para el agente</span>
                    <textarea
                      id="playground-question"
                      ref={inputRef}
                      rows={1}
                      value={question}
                      onChange={(event) => setQuestion(event.target.value)}
                      onKeyDown={handleComposerKey}
                      placeholder={`Mensaje vía ${channelMeta.short}…`}
                    />
                  </label>
                  <button type="submit" className="ds-btn ds-btn--primary" disabled={!canAsk}>
                    <i className={loading ? "pi pi-spin pi-spinner" : "pi pi-send"} aria-hidden="true" />
                    {loading ? "Enviando" : "Enviar"}
                  </button>
                </form>
                <p className="pg-composer-hint ds-mono-muted">Enter envía · Shift+Enter agrega una línea</p>
              </section>

              {/* Columna derecha: inspector */}
              <aside className="pg-side" aria-label="Inspector de la respuesta">
                <section className="ds-panel pg-inspector">
                  <div className="pg-tabs" role="tablist" aria-label="Detalle de la respuesta">
                    {(
                      [
                        { key: "fuentes", label: `Fuentes (${selectedRow?.payload.sources?.length ?? 0})` },
                        { key: "traza", label: "Trazabilidad" },
                        { key: "json", label: "JSON" },
                      ] as Array<{ key: InspectorTab; label: string }>
                    ).map((tab) => (
                      <button
                        key={tab.key}
                        type="button"
                        role="tab"
                        id={`pg-tab-${tab.key}`}
                        aria-selected={inspectorTab === tab.key}
                        aria-controls="pg-tabpanel"
                        className={inspectorTab === tab.key ? "is-active" : undefined}
                        onClick={() => setInspectorTab(tab.key)}
                      >
                        {tab.label}
                      </button>
                    ))}
                  </div>

                  <div className="pg-inspector-body" role="tabpanel" id="pg-tabpanel" aria-labelledby={`pg-tab-${inspectorTab}`}>
                    {!selectedRow ? (
                      <div className="am-empty-inline">
                        <i className="pi pi-info-circle" aria-hidden="true" />
                        <span>Envía un mensaje para inspeccionar sus fuentes, trazabilidad y payload.</span>
                      </div>
                    ) : inspectorTab === "fuentes" ? (
                      <>
                        {selectedRow.payload.sources && selectedRow.payload.sources.length > 0 ? (
                          <ul className="pg-sources">
                            {selectedRow.payload.sources.map((source, index) => {
                              const match = docsByName.get(sourceKey(source));
                              return (
                                <li key={`${source}-${index}`} className="kb-source">
                                  <div className="kb-source-head">
                                    <span className="ds-mono kb-text--cyan">[{index + 1}]</span>
                                    {match ? (
                                      <span className={`ds-status ds-status--${DOC_STATUS_META[match.status].tone}`}>
                                        {DOC_STATUS_META[match.status].label}
                                      </span>
                                    ) : null}
                                  </div>
                                  <div className="kb-source-body">
                                    <span className="kb-file-icon kb-file-icon--sm" aria-hidden="true">
                                      <i className={fileIcon(source)} />
                                    </span>
                                    <strong title={source}>{source}</strong>
                                  </div>
                                  <span className="ds-mono-muted">
                                    {match
                                      ? `Módulo ${sectionLabel(match.operational_section)} · ${formatBytes(match.size_bytes)}`
                                      : "No figura en los documentos listados"}
                                  </span>
                                  {match?.learning_summary ? (
                                    <p className="pg-source-summary" title="Resumen de aprendizaje del documento (no es el fragmento recuperado)">
                                      {match.learning_summary}
                                    </p>
                                  ) : null}
                                  <Link href={knowledgeHref} className="am-link pg-source-link">
                                    Ver en Conocimiento <i className="pi pi-external-link" aria-hidden="true" />
                                  </Link>
                                </li>
                              );
                            })}
                          </ul>
                        ) : (
                          <div className="am-empty-inline">
                            <i className="pi pi-info-circle" aria-hidden="true" />
                            <span>Esta respuesta no citó documentos de la base de conocimiento.</span>
                          </div>
                        )}
                        <p className="am-note">
                          <i className="pi pi-info-circle" aria-hidden="true" />
                          La API no expone puntajes de similitud ni fragmentos recuperados; se listan los documentos que el agente reportó como fuente.
                        </p>
                      </>
                    ) : inspectorTab === "traza" ? (
                      <dl className="pg-trace">
                        <div>
                          <dt>Ruta</dt>
                          <dd className="ds-mono">{selectedRow.payload.route ?? "—"}</dd>
                        </div>
                        <div>
                          <dt>Motivo de ruta</dt>
                          <dd className="ds-mono">{selectedRow.payload.route_reason ?? "—"}</dd>
                        </div>
                        <div>
                          <dt>Modo de respuesta</dt>
                          <dd className="ds-mono">{selectedRow.payload.response_mode ?? "—"}</dd>
                        </div>
                        <div>
                          <dt>Fallback</dt>
                          <dd>
                            {typeof selectedRow.payload.fallback_applied === "boolean" ? (
                              <span className={`kb-chip ${selectedRow.payload.fallback_applied ? "kb-chip--warn" : "kb-chip--ok"}`}>
                                <strong>{selectedRow.payload.fallback_applied ? "aplicado" : "no aplicado"}</strong>
                              </span>
                            ) : (
                              "—"
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt>Intención</dt>
                          <dd className="ds-mono">{selectedRow.payload.intent_label ?? "—"}</dd>
                        </div>
                        <div>
                          <dt title="Umbral mínimo configurado para aceptar un fragmento; no es un puntaje del resultado">Umbral configurado</dt>
                          <dd className="ds-mono">
                            {typeof selectedRow.payload.retrieval_min_score === "number" ? selectedRow.payload.retrieval_min_score : "—"}
                          </dd>
                        </div>
                        {extraActions.map((field) => (
                          <div key={field.key}>
                            <dt>{field.label}</dt>
                            <dd className="ds-mono pg-trace-wrap">{renderValue(rawSelected?.[field.key])}</dd>
                          </div>
                        ))}
                        <div className="pg-trace-sep" aria-hidden="true" />
                        <div>
                          <dt>Canal enviado</dt>
                          <dd className="ds-mono">{selectedRow.request.channel}</dd>
                        </div>
                        <div>
                          <dt>top_k enviado</dt>
                          <dd className="ds-mono">{selectedRow.request.topK}</dd>
                        </div>
                        <div>
                          <dt>Modelo</dt>
                          <dd className="ds-mono">{selectedRow.request.model}</dd>
                        </div>
                        <div>
                          <dt>Sesión</dt>
                          <dd className="ds-mono pg-trace-wrap">{selectedRow.payload.session_id || selectedRow.request.sessionId}</dd>
                        </div>
                        {extraActions.length === 0 ? (
                          <p className="pg-hint pg-trace-note">Sin acciones de workflow, carrito o redirección en esta respuesta.</p>
                        ) : null}
                      </dl>
                    ) : (
                      <div className="pg-json">
                        <div className="pg-json-head">
                          <span className="ds-label">Payload de respuesta</span>
                          <button
                            type="button"
                            className="ds-btn ds-btn--outline ds-btn--sm"
                            onClick={() => void copyText("json", JSON.stringify(selectedRow.payload, null, 2))}
                          >
                            <i className={copied?.key === "json" && copied.ok ? "pi pi-check" : "pi pi-copy"} aria-hidden="true" />
                            {copyLabel("json", "Copiar JSON")}
                          </button>
                        </div>
                        <pre>{JSON.stringify(selectedRow.payload, null, 2)}</pre>
                      </div>
                    )}
                  </div>
                </section>

                <section className="ds-panel pg-telemetry" aria-label="Telemetría última interacción">
                  <header className="pg-telemetry-head">
                    <span className="ds-label">Telemetría última interacción</span>
                    {history.length > 1 ? (
                      <div className="pg-lat-bars" role="img" aria-label="Latencia medida por mensaje en esta sesión">
                        {history.slice(-12).map((row) => (
                          <span
                            key={row.id}
                            className={row.id === lastRow?.id ? "is-last" : undefined}
                            style={{ height: `${Math.max(12, (row.latencyMs / (maxLatency || 1)) * 100)}%` }}
                            title={formatMs(row.latencyMs)}
                          />
                        ))}
                      </div>
                    ) : null}
                  </header>
                  <dl>
                    <div>
                      <dt>Latencia</dt>
                      <dd className="pg-tel--cyan">{lastRow ? formatMs(lastRow.latencyMs) : "—"}</dd>
                    </div>
                    <div>
                      <dt>Fuentes</dt>
                      <dd>{lastRow ? lastRow.payload.sources?.length ?? 0 : "—"}</dd>
                    </div>
                    <div>
                      <dt>Mensajes</dt>
                      <dd>{history.length * 2}</dd>
                    </div>
                  </dl>
                  <p className="pg-hint">
                    {history.length > 0
                      ? `Promedio de la sesión: ${formatMs(avgLatency)} en ${history.length} ${history.length === 1 ? "respuesta" : "respuestas"}. `
                      : ""}
                    Latencia medida en el navegador (ida y vuelta).
                  </p>
                </section>
              </aside>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
