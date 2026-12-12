"use client";

import { ConversationSummaryPanel } from "@/components/conversation-summary-panel";
import { useParams, useSearchParams } from "next/navigation";
import { type FormEvent, type KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  buildConversationMessagesStreamUrl,
  buildConversationsStreamUrl,
  getConversationMessages,
  listConversations,
  releaseConversation,
  sendHumanReply,
  takeoverConversation,
  type ConversationMessagePayload,
  type ConversationSummaryPayload,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";
import { useWhatsAppBinding } from "@/components/use-whatsapp-binding";
import { useVoiceChannelEnabled } from "@/components/use-voice-channel";
import { agentModuleHref } from "@/components/agent-module-tabs";

type StatusTone = "ok" | "warn" | "danger" | "muted";

// Valores reales de `status` que devuelve el motor (chat_audit):
// open -> responde la IA; needs_human -> el agente derivo (workflow human_handoff);
// human_active -> una persona tomo la conversacion (/takeover); closed -> cerrada.
const STATUS_META: Record<string, { label: string; filterLabel: string; tone: StatusTone; icon: string }> = {
  needs_human: { label: "Necesita humano", filterLabel: "Requiere intervención", tone: "danger", icon: "pi pi-exclamation-triangle" },
  human_active: { label: "Control humano", filterLabel: "Control humano", tone: "warn", icon: "pi pi-user" },
  open: { label: "IA autónoma", filterLabel: "IA autónoma", tone: "ok", icon: "pi pi-microchip-ai" },
  closed: { label: "Cerrada", filterLabel: "Cerradas", tone: "muted", icon: "pi pi-lock" },
};

const STATUS_ORDER = ["needs_human", "human_active", "open", "closed"];

function statusMeta(status: string) {
  return STATUS_META[status] ?? { label: status, filterLabel: status, tone: "muted" as const, icon: "pi pi-circle" };
}

type ChannelTabKey = "all" | "web" | "whatsapp" | "voice" | "telegram" | "test";

const CHANNEL_TABS: { key: ChannelTabKey; label: string; icon: string }[] = [
  { key: "all", label: "Todas", icon: "pi pi-inbox" },
  { key: "web", label: "Web", icon: "pi pi-globe" },
  { key: "whatsapp", label: "WhatsApp", icon: "pi pi-whatsapp" },
  { key: "voice", label: "Voz", icon: "pi pi-microphone" },
  { key: "telegram", label: "Telegram", icon: "pi pi-telegram" },
  { key: "test", label: "Pruebas", icon: "pi pi-code" },
];

const CHANNEL_LABELS: Record<string, string> = {
  widget_public: "Web",
  web: "Web",
  whatsapp: "WhatsApp",
  voice: "Voz",
  internal: "Pruebas",
  api: "Pruebas",
};

// "widget_public" es el snippet propio de este AI Engine (/public/widget/chat);
// "web" es el que manda la integracion de ClubHx (backend-clubhx) para el
// widget embebido en el storefront (emporiosura.cl y otros tenants de ClubHx).
// Ambos son "el chat de la pagina web", solo cambia quien lo llama.
function channelTab(channel: string): ChannelTabKey {
  if (channel === "widget_public" || channel === "web") return "web";
  if (channel === "whatsapp") return "whatsapp";
  if (channel === "voice") return "voice";
  return "test";
}

function channelLabel(channel: string): string {
  return CHANNEL_LABELS[channel] ?? "Pruebas";
}

function channelIcon(channel: string): string {
  return CHANNEL_TABS.find((tab) => tab.key === channelTab(channel))?.icon ?? "pi pi-comments";
}

function formatTimestamp(value: string): string {
  try {
    return new Date(value).toLocaleString("es-CL", { dateStyle: "short", timeStyle: "medium" });
  } catch {
    return value;
  }
}

function formatClock(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "--:--:--";
  }
  return date.toLocaleTimeString("es-CL", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

function formatDateTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  const day = date.toLocaleDateString("es-CL", { day: "2-digit", month: "2-digit", year: "2-digit" });
  return `${day} ${formatClock(value)}`;
}

function formatRelative(value: string, now: number): string {
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) {
    return "";
  }
  const seconds = Math.max(0, Math.round((now - time) / 1000));
  if (seconds < 60) return "ahora";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `hace ${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `hace ${hours} h`;
  const days = Math.round(hours / 24);
  if (days < 7) return `hace ${days} d`;
  return new Date(value).toLocaleDateString("es-CL", { day: "2-digit", month: "short" });
}

function isIdLike(value: string): boolean {
  return /^[0-9a-f-]{16,}$/i.test(value) || (value.length > 22 && !/\s/.test(value));
}

function shortId(value: string): string {
  return value.length > 20 ? `${value.slice(0, 8)}…${value.slice(-4)}` : value;
}

type Contact = { value: string; kind: string } | null;

function contactOf(row: ConversationSummaryPayload): Contact {
  if (row.authenticated_user_id) return { value: row.authenticated_user_id, kind: "Usuario autenticado" };
  if (row.external_user_id) return { value: row.external_user_id, kind: "ID externo" };
  if (row.visitor_id) return { value: row.visitor_id, kind: "Visitante" };
  return null;
}

function contactDisplay(contact: Contact): { text: string; mono: boolean } {
  if (!contact) return { text: "Contacto sin identificar", mono: false };
  if (isIdLike(contact.value)) return { text: shortId(contact.value), mono: true };
  return { text: contact.value, mono: false };
}

function initials(contact: Contact): string | null {
  if (!contact || isIdLike(contact.value) || !/[a-záéíóúñ]/i.test(contact.value)) return null;
  const parts = contact.value.trim().split(/\s+/);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || null;
}

const ROLE_META: Record<string, { label: string; tag: string; variant: "user" | "agent" | "human" }> = {
  user: { label: "Cliente", tag: "USR", variant: "user" },
  assistant: { label: "Agente IA", tag: "IA", variant: "agent" },
  human_agent: { label: "Operador humano", tag: "HUM", variant: "human" },
};

function roleMeta(role: string) {
  return ROLE_META[role] ?? { label: role, tag: "SYS", variant: "agent" as const };
}

type StatusEvent = { at: string; from: string; to: string };

const SKELETON_CARDS = [0, 1, 2, 3];

export default function AgentConversationsPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const companyId = searchParams.get("company_id") ?? undefined;
  const whatsAppBinding = useWhatsAppBinding(params.id, companyId);
  const voiceEnabled = useVoiceChannelEnabled(params.id, companyId);

  const [conversations, setConversations] = useState<ConversationSummaryPayload[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ConversationMessagePayload[]>([]);
  const [replyText, setReplyText] = useState("");
  const [error, setError] = useState("");
  const [loadingList, setLoadingList] = useState(false);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [sending, setSending] = useState(false);
  const [togglingTakeover, setTogglingTakeover] = useState(false);
  const [activeTab, setActiveTab] = useState<ChannelTabKey>("all");
  const [statusFilter, setStatusFilter] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [seenMap, setSeenMap] = useState<Record<string, number>>({});
  const [lastSync, setLastSync] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [copied, setCopied] = useState(false);
  const [statusEvents, setStatusEvents] = useState<Record<string, StatusEvent[]>>({});

  const logRef = useRef<HTMLDivElement | null>(null);
  const prevStatusRef = useRef<Record<string, string>>({});
  const seenStorageKey = `conv_seen:${params.id}`;

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(seenStorageKey);
      setSeenMap(raw ? JSON.parse(raw) : {});
    } catch {
      setSeenMap({});
    }
  }, [seenStorageKey]);

  const markSeen = useCallback(
    (sessionId: string, messageCount: number) => {
      setSeenMap((prev) => {
        if ((prev[sessionId] ?? 0) >= messageCount) {
          return prev;
        }
        const next = { ...prev, [sessionId]: messageCount };
        try {
          window.localStorage.setItem(seenStorageKey, JSON.stringify(next));
        } catch {
          // localStorage no disponible (modo privado, etc.): el badge se recalcula igual en memoria
        }
        return next;
      });
    },
    [seenStorageKey]
  );

  const handleAuthError = useCallback((message: string): boolean => {
    if (isAuthSessionError(message)) {
      clearSession();
      window.location.assign("/");
      return true;
    }
    return false;
  }, []);

  const applyConversations = useCallback((rows: ConversationSummaryPayload[]) => {
    setConversations(rows);
    setLastSync(new Date().toISOString());
    setNow(Date.now());
  }, []);

  const loadConversations = useCallback(async () => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }
    try {
      const rows = await listConversations(session.accessToken, params.id, { companyId, limit: 100 });
      applyConversations(rows);
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "No se pudieron cargar las conversaciones";
      if (!handleAuthError(message)) {
        setError(message);
      }
    }
  }, [params.id, companyId, handleAuthError, applyConversations]);

  const loadMessages = useCallback(
    async (sessionId: string) => {
      const session = readSession();
      if (!session) {
        window.location.assign("/");
        return;
      }
      try {
        const rows = await getConversationMessages(session.accessToken, params.id, sessionId, { companyId });
        setMessages(rows);
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudieron cargar los mensajes";
        if (!handleAuthError(message)) {
          setError(message);
        }
      }
    },
    [params.id, companyId, handleAuthError]
  );

  useEffect(() => {
    setLoadingList(true);
    void loadConversations().finally(() => setLoadingList(false));

    const session = readSession();
    if (!session) {
      return;
    }
    const url = buildConversationsStreamUrl(session.accessToken, params.id, { companyId, limit: 100 });
    const source = new EventSource(url);
    source.addEventListener("update", (event) => {
      try {
        applyConversations(JSON.parse((event as MessageEvent<string>).data) as ConversationSummaryPayload[]);
      } catch {
        // payload malformado: se ignora, el proximo evento trae el estado correcto
      }
    });
    return () => source.close();
  }, [loadConversations, applyConversations, params.id, companyId]);

  useEffect(() => {
    if (!selectedSessionId) {
      setMessages([]);
      return;
    }
    setLoadingMessages(true);
    void loadMessages(selectedSessionId).finally(() => setLoadingMessages(false));

    const session = readSession();
    if (!session) {
      return;
    }
    const url = buildConversationMessagesStreamUrl(session.accessToken, params.id, selectedSessionId, { companyId });
    const source = new EventSource(url);
    source.addEventListener("update", (event) => {
      try {
        setMessages(JSON.parse((event as MessageEvent<string>).data) as ConversationMessagePayload[]);
      } catch {
        // payload malformado: se ignora, el proximo evento trae el estado correcto
      }
    });
    return () => source.close();
  }, [selectedSessionId, loadMessages, params.id, companyId]);

  // Auto-scroll al ultimo mensaje dentro del timeline (sin mover la pagina).
  useEffect(() => {
    const log = logRef.current;
    if (log) {
      log.scrollTo({ top: log.scrollHeight, behavior: "smooth" });
    }
  }, [messages]);

  // Mientras una conversacion esta seleccionada, cualquier actualizacion en vivo de la
  // lista (via SSE) la marca como vista al toque: el operador ya la esta mirando.
  useEffect(() => {
    if (!selectedSessionId) {
      return;
    }
    const row = conversations.find((item) => item.session_id === selectedSessionId);
    if (row) {
      markSeen(row.session_id, row.message_count);
    }
  }, [conversations, selectedSessionId, markSeen]);

  // Cambios de estado observados en vivo (lista inicial + SSE). El historial de mensajes
  // no trae la hora de la toma/devolucion, asi que se registra la hora en que esta consola la vio.
  useEffect(() => {
    const detected: { sessionId: string; event: StatusEvent }[] = [];
    const at = new Date().toISOString();
    for (const row of conversations) {
      const prev = prevStatusRef.current[row.session_id];
      if (prev && prev !== row.status) {
        detected.push({ sessionId: row.session_id, event: { at, from: prev, to: row.status } });
      }
      prevStatusRef.current[row.session_id] = row.status;
    }
    if (detected.length > 0) {
      setStatusEvents((prev) => {
        const next = { ...prev };
        for (const item of detected) {
          next[item.sessionId] = [...(next[item.sessionId] ?? []), item.event];
        }
        return next;
      });
    }
  }, [conversations]);

  const selectedConversation = conversations.find((row) => row.session_id === selectedSessionId) ?? null;
  // Fase 21: enlace desde Memoria (?session=...) abre esa conversacion.
  const wantedSession = searchParams.get("session");
  useEffect(() => {
    if (wantedSession && !selectedSessionId && conversations.some((row) => row.session_id === wantedSession)) {
      const timer = window.setTimeout(() => setSelectedSessionId(wantedSession), 0);
      return () => window.clearTimeout(timer);
    }
  }, [wantedSession, selectedSessionId, conversations]);

  const isUnseen = useCallback(
    (row: ConversationSummaryPayload) => (seenMap[row.session_id] ?? 0) < row.message_count,
    [seenMap]
  );

  const unseenCountByTab = useMemo(() => {
    const counts: Record<ChannelTabKey, number> = { all: 0, web: 0, whatsapp: 0, voice: 0, telegram: 0, test: 0 };
    for (const row of conversations) {
      if (!isUnseen(row)) {
        continue;
      }
      counts.all += 1;
      counts[channelTab(row.channel)] += 1;
    }
    return counts;
  }, [conversations, isUnseen]);

  const totalByTab = useMemo(() => {
    const counts: Record<ChannelTabKey, number> = { all: conversations.length, web: 0, whatsapp: 0, voice: 0, telegram: 0, test: 0 };
    for (const row of conversations) {
      counts[channelTab(row.channel)] += 1;
    }
    return counts;
  }, [conversations]);

  // Fase 25: la pestana WhatsApp se muestra siempre que el agente atienda un numero (aunque aun no haya conversaciones).
  const visibleTabs = CHANNEL_TABS.filter(
    (tab) => tab.key === "all" || totalByTab[tab.key] > 0 || tab.key === activeTab || (tab.key === "whatsapp" && whatsAppBinding !== null) || (tab.key === "voice" && voiceEnabled),
  );

  const channelRows = conversations.filter((row) => activeTab === "all" || channelTab(row.channel) === activeTab);

  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const row of channelRows) {
      counts[row.status] = (counts[row.status] ?? 0) + 1;
    }
    return counts;
  }, [channelRows]);

  const statusChips = [
    ...STATUS_ORDER.filter((key) => key !== "closed" || (statusCounts.closed ?? 0) > 0),
    ...Object.keys(statusCounts).filter((key) => !STATUS_ORDER.includes(key)),
  ];

  const query = search.trim().toLowerCase();
  const filteredConversations = channelRows.filter((row) => {
    if (statusFilter && row.status !== statusFilter) {
      return false;
    }
    if (!query) {
      return true;
    }
    return [row.session_id, row.external_user_id, row.visitor_id, row.authenticated_user_id, row.last_message_preview]
      .filter(Boolean)
      .some((value) => String(value).toLowerCase().includes(query));
  });

  const hasFilters = activeTab !== "all" || statusFilter !== null || query.length > 0;

  const handleSelect = (sessionId: string) => {
    setSelectedSessionId(sessionId);
    setError("");
    setCopied(false);
  };

  const clearFilters = () => {
    setActiveTab("all");
    setStatusFilter(null);
    setSearch("");
  };

  const handleSendReply = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = replyText.trim();
    if (!text || !selectedSessionId) {
      return;
    }
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }
    setSending(true);
    setError("");
    try {
      const result = await sendHumanReply(session.accessToken, params.id, selectedSessionId, {
        message: text,
        companyId,
      });
      setReplyText("");
      await loadMessages(selectedSessionId);
      await loadConversations();
      if (result.channel !== "whatsapp") {
        setError('Se guardo la respuesta, pero este canal no permite entregarla en vivo (solo WhatsApp por ahora).');
      } else if (!result.delivered) {
        setError("Se guardo la respuesta pero no se pudo entregar por WhatsApp. Revisa la configuracion del canal.");
      }
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "No se pudo enviar la respuesta";
      if (!handleAuthError(message)) {
        setError(message);
      }
    } finally {
      setSending(false);
    }
  };

  const handleComposerKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  };

  const handleTakeover = async () => {
    if (!selectedSessionId) {
      return;
    }
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }
    setTogglingTakeover(true);
    setError("");
    try {
      await takeoverConversation(session.accessToken, params.id, selectedSessionId, { companyId });
      await loadConversations();
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "No se pudo tomar la conversacion";
      if (!handleAuthError(message)) {
        setError(message);
      }
    } finally {
      setTogglingTakeover(false);
    }
  };

  const handleRelease = async () => {
    if (!selectedSessionId) {
      return;
    }
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }
    setTogglingTakeover(true);
    setError("");
    try {
      await releaseConversation(session.accessToken, params.id, selectedSessionId, { companyId });
      await loadConversations();
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "No se pudo devolver la conversacion al bot";
      if (!handleAuthError(message)) {
        setError(message);
      }
    } finally {
      setTogglingTakeover(false);
    }
  };

  const handleCopySession = async () => {
    if (!selectedSessionId) {
      return;
    }
    try {
      await navigator.clipboard.writeText(selectedSessionId);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  const needsHumanCount = conversations.filter((row) => row.status === "needs_human").length;

  // ---------- Derivados de la conversacion seleccionada (solo datos reales) ----------
  const roleCounts = useMemo(() => {
    const counts = { user: 0, assistant: 0, human_agent: 0, other: 0 };
    for (const msg of messages) {
      if (msg.role === "user" || msg.role === "assistant" || msg.role === "human_agent") {
        counts[msg.role] += 1;
      } else {
        counts.other += 1;
      }
    }
    return counts;
  }, [messages]);

  const intentStats = useMemo(() => {
    const agentMessages = messages.filter((msg) => msg.role === "assistant");
    const counts = new Map<string, number>();
    let unlabeled = 0;
    for (const msg of agentMessages) {
      if (msg.intent_label) {
        counts.set(msg.intent_label, (counts.get(msg.intent_label) ?? 0) + 1);
      } else {
        unlabeled += 1;
      }
    }
    const rows = [...counts.entries()].sort((a, b) => b[1] - a[1]);
    return { total: agentMessages.length, rows, unlabeled };
  }, [messages]);

  const eventLog = useMemo(() => {
    if (!selectedConversation) {
      return [];
    }
    type LogRow = { at: string; tag: string; tone: string; text: string; order: number };
    const rows: LogRow[] = [
      { at: selectedConversation.started_at, tag: "SES", tone: "cyan", text: `Sesión iniciada · ${selectedConversation.channel}`, order: 0 },
    ];
    messages.forEach((msg, index) => {
      const meta = roleMeta(msg.role);
      const text =
        msg.role === "user"
          ? "Mensaje del usuario"
          : msg.role === "assistant"
            ? `Respuesta del agente${msg.intent_label ? ` · intent=${msg.intent_label}` : ""}`
            : msg.role === "human_agent"
              ? "Mensaje del operador humano"
              : `Mensaje (${msg.role})`;
      rows.push({ at: msg.created_at, tag: meta.tag, tone: meta.variant, text, order: index + 1 });
    });
    for (const [index, item] of (statusEvents[selectedConversation.session_id] ?? []).entries()) {
      const text =
        item.to === "human_active"
          ? "Toma de control humano"
          : item.from === "human_active" && item.to === "open"
            ? "Devuelta a la IA"
            : item.to === "needs_human"
              ? "Derivada: requiere intervención"
              : `Estado: ${statusMeta(item.from).label} → ${statusMeta(item.to).label}`;
      rows.push({ at: item.at, tag: "EST", tone: "status", text, order: 100000 + index });
    }
    return rows.sort((a, b) => {
      const diff = new Date(a.at).getTime() - new Date(b.at).getTime();
      return diff !== 0 ? diff : a.order - b.order;
    });
  }, [selectedConversation, messages, statusEvents]);

  const isHumanMode = selectedConversation?.status === "human_active";
  const errorIsWarning = error.startsWith("Se guardo");
  const selectedContact = selectedConversation ? contactOf(selectedConversation) : null;
  const selectedContactView = contactDisplay(selectedContact);
  const selectedStatus = selectedConversation ? statusMeta(selectedConversation.status) : null;
  const selectedInitials = initials(selectedContact);

  const errorAlert = error ? (
    <div className={`ds-alert ${errorIsWarning ? "cv-alert--warn" : "ds-alert--danger"} cv-alert`} role="alert">
      <i className={errorIsWarning ? "pi pi-info-circle" : "pi pi-exclamation-triangle"} aria-hidden="true" />
      <div>
        <strong>{errorIsWarning ? "Respuesta registrada" : "No se pudo completar la acción"}</strong>
        <span>{error}</span>
      </div>
    </div>
  ) : null;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main">
          <section className="agent-module-surface ds-grid-surface cv-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="conversaciones" />

            {/* ---------- Barra: titulo + canales + estados (mismas pistas que la fila inferior) ---------- */}
            <section className="ds-panel ds-toolbar-12 cv-toolbar" aria-label="Filtros de conversaciones">
              <div className="ds-col-4 ds-col-md-full ds-toolbar-start cv-toolbar-title">
                <h2>Conversaciones en vivo</h2>
                <p className="ds-mono-muted">Monitoreo multicanal y toma de control humano</p>
              </div>

              <div className="ds-col-8 ds-col-md-full ds-toolbar-end cv-toolbar-channels">
                <div className="pg-segmented cv-segmented" role="tablist" aria-label="Filtrar por canal">
                  {visibleTabs.map((tab) => {
                    const unseen = unseenCountByTab[tab.key];
                    const active = activeTab === tab.key;
                    return (
                      <button
                        key={tab.key}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        className={active ? "is-active" : undefined}
                        onClick={() => setActiveTab(tab.key)}
                      >
                        <i className={tab.icon} aria-hidden="true" />
                        {tab.label}
                        <span className="cv-count">{totalByTab[tab.key]}</span>
                        {unseen > 0 ? (
                          <span className="cv-unseen-badge" aria-label={`${unseen} sin ver`} title={`${unseen} con mensajes sin ver`}>
                            {unseen}
                          </span>
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="ds-col-12 ds-col-md-full ds-toolbar-start ds-toolbar-end cv-toolbar-status">
                <div className="cv-chips" role="group" aria-label="Filtrar por estado">
                  {statusChips.map((key) => {
                    const meta = statusMeta(key);
                    const active = statusFilter === key;
                    const count = statusCounts[key] ?? 0;
                    return (
                      <button
                        key={key}
                        type="button"
                        aria-pressed={active}
                        className={`cv-chip cv-chip--${meta.tone}${active ? " is-active" : ""}${count > 0 ? " has-items" : ""}`}
                        onClick={() => setStatusFilter(active ? null : key)}
                        title={key === "needs_human" ? "Necesitan humano: el agente derivó la conversación a una persona" : undefined}
                      >
                        <span className="cv-chip-dot" aria-hidden="true" />
                        {meta.filterLabel}
                        <span className="cv-chip-count">{count}</span>
                      </button>
                    );
                  })}
                </div>
                <div
                  className={`cv-needs${needsHumanCount > 0 ? " cv-needs--alert" : ""}`}
                  aria-label="Conversaciones que necesitan una persona"
                >
                  <span>Necesitan humano</span>
                  <strong>{needsHumanCount}</strong>
                </div>
                <span className="cv-sync ds-mono-muted" title="Hora de la última actualización recibida (carga inicial o stream en vivo)">
                  <span className={`cv-live-dot${lastSync ? " is-on" : ""}`} aria-hidden="true" />
                  {loadingList && !lastSync ? "Conectando…" : lastSync ? `Sincronizado ${formatClock(lastSync)}` : "Sin datos"}
                </span>
              </div>
            </section>

            <div className="ds-grid-12 cv-layout">
              {/* ---------- Columna izquierda: lista ---------- */}
              <aside className="ds-panel ds-col-3 ds-col-md-3 cv-list" aria-label="Lista de conversaciones">
                <header className="pg-panel-head cv-list-head">
                  <h2>
                    <i className={CHANNEL_TABS.find((tab) => tab.key === activeTab)?.icon ?? "pi pi-inbox"} aria-hidden="true" />
                    {activeTab === "all" ? "Todas" : CHANNEL_TABS.find((tab) => tab.key === activeTab)?.label}
                  </h2>
                  <span className="ds-mono-muted cv-list-count">
                    {loadingList && conversations.length === 0
                      ? "cargando…"
                      : `${filteredConversations.length} de ${conversations.length}`}
                  </span>
                </header>

                <label className="kb-search cv-search">
                  <i className="pi pi-search" aria-hidden="true" />
                  <span className="kb-sr-only">Buscar conversación</span>
                  <input
                    type="search"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    placeholder="Buscar ID o texto"
                  />
                </label>

                {error && !selectedConversation ? errorAlert : null}

                <div className="cv-list-scroll" role="tablist" aria-label="Conversaciones" aria-busy={loadingList}>
                  {loadingList && conversations.length === 0
                    ? SKELETON_CARDS.map((key) => (
                        <div key={key} className="cv-card cv-card--skeleton" aria-hidden="true">
                          <span className="ds-skel ds-skel--short" style={{ height: 10 }} />
                          <span className="ds-skel ds-skel--title" />
                          <span className="ds-skel ds-skel--line" />
                          <span className="ds-skel ds-skel--line ds-skel--short" />
                        </div>
                      ))
                    : null}

                  {!loadingList && conversations.length === 0 ? (
                    <div className="ds-empty cv-empty">
                      <span className="ds-empty-icon" aria-hidden="true">
                        <i className="pi pi-inbox" />
                      </span>
                      <h4>Sin conversaciones</h4>
                      <p>Todavía no hay conversaciones registradas para este agente.</p>
                    </div>
                  ) : null}

                  {!loadingList && activeTab === "whatsapp" && channelRows.length === 0 && whatsAppBinding ? (
                    <div className="ds-empty cv-empty" data-testid="whatsapp-empty">
                      <span className="ds-empty-icon" aria-hidden="true">
                        <i className="pi pi-whatsapp" />
                      </span>
                      <h4>Sin conversaciones de WhatsApp</h4>
                      <p>
                        Este agente atiende {whatsAppBinding.display_phone || `el número ${whatsAppBinding.phone_number_id}`}. Cuando alguien le escriba, la
                        conversación aparecerá aquí.
                      </p>
                    </div>
                  ) : null}

                  {!loadingList && activeTab === "voice" && channelRows.length === 0 && voiceEnabled ? (
                    <div className="ds-empty cv-empty" data-testid="voice-empty">
                      <span className="ds-empty-icon" aria-hidden="true">
                        <i className="pi pi-microphone" />
                      </span>
                      <h4>Sin conversaciones por voz</h4>
                      <p>
                        El canal de voz está activo. Háblale desde{" "}
                        <a href={agentModuleHref(params.id, "voz", { companyId })}>Agente → Voz</a> o desde Jarvis de escritorio y la conversación
                        aparecerá aquí.
                      </p>
                    </div>
                  ) : null}

                  {conversations.length > 0 && filteredConversations.length === 0 && !(activeTab === "whatsapp" && channelRows.length === 0 && whatsAppBinding) && !(activeTab === "voice" && channelRows.length === 0 && voiceEnabled) ? (
                    <div className="am-empty-inline cv-empty-inline">
                      <i className="pi pi-filter-slash" aria-hidden="true" />
                      <span>Ninguna conversación coincide con los filtros.</span>
                      {hasFilters ? (
                        <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={clearFilters}>
                          Limpiar
                        </button>
                      ) : null}
                    </div>
                  ) : null}

                  {filteredConversations.map((row) => {
                    const meta = statusMeta(row.status);
                    const isActive = row.session_id === selectedSessionId;
                    const unseen = isUnseen(row);
                    const contact = contactOf(row);
                    const view = contactDisplay(contact);
                    return (
                      <button
                        key={`${row.channel}:${row.session_id}`}
                        type="button"
                        role="tab"
                        aria-selected={isActive}
                        className={`cv-card cv-card--${meta.tone}${isActive ? " is-active" : ""}${unseen ? " is-unseen" : ""}`}
                        onClick={() => handleSelect(row.session_id)}
                      >
                        <span className="cv-card-top">
                          <span className={`cv-channel cv-channel--${channelTab(row.channel)}`}>
                            <i className={channelIcon(row.channel)} aria-hidden="true" />
                            {channelLabel(row.channel)}
                          </span>
                          <span className="cv-time ds-mono" title={formatTimestamp(row.updated_at)}>
                            {formatRelative(row.updated_at, now)}
                          </span>
                        </span>
                        <span className="cv-card-contact">
                          <span className={view.mono ? "ds-mono" : undefined} title={contact?.value}>
                            {view.text}
                          </span>
                          {unseen ? <span className="cv-unseen-dot" aria-label="Sin ver" title="Sin ver" /> : null}
                        </span>
                        <span className="cv-card-session ds-mono" title={row.session_id}>
                          #{row.session_id}
                        </span>
                        <span className="cv-card-preview">
                          <span>{row.last_message_preview || "Sin mensajes"}</span>
                        </span>
                        <span className="cv-card-foot">
                          <span className={`ds-status ds-status--${meta.tone} cv-status`}>
                            <span className="ds-status-dot" aria-hidden="true" />
                            {meta.label}
                          </span>
                          <span className="ds-mono cv-msgcount">
                            {row.message_count} msj
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </aside>

              {/* ---------- Columna central: conversacion ---------- */}
              <section className="ds-panel ds-col-6 ds-col-md-5 pg-chat cv-chat" aria-label="Conversación seleccionada">
                {!selectedConversation || !selectedStatus ? (
                  <div className="pg-empty cv-chat-empty">
                    <span className="pg-empty-icon" aria-hidden="true">
                      <i className="pi pi-comments" />
                    </span>
                    <h3>{conversations.length === 0 && !loadingList ? "Todavía no hay conversaciones" : "Elegí una conversación"}</h3>
                    <p>
                      {conversations.length === 0 && !loadingList
                        ? "Cuando los clientes le escriban al agente por cualquier canal, las conversaciones aparecen acá en vivo."
                        : "Seleccioná una conversación de la lista para ver los mensajes, tomar el control y responder como operador."}
                    </p>
                  </div>
                ) : (
                  <>
                    <header className="pg-chat-head cv-chat-head">
                      <span className={`cv-avatar cv-avatar--lg${selectedInitials ? "" : " cv-avatar--icon"}`} aria-hidden="true">
                        {selectedInitials ?? <i className="pi pi-user" />}
                      </span>
                      <div className="pg-chat-head-copy">
                        <div className="cv-chat-title">
                          <h2 className={selectedContactView.mono ? "ds-mono" : undefined} title={selectedContact?.value}>
                            {selectedContactView.text}
                          </h2>
                          <span className={`ds-status ds-status--${selectedStatus.tone} cv-status`}>
                            <span className="ds-status-dot" aria-hidden="true" />
                            {selectedStatus.label}
                          </span>
                        </div>
                        <p className="ds-mono-muted">
                          <i className={channelIcon(selectedConversation.channel)} aria-hidden="true" /> {channelLabel(selectedConversation.channel)}
                          {" · ID: "}
                          <span className="pg-session-id">#{selectedConversation.session_id}</span>
                        </p>
                      </div>
                      <div className="cv-chat-head-side ds-mono-muted">
                        <span>{selectedConversation.message_count} mensajes</span>
                        <span title={formatTimestamp(selectedConversation.started_at)}>Inicio {formatClock(selectedConversation.started_at)}</span>
                      </div>
                    </header>

                    {selectedConversation.status === "needs_human" ? (
                      <div className="cv-banner cv-banner--danger" role="status">
                        <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                        <div>
                          <strong>Requiere intervención</strong>
                          <span>El agente derivó esta conversación a una persona. Tomá el control para responder.</span>
                        </div>
                      </div>
                    ) : selectedConversation.status === "human_active" ? (
                      <div className="cv-banner cv-banner--warn" role="status">
                        <i className="pi pi-user" aria-hidden="true" />
                        <div>
                          <strong>Esta conversación está en control humano</strong>
                          <span>
                            {selectedConversation.channel === "whatsapp"
                              ? "El agente no responde por WhatsApp mientras dure la toma; tus respuestas se envían por el canal."
                              : "Tus respuestas quedan registradas como operador; este canal no permite entregarlas en vivo."}
                          </span>
                        </div>
                      </div>
                    ) : selectedConversation.status === "closed" ? (
                      <div className="cv-banner cv-banner--muted" role="status">
                        <i className="pi pi-lock" aria-hidden="true" />
                        <div>
                          <strong>Conversación cerrada</strong>
                          <span>El motor marcó esta sesión como cerrada.</span>
                        </div>
                      </div>
                    ) : null}

                    <div className="cv-actions">
                      {isHumanMode ? (
                        <button
                          type="button"
                          className="ds-btn ds-btn--secondary cv-action-main"
                          disabled={togglingTakeover}
                          onClick={() => void handleRelease()}
                        >
                          <i className={togglingTakeover ? "pi pi-spin pi-spinner" : "pi pi-replay"} aria-hidden="true" />
                          Devolver a la IA
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="ds-btn ds-btn--primary cv-action-main"
                          disabled={togglingTakeover}
                          onClick={() => void handleTakeover()}
                        >
                          <i className={togglingTakeover ? "pi pi-spin pi-spinner" : "pi pi-user-edit"} aria-hidden="true" />
                          Tomar control de esta conversación
                        </button>
                      )}
                      <button
                        type="button"
                        className="ds-btn ds-btn--outline cv-action-icon"
                        onClick={() => void handleCopySession()}
                        title="Copiar ID de sesión"
                        aria-label="Copiar ID de sesión"
                      >
                        <i className={copied ? "pi pi-check" : "pi pi-copy"} aria-hidden="true" />
                      </button>
                    </div>

                    <div className="pg-log cv-log" ref={logRef} role="log" aria-live="polite" aria-busy={loadingMessages}>
                      <div className="cv-log-sep">
                        <span className="ds-mono">Sesión iniciada · {formatTimestamp(selectedConversation.started_at)}</span>
                      </div>
                      {loadingMessages && messages.length === 0 ? (
                        <div className="cv-log-skel" aria-hidden="true">
                          <span className="ds-skel" style={{ height: 56, width: "62%" }} />
                          <span className="ds-skel" style={{ height: 72, width: "70%", justifySelf: "end" }} />
                          <span className="ds-skel" style={{ height: 48, width: "50%" }} />
                        </div>
                      ) : null}
                      {!loadingMessages && messages.length === 0 ? (
                        <div className="am-empty-inline">
                          <i className="pi pi-info-circle" aria-hidden="true" />
                          Esta conversación no tiene mensajes registrados.
                        </div>
                      ) : null}
                      {messages.map((msg, index) => {
                        const meta = roleMeta(msg.role);
                        return (
                          <div key={`${msg.created_at}-${index}`} className={`cv-msg cv-msg--${meta.variant}`}>
                            <span
                              className={`cv-avatar cv-avatar--${meta.variant}${meta.variant === "user" && !selectedInitials ? " cv-avatar--icon" : ""}`}
                              aria-hidden="true"
                            >
                              {meta.variant === "user" ? (
                                selectedInitials ?? <i className="pi pi-user" />
                              ) : meta.variant === "human" ? (
                                <i className="pi pi-headphones" />
                              ) : (
                                <i className="pi pi-microchip-ai" />
                              )}
                            </span>
                            <div className="cv-bubble">
                              <div className="cv-bubble-meta">
                                <strong>{meta.label}</strong>
                                {msg.role === "assistant" && msg.intent_label ? (
                                  <span className="kb-chip" title="intent_label reportado por el motor">
                                    intent <strong>{msg.intent_label}</strong>
                                  </span>
                                ) : null}
                                <time className="ds-mono" dateTime={msg.created_at} title={formatTimestamp(msg.created_at)}>
                                  {formatClock(msg.created_at)}
                                </time>
                              </div>
                              <p className="pg-bubble-text">{msg.message_text}</p>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {errorAlert}

                    <form className="pg-composer cv-composer" onSubmit={(event) => void handleSendReply(event)}>
                      <label className={`pg-composer-input${isHumanMode ? "" : " is-disabled"}`}>
                        <span className="kb-sr-only">Respuesta del operador</span>
                        <textarea
                          rows={1}
                          value={replyText}
                          onChange={(event) => setReplyText(event.target.value)}
                          onKeyDown={handleComposerKey}
                          placeholder={isHumanMode ? "Escribí tu respuesta como operador…" : "Tomá el control para responder"}
                          disabled={sending || !isHumanMode}
                        />
                      </label>
                      <button
                        type="submit"
                        className="ds-btn ds-btn--primary"
                        disabled={sending || !isHumanMode || !replyText.trim()}
                      >
                        <i className={sending ? "pi pi-spin pi-spinner" : "pi pi-send"} aria-hidden="true" />
                        {sending ? "Enviando…" : "Enviar"}
                      </button>
                    </form>
                    <p className="pg-composer-hint ds-mono-muted">
                      {isHumanMode
                        ? `Enter envía · Shift+Enter agrega una línea · ${
                            selectedConversation.channel === "whatsapp" ? "WhatsApp intenta la entrega en vivo" : "este canal solo registra la respuesta"
                          }`
                        : "Composer deshabilitado: la IA está a cargo de esta conversación"}
                    </p>
                  </>
                )}
              </section>

              {/* ---------- Columna derecha: auditoria ---------- */}
              <aside className="ds-col-3 ds-col-md-full cv-side" aria-label="Auditoría de la conversación">
                <section className="ds-panel cv-side-panel cv-detail">
                  <header className="pg-panel-head">
                    <h2>
                      <i className="pi pi-id-card" aria-hidden="true" /> Detalle de la sesión
                    </h2>
                  </header>
                  {selectedConversation && selectedStatus ? (
                    <dl className="pg-trace cv-trace">
                      <div>
                        <dt>Sesión</dt>
                        <dd className="ds-mono cv-wrap">{selectedConversation.session_id}</dd>
                      </div>
                      <div>
                        <dt>Canal</dt>
                        <dd>
                          {channelLabel(selectedConversation.channel)} <span className="ds-mono pg-dim">{selectedConversation.channel}</span>
                        </dd>
                      </div>
                      <div>
                        <dt>{selectedContact?.kind ?? "Contacto"}</dt>
                        <dd className="ds-mono cv-wrap">{selectedContact?.value ?? "—"}</dd>
                      </div>
                      <div>
                        <dt>Estado</dt>
                        <dd>
                          <span className={`ds-status ds-status--${selectedStatus.tone} cv-status`}>
                            <span className="ds-status-dot" aria-hidden="true" />
                            {selectedStatus.label}
                          </span>
                        </dd>
                      </div>
                      <div>
                        <dt>Inicio</dt>
                        <dd className="ds-mono">{formatDateTime(selectedConversation.started_at)}</dd>
                      </div>
                      <div>
                        <dt>Última actividad</dt>
                        <dd className="ds-mono">{formatDateTime(selectedConversation.updated_at)}</dd>
                      </div>
                      <div>
                        <dt>Mensajes</dt>
                        <dd className="ds-mono">{selectedConversation.message_count}</dd>
                      </div>
                      <div>
                        <dt>Por rol</dt>
                        <dd className="ds-mono">
                          {roleCounts.user} usr · {roleCounts.assistant} ia · {roleCounts.human_agent} hum
                        </dd>
                      </div>
                    </dl>
                  ) : (
                    <div className="am-empty-inline">
                      <i className="pi pi-info-circle" aria-hidden="true" />
                      Seleccioná una conversación.
                    </div>
                  )}
                </section>

                <section className="ds-panel cv-side-panel cv-signals">
                  <header className="pg-panel-head">
                    <h2>
                      <i className="pi pi-sitemap" aria-hidden="true" /> Señales del motor
                    </h2>
                                      </header>
                  {!selectedConversation ? (
                    <div className="am-empty-inline">
                      <i className="pi pi-info-circle" aria-hidden="true" />
                      Sin conversación seleccionada.
                    </div>
                  ) : intentStats.total === 0 ? (
                    <p className="am-note">
                      <i className="pi pi-info-circle" aria-hidden="true" />
                      Todavía no hay respuestas del agente en esta conversación.
                    </p>
                  ) : intentStats.rows.length === 0 ? (
                    <p className="am-note">
                      <i className="pi pi-info-circle" aria-hidden="true" />
                      El motor no reportó intent_label en las respuestas de esta conversación.
                    </p>
                  ) : (
                    <ul className="cv-bars">
                      {intentStats.rows.map(([label, count]) => (
                        <li key={label}>
                          <span className="cv-bar-head">
                            <span className="ds-mono">{label}</span>
                            <span className="ds-mono pg-dim">
                              {count}/{intentStats.total}
                            </span>
                          </span>
                          <span className="cv-bar" aria-hidden="true">
                            <span style={{ width: `${Math.round((count / intentStats.total) * 100)}%` }} />
                          </span>
                        </li>
                      ))}
                      {intentStats.unlabeled > 0 ? (
                        <li className="pg-hint">{intentStats.unlabeled} respuesta(s) sin intent_label.</li>
                      ) : null}
                    </ul>
                  )}
                  {selectedConversation && intentStats.rows.length > 0 ? (
                    <p className="pg-hint">Distribución de intent_label en las respuestas del agente.</p>
                  ) : null}
                  {selectedConversation ? (
                    <p className="pg-hint">El historial no incluye ruta ni fuentes por mensaje; se inspeccionan en Probar.</p>
                  ) : null}
                </section>

                <ConversationSummaryPanel agentId={params.id} sessionId={selectedSessionId} companyId={companyId} />

                <section className="ds-panel cv-side-panel cv-events">
                  <header className="pg-panel-head">
                    <h2>
                      <span className={`cv-live-dot${lastSync ? " is-on" : ""}`} aria-hidden="true" /> Registro de eventos
                    </h2>
                    {selectedConversation ? <span className="ds-mono-muted cv-head-meta">{eventLog.length}</span> : null}
                  </header>
                  {selectedConversation ? (
                    <ol className="cv-events-list">
                      {eventLog.map((item, index) => (
                        <li key={`${item.at}-${index}`}>
                          <time className="ds-mono" dateTime={item.at}>
                            {formatClock(item.at)}
                          </time>
                          <span className={`cv-ev-tag cv-ev-tag--${item.tone}`}>[{item.tag}]</span>
                          <span className="cv-ev-text">{item.text}</span>
                        </li>
                      ))}
                    </ol>
                  ) : (
                    <div className="am-empty-inline">
                      <i className="pi pi-info-circle" aria-hidden="true" />
                      Los eventos aparecen al elegir una conversación.
                    </div>
                  )}
                </section>
              </aside>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
