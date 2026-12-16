"use client";

import { useParams, useSearchParams } from "next/navigation";
import {
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AgentDetailHeader, loadAgentOverview, type AgentOverview } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { KnowledgeMap, sourceKey } from "@/components/knowledge-map";
import {
  chatWithAgent,
  deleteAgentDocument,
  getAgentDocuments,
  getAgentIndexMap,
  getAgentIndexStatus,
  rebuildAgentIndexAsync,
  uploadAgentDocument,
  type AgentChatPayload,
  type AgentDocumentPayload,
  type AgentIndexMapPayload,
  type AgentIndexPayload,
  type AgentIndexStatusPayload,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";
import "./knowledge-map.css";

/* ---------- Constantes ---------- */

const SECTION_TABS = [
  { id: "general", label: "General", hint: "Contexto transversal del agente" },
  { id: "facts", label: "Facts", hint: "Hechos y datos de negocio" },
  { id: "rules", label: "Rules", hint: "Políticas y restricciones" },
  { id: "contracts", label: "Contracts", hint: "SLA, términos y acuerdos" },
  { id: "permissions", label: "Permissions", hint: "Roles, accesos y alcance" },
  { id: "feedback", label: "Feedback", hint: "Aprendizajes por interacción" },
] as const;

type SectionId = (typeof SECTION_TABS)[number]["id"];

const ACCEPTED_EXTENSIONS = ".txt,.md,.csv,.json,.pdf,.docx";
const ACCEPTED_LABEL = "TXT, MD, CSV, JSON, PDF o DOCX";

const PAGE_SIZE = 10;
const RECENT_DAYS = 30;
/** top_k que envia chatWithAgent en cada consulta (valor fijo en platform-api). */
const CHAT_TOP_K = 4;

type StatusFilter = "all" | AgentDocumentPayload["status"];

const DOC_STATUS_META: Record<AgentDocumentPayload["status"], { label: string; tone: string }> = {
  indexed: { label: "Indexado", tone: "ok" },
  uploaded: { label: "Pendiente", tone: "warn" },
  failed: { label: "Con error", tone: "danger" },
};

const STATUS_TABS: Array<{ key: StatusFilter; label: string; tone?: string }> = [
  { key: "all", label: "Todos" },
  { key: "indexed", label: "Indexados", tone: "ok" },
  { key: "uploaded", label: "Pendientes", tone: "warn" },
  { key: "failed", label: "Con error", tone: "danger" },
];

const TYPE_LABELS: Record<string, string> = {
  md: "Markdown",
  txt: "Texto plano",
  csv: "CSV tabular",
  json: "JSON",
  pdf: "PDF",
  docx: "Documento Word",
  doc: "Documento Word",
};

const BACKEND_LABELS: Record<string, string> = {
  auto: "Auto",
  tfidf: "TF-IDF",
  dense_openai: "Dense · OpenAI",
  hybrid: "Híbrido",
};

const nf = new Intl.NumberFormat("es-CL");
const rtf = new Intl.RelativeTimeFormat("es-CL", { numeric: "auto" });

/* ---------- Utilidades ---------- */

function normalizeSection(section: string | null | undefined): SectionId {
  const normalized = (section || "").trim().toLowerCase();
  const match = SECTION_TABS.find((item) => item.id === normalized);
  return match ? match.id : "general";
}

function sectionLabel(section: string | null | undefined): string {
  const id = normalizeSection(section);
  return SECTION_TABS.find((item) => item.id === id)?.label ?? "General";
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

function formatDate(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return date.toLocaleString("es-CL", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
}

function formatRelative(value: string | null | undefined, now: number): string {
  if (!value || !now) {
    return "—";
  }
  const ts = Date.parse(value);
  if (!Number.isFinite(ts)) {
    return "—";
  }
  const diffSec = Math.round((ts - now) / 1000);
  const abs = Math.abs(diffSec);
  if (abs < 45) {
    return "hace un momento";
  }
  if (abs < 3600) {
    return rtf.format(Math.round(diffSec / 60), "minute");
  }
  if (abs < 86_400) {
    return rtf.format(Math.round(diffSec / 3600), "hour");
  }
  if (abs < 86_400 * 30) {
    return rtf.format(Math.round(diffSec / 86_400), "day");
  }
  if (abs < 86_400 * 365) {
    return rtf.format(Math.round(diffSec / (86_400 * 30)), "month");
  }
  return rtf.format(Math.round(diffSec / (86_400 * 365)), "year");
}

function fileExt(filename: string): string {
  const parts = filename.split(".");
  return parts.length > 1 ? (parts.pop() ?? "").toLowerCase() : "";
}

function fileIcon(filename: string): string {
  const ext = fileExt(filename);
  if (ext === "pdf") return "pi pi-file-pdf";
  if (ext === "docx" || ext === "doc") return "pi pi-file-word";
  if (ext === "csv" || ext === "xlsx") return "pi pi-file-excel";
  if (ext === "json") return "pi pi-code";
  if (ext === "md" || ext === "txt") return "pi pi-file-edit";
  return "pi pi-file";
}

function typeLabel(filename: string): string {
  const ext = fileExt(filename);
  return TYPE_LABELS[ext] ?? (ext ? ext.toUpperCase() : "Archivo");
}

function backendLabel(raw: string | null | undefined): string {
  const value = (raw ?? "").trim().toLowerCase();
  if (!value) {
    return "—";
  }
  return BACKEND_LABELS[value] ?? value.toUpperCase();
}

function errorMessage(exc: unknown, fallback: string): string {
  return exc instanceof Error ? exc.message : fallback;
}

/* ---------- Piezas visuales ---------- */

function ProgressRing({ value, size = 48, stroke = 4, label }: { value: number; size?: number; stroke?: number; label: string }) {
  const safe = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  return (
    <svg className="ds-ring ds-ring--violet" width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={label}>
      <circle className="ds-ring-track" cx={size / 2} cy={size / 2} r={radius} strokeWidth={stroke} fill="none" />
      <circle
        className="ds-ring-value"
        cx={size / 2}
        cy={size / 2}
        r={radius}
        strokeWidth={stroke}
        fill="none"
        strokeLinecap="round"
        strokeDasharray={circumference}
        strokeDashoffset={circumference * (1 - safe / 100)}
        transform={`rotate(-90 ${size / 2} ${size / 2})`}
      />
    </svg>
  );
}

type SimResult = {
  query: string;
  payload: AgentChatPayload;
  elapsedMs: number;
  at: number;
};

/* ---------- Pagina ---------- */

export default function AgentKnowledgePage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const companyId = searchParams.get("company_id") ?? undefined;
  const orgId = searchParams.get("org_id") ?? undefined;

  const [overview, setOverview] = useState<AgentOverview>({
    agent: null,
    widget: null,
    whatsapp: null,
    conversations: null,
    loading: true,
  });
  const [docs, setDocs] = useState<AgentDocumentPayload[]>([]);
  const [indexStatus, setIndexStatus] = useState<AgentIndexStatusPayload | null>(null);
  const [lastRebuild, setLastRebuild] = useState<AgentIndexPayload | null>(null);
  const [now, setNow] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);

  // Ingesta
  const [uploading, setUploading] = useState(false);
  const [uploadQueue, setUploadQueue] = useState<{ name: string; size: number; index: number; total: number } | null>(null);
  const [rebuilding, setRebuilding] = useState(false);
  const [activeSection, setActiveSection] = useState<SectionId>("general");
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Tabla
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [sectionFilter, setSectionFilter] = useState<"all" | SectionId>("all");
  const [typeFilter, setTypeFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());

  // Mapa de conocimiento
  const [indexMap, setIndexMap] = useState<AgentIndexMapPayload | null>(null);
  const [mapLoading, setMapLoading] = useState(false);
  const [mapError, setMapError] = useState("");
  const [hoverDoc, setHoverDoc] = useState<string | null>(null);
  const [focusDoc, setFocusDoc] = useState<string | null>(null);
  const docsListRef = useRef<HTMLUListElement | null>(null);

  // Simulador
  const [simQuery, setSimQuery] = useState("");
  const [simRunning, setSimRunning] = useState(false);
  const [simError, setSimError] = useState("");
  const [simResult, setSimResult] = useState<SimResult | null>(null);

  const handleAuthError = (message: string): boolean => {
    if (isAuthSessionError(message)) {
      clearSession();
      window.location.assign("/");
      return true;
    }
    return false;
  };

  const refreshOverview = useCallback(async () => {
    const session = readSession();
    if (!session) {
      return;
    }
    const data = await loadAgentOverview(session.accessToken, params.id, { companyId, orgId });
    setOverview({ ...data, loading: false });
  }, [params.id, companyId, orgId]);

  const loadMap = async () => {
    const session = readSession();
    if (!session) {
      return;
    }
    setMapLoading(true);
    setMapError("");
    try {
      setIndexMap(await getAgentIndexMap(session.accessToken, params.id, { companyId }));
    } catch (exc) {
      const message = errorMessage(exc, "No se pudo calcular el mapa del índice");
      if (handleAuthError(message)) {
        return;
      }
      setMapError(message);
    } finally {
      setMapLoading(false);
    }
  };

  const loadData = async () => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }

    // El mapa se recalcula en paralelo y no bloquea la lista.
    void loadMap();
    setLoading(true);
    setError("");
    try {
      const [documents, status] = await Promise.all([
        getAgentDocuments(session.accessToken, params.id, { companyId }),
        getAgentIndexStatus(session.accessToken, params.id, { companyId }),
      ]);
      setDocs(documents);
      setIndexStatus(status);
      setNow(Date.now());
    } catch (exc) {
      const message = errorMessage(exc, "No se pudo cargar conocimiento");
      if (handleAuthError(message)) {
        return;
      }
      setError(message);
    } finally {
      setLoading(false);
      setHasLoaded(true);
    }
  };

  useEffect(() => {
    void loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params.id, companyId]);

  useEffect(() => {
    void refreshOverview();
  }, [refreshOverview]);

  /* ---------- Derivados (solo datos reales) ---------- */

  const agent = overview.agent;
  const docsTotal = indexStatus?.documents_total ?? docs.length;
  const docsIndexed = indexStatus?.documents_indexed ?? docs.filter((doc) => doc.status === "indexed").length;
  const docsPending = indexStatus?.documents_uploaded ?? docs.filter((doc) => doc.status === "uploaded").length;
  const docsFailed = indexStatus?.documents_failed ?? docs.filter((doc) => doc.status === "failed").length;
  const syncPercent = docsTotal > 0 ? Math.round((docsIndexed / docsTotal) * 100) : 0;
  const syncTone = docsTotal === 0 ? "muted" : docsFailed > 0 || indexStatus?.last_error ? "danger" : syncPercent === 100 ? "ok" : "warn";

  const totalBytes = useMemo(() => docs.reduce((acc, doc) => acc + (doc.size_bytes || 0), 0), [docs]);
  const recentCount = useMemo(
    () =>
      now
        ? docs.filter((doc) => {
            const ts = Date.parse(doc.created_at);
            return Number.isFinite(ts) && now - ts <= RECENT_DAYS * 86_400_000;
          }).length
        : 0,
    [docs, now]
  );

  const latestUpload = useMemo(
    () =>
      docs.reduce<string | null>(
        (latest, doc) => (!latest || Date.parse(doc.created_at) > Date.parse(latest) ? doc.created_at : latest),
        null
      ),
    [docs]
  );

  const sectionStats = useMemo(
    () =>
      SECTION_TABS.map((section) => ({
        ...section,
        count: docs.filter((doc) => normalizeSection(doc.operational_section) === section.id).length,
      })),
    [docs]
  );
  const activeSectionMeta = sectionStats.find((section) => section.id === activeSection) ?? sectionStats[0];

  const statusCounts = useMemo(() => {
    const counts: Record<StatusFilter, number> = { all: docs.length, indexed: 0, uploaded: 0, failed: 0 };
    for (const doc of docs) {
      counts[doc.status] = (counts[doc.status] ?? 0) + 1;
    }
    return counts;
  }, [docs]);

  const typeOptions = useMemo(() => {
    const set = new Set<string>();
    for (const doc of docs) {
      set.add(fileExt(doc.filename) || "otro");
    }
    return [...set].sort();
  }, [docs]);

  const filteredDocs = useMemo(() => {
    const term = search.trim().toLowerCase();
    return docs
      .filter((doc) => statusFilter === "all" || doc.status === statusFilter)
      .filter((doc) => sectionFilter === "all" || normalizeSection(doc.operational_section) === sectionFilter)
      .filter((doc) => typeFilter === "all" || (fileExt(doc.filename) || "otro") === typeFilter)
      .filter((doc) => !term || doc.filename.toLowerCase().includes(term))
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  }, [docs, search, sectionFilter, statusFilter, typeFilter]);

  const pageCount = Math.max(1, Math.ceil(filteredDocs.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const pageStart = (currentPage - 1) * PAGE_SIZE;
  const pageDocs = filteredDocs.slice(pageStart, pageStart + PAGE_SIZE);
  const filtersActive = statusFilter !== "all" || sectionFilter !== "all" || typeFilter !== "all" || search.trim() !== "";

  const docsByName = useMemo(() => {
    const map = new Map<string, AgentDocumentPayload>();
    for (const doc of docs) {
      map.set(doc.filename.toLowerCase(), doc);
    }
    return map;
  }, [docs]);

  const chunksBySource = useMemo(() => {
    const map = new Map<string, number>();
    for (const chunk of indexMap?.chunks ?? []) {
      const key = sourceKey(chunk.source);
      map.set(key, (map.get(key) ?? 0) + 1);
    }
    return map;
  }, [indexMap]);

  // Desde el mapa: resalta la fila del documento y salta a su pagina.
  const focusSourceFromMap = (source: string | null) => {
    const key = source ? sourceKey(source) : null;
    setFocusDoc(key);
    if (key) {
      const index = filteredDocs.findIndex((doc) => sourceKey(doc.filename) === key);
      if (index >= 0) {
        setPage(Math.floor(index / PAGE_SIZE) + 1);
      }
    }
  };

  useEffect(() => {
    if (!focusDoc || !docsListRef.current) {
      return;
    }
    const row = docsListRef.current.querySelector<HTMLElement>(`[data-doc-key="${CSS.escape(focusDoc)}"]`);
    row?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [focusDoc, currentPage]);

  /* ---------- Acciones ---------- */

  const uploadFiles = async (files: File[]) => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }
    if (files.length === 0) {
      return;
    }

    setUploading(true);
    setError("");
    setNotice("");
    const uploaded: string[] = [];
    const failed: string[] = [];
    try {
      for (const [index, file] of files.entries()) {
        setUploadQueue({ name: file.name, size: file.size, index: index + 1, total: files.length });
        try {
          await uploadAgentDocument(session.accessToken, params.id, file, {
            companyId,
            operationalSection: activeSection === "general" ? undefined : activeSection,
          });
          uploaded.push(file.name);
        } catch (exc) {
          const message = errorMessage(exc, "No se pudo subir el documento");
          if (handleAuthError(message)) {
            return;
          }
          failed.push(`${file.name}: ${message}`);
        }
      }
      await loadData();
      void refreshOverview();
      if (uploaded.length > 0) {
        setNotice(
          uploaded.length === 1
            ? `"${uploaded[0]}" se subió a ${activeSectionMeta.label}. Reconstruye el índice para incluirlo en el retrieval.`
            : `${uploaded.length} documentos se subieron a ${activeSectionMeta.label}. Reconstruye el índice para incluirlos en el retrieval.`
        );
      }
      if (failed.length > 0) {
        setError(failed.join(" · "));
      }
    } finally {
      setUploading(false);
      setUploadQueue(null);
    }
  };

  const handleUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    try {
      await uploadFiles(files);
    } finally {
      event.target.value = "";
    }
  };

  const openPicker = () => {
    if (!uploading) {
      fileInputRef.current?.click();
    }
  };

  const handleDropzoneKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openPicker();
    }
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (!uploading && !dragActive) {
      setDragActive(true);
    }
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
      return;
    }
    setDragActive(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragActive(false);
    if (uploading) {
      return;
    }
    const files = Array.from(event.dataTransfer.files ?? []);
    if (files.length > 0) {
      void uploadFiles(files);
    }
  };

  const handleDelete = async (documentId: string) => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }

    setDeletingId(documentId);
    setNotice("");
    try {
      await deleteAgentDocument(session.accessToken, params.id, documentId, { companyId });
      await loadData();
      void refreshOverview();
    } catch (exc) {
      const message = errorMessage(exc, "No se pudo eliminar documento");
      if (handleAuthError(message)) {
        return;
      }
      setError(message);
    } finally {
      setDeletingId(null);
      setConfirmDeleteId(null);
    }
  };

  const handleRebuild = async () => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }

    setRebuilding(true);
    setError("");
    setNotice("");
    try {
      const result = await rebuildAgentIndexAsync(session.accessToken, params.id, { companyId }, (build) =>
        setNotice(build.status === "queued" ? "Reindexado en cola…" : "Construyendo el índice…")
      );
      setLastRebuild(result);
      await loadData();
      void refreshOverview();
      setNotice(
        `Índice reconstruido con ${backendLabel(result.backend)}: ${result.total_documents} documento${
          result.total_documents === 1 ? "" : "s"
        } y ${result.total_chunks} fragmentos.`
      );
    } catch (exc) {
      const message = errorMessage(exc, "No se pudo reconstruir el índice");
      if (handleAuthError(message)) {
        return;
      }
      setError(message);
    } finally {
      setRebuilding(false);
    }
  };

  const handleSimulate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const query = simQuery.trim();
    if (!query || simRunning) {
      return;
    }
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }

    setSimRunning(true);
    setSimError("");
    const started = performance.now();
    try {
      const payload = await chatWithAgent(session.accessToken, params.id, {
        message: query,
        sessionId: `kb-test-${Date.now()}`,
        companyId,
        orgId,
      });
      setSimResult({ query, payload, elapsedMs: performance.now() - started, at: Date.now() });
    } catch (exc) {
      const message = errorMessage(exc, "No se pudo ejecutar la prueba");
      if (handleAuthError(message)) {
        return;
      }
      setSimError(message);
    } finally {
      setSimRunning(false);
    }
  };

  const toggleExpanded = (documentId: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(documentId)) {
        next.delete(documentId);
      } else {
        next.add(documentId);
      }
      return next;
    });
  };

  const resetFilters = () => {
    setStatusFilter("all");
    setSectionFilter("all");
    setTypeFilter("all");
    setSearch("");
    setPage(1);
  };

  const showSkeleton = loading && !hasLoaded;
  const dash = "—";
  const ragBackend = agent?.rag_backend;
  const effectiveBackend = lastRebuild?.backend;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface kb-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} orgId={orgId} active="knowledge" overview={overview} />

            {/* Cabecera de la seccion */}
            <section className="kb-head" aria-label="Resumen de la base de conocimiento">
              <div className="kb-head-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" />
                  Conocimiento · Índice RAG
                </p>
                <div className="kb-head-title">
                  <h2>Base de conocimiento</h2>
                  <span className="ds-tag ds-tag--violet" title="Backend de retrieval configurado en el agente (rag_backend)">
                    <i className="pi pi-sitemap" aria-hidden="true" />
                    RAG: {ragBackend ? backendLabel(ragBackend) : dash}
                    {effectiveBackend && effectiveBackend.toLowerCase() !== (ragBackend ?? "").toLowerCase()
                      ? ` → ${backendLabel(effectiveBackend)}`
                      : ""}
                  </span>
                </div>
                <div className="kb-head-meta">
                  <span className={`ds-status ds-status--${syncTone}`}>
                    <span className="ds-status-dot" aria-hidden="true" />
                    {docsTotal === 0 ? "Sin documentos" : `${syncPercent}% sincronizado`}
                  </span>
                  <span className="ds-mono-muted">
                    Última indexación:{" "}
                    <strong title={formatDate(indexStatus?.indexed_at)}>
                      {indexStatus?.indexed_at ? formatRelative(indexStatus.indexed_at, now) : "nunca"}
                    </strong>
                  </span>
                  {indexStatus?.last_error ? (
                    <span className="ds-mono-muted kb-text--danger" title={indexStatus.last_error}>
                      <i className="pi pi-exclamation-triangle" aria-hidden="true" /> Último error registrado
                    </span>
                  ) : null}
                </div>
              </div>
              <div className="kb-head-actions">
                <button
                  type="button"
                  className="ds-btn ds-btn--outline"
                  onClick={() => void handleRebuild()}
                  disabled={rebuilding || uploading}
                  aria-busy={rebuilding}
                >
                  <i className={rebuilding ? "pi pi-spin pi-spinner" : "pi pi-sync"} aria-hidden="true" />
                  {rebuilding ? "Reconstruyendo…" : "Reconstruir índice"}
                </button>
                <button type="button" className="ds-btn ds-btn--primary" onClick={openPicker} disabled={uploading}>
                  <i className={uploading ? "pi pi-spin pi-spinner" : "pi pi-cloud-upload"} aria-hidden="true" />
                  {uploading ? "Subiendo…" : "Subir documentos"}
                </button>
              </div>
            </section>

            {error ? (
              <div className="ds-alert ds-alert--danger kb-alert" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>Ocurrió un problema</strong>
                  <span>{error}</span>
                </div>
                <button type="button" className="kb-alert-close" onClick={() => setError("")} aria-label="Cerrar alerta">
                  <i className="pi pi-times" aria-hidden="true" />
                </button>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert kb-alert kb-alert--ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div>
                  <span>{notice}</span>
                </div>
                <button type="button" className="kb-alert-close" onClick={() => setNotice("")} aria-label="Cerrar aviso">
                  <i className="pi pi-times" aria-hidden="true" />
                </button>
              </div>
            ) : null}

            {/* KPIs */}
            <section className="ds-metric-grid kb-kpis" aria-label="Indicadores de la base de conocimiento">
              <article className="ds-metric-card">
                <div className="kb-kpi-top">
                  <p className="ds-label">Total documentos</p>
                  <span className="kb-kpi-icon kb-kpi-icon--cyan" aria-hidden="true">
                    <i className="pi pi-file" />
                  </span>
                </div>
                <h3 className="ds-metric-value">
                  {showSkeleton ? dash : nf.format(docsTotal)}
                  <span className="kb-value-unit"> {docsTotal === 1 ? "fuente" : "fuentes"}</span>
                </h3>
                <div className="kb-kpi-foot">
                  <span className={recentCount > 0 ? "kb-text--emerald" : undefined}>
                    {showSkeleton ? "Cargando…" : `+${recentCount} en ${RECENT_DAYS} días`}
                  </span>
                  {latestUpload ? (
                    <span className="ds-mono-muted" title={formatDate(latestUpload)}>
                      Último {formatRelative(latestUpload, now)}
                    </span>
                  ) : null}
                </div>
              </article>

              <article className="ds-metric-card">
                <div className="kb-kpi-top">
                  <p className="ds-label">Indexados</p>
                  <span className="kb-kpi-icon kb-kpi-icon--violet" aria-hidden="true">
                    <i className="pi pi-database" />
                  </span>
                </div>
                <div className="ds-metric-body">
                  <h3 className="ds-metric-value kb-value--violet">
                    {showSkeleton ? dash : nf.format(docsIndexed)}
                    <span className="kb-value-unit"> / {showSkeleton ? dash : nf.format(docsTotal)}</span>
                  </h3>
                  {!showSkeleton ? <ProgressRing value={syncPercent} size={42} label={`Cobertura de indexación ${syncPercent}%`} /> : null}
                </div>
                <div className="kb-kpi-foot">
                  <span className={docsPending > 0 ? "kb-text--amber" : undefined}>{nf.format(docsPending)} pendientes</span>
                  <span className={docsFailed > 0 ? "kb-text--danger" : "ds-mono-muted"}>{nf.format(docsFailed)} con error</span>
                </div>
              </article>

              <article className="ds-metric-card">
                <div className="kb-kpi-top">
                  <p className="ds-label">Tamaño total</p>
                  <span className="kb-kpi-icon kb-kpi-icon--emerald" aria-hidden="true">
                    <i className="pi pi-server" />
                  </span>
                </div>
                <h3 className="ds-metric-value">{showSkeleton ? dash : formatBytes(totalBytes)}</h3>
                <div className="kb-kpi-foot">
                  <span>
                    {docs.length > 0 ? `Promedio ${formatBytes(Math.round(totalBytes / docs.length))} por documento` : "Sin archivos cargados"}
                  </span>
                </div>
              </article>

              <article className="ds-metric-card">
                <div className="kb-kpi-top">
                  <p className="ds-label">Fragmentos (chunks)</p>
                  <span className="kb-kpi-icon kb-kpi-icon--slate" aria-hidden="true">
                    <i className="pi pi-th-large" />
                  </span>
                </div>
                <h3 className="ds-metric-value kb-value--cyan">
                  {lastRebuild
                    ? nf.format(lastRebuild.total_chunks)
                    : indexMap && indexMap.total_chunks > 0
                      ? nf.format(indexMap.total_chunks)
                      : dash}
                </h3>
                <div className="kb-kpi-foot">
                  {!lastRebuild && indexMap && indexMap.total_chunks > 0 ? (
                    <>
                      <span>Según el índice actual</span>
                      <span className="ds-mono-muted">{backendLabel(indexMap.backend)}</span>
                    </>
                  ) : lastRebuild ? (
                    <>
                      <span>
                        Última reconstrucción · {lastRebuild.total_documents} doc{lastRebuild.total_documents === 1 ? "" : "s"}
                      </span>
                      <span className="ds-mono-muted">{backendLabel(lastRebuild.backend)}</span>
                    </>
                  ) : (
                    <span>Reconstruye el índice para ver fragmentos</span>
                  )}
                </div>
              </article>
            </section>

            {/* Ingesta */}
            <section className="ds-panel kb-panel" aria-label="Ingesta de documentos">
              <header className="kb-panel-head">
                <h2>
                  <i className="pi pi-upload kb-head-icon" aria-hidden="true" />
                  Ingesta de documentos
                </h2>
                <span className="ds-mono-muted">
                  Destino: <strong className="kb-text--cyan">{activeSectionMeta.label}</strong>
                </span>
              </header>

              <div className="kb-modules" role="radiogroup" aria-label="Módulo de destino">
                <span className="ds-label">Módulo de destino</span>
                <div className="kb-module-list">
                  {sectionStats.map((section) => {
                    const isActive = section.id === activeSection;
                    return (
                      <button
                        key={section.id}
                        type="button"
                        role="radio"
                        aria-checked={isActive}
                        className={`kb-module${isActive ? " is-active" : ""}`}
                        onClick={() => setActiveSection(section.id)}
                        title={section.hint}
                        disabled={uploading}
                      >
                        {section.label}
                        <span className="kb-module-count">{section.count}</span>
                      </button>
                    );
                  })}
                </div>
                <p className="ds-mono-muted kb-module-hint">{activeSectionMeta.hint}</p>
              </div>

              <div
                className={`kb-dropzone${dragActive ? " is-drag" : ""}${uploading ? " is-busy" : ""}`}
                onDragOver={handleDragOver}
                onDragEnter={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                onClick={openPicker}
                onKeyDown={handleDropzoneKey}
                role="button"
                tabIndex={uploading ? -1 : 0}
                aria-disabled={uploading}
                aria-label={`Subir documentos al módulo ${activeSectionMeta.label}`}
              >
                <span className="kb-dropzone-icon" aria-hidden="true">
                  <i className={uploading ? "pi pi-spin pi-spinner" : "pi pi-file-arrow-up"} />
                </span>
                <p className="kb-dropzone-title">
                  {dragActive ? (
                    "Suelta los archivos para subirlos"
                  ) : (
                    <>
                      Arrastra y suelta tus archivos aquí o <span className="kb-dropzone-link">haz clic para explorar</span>
                    </>
                  )}
                </p>
                <p className="kb-dropzone-sub">
                  Formatos aceptados: {ACCEPTED_LABEL}. Se guardan en <strong>{activeSectionMeta.label}</strong> y se genera un
                  resumen de aprendizaje por archivo.
                </p>
                <input
                  id="doc-upload"
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept={ACCEPTED_EXTENSIONS}
                  onChange={handleUpload}
                  onClick={(event) => event.stopPropagation()}
                  disabled={uploading}
                  className="kb-sr-only"
                  tabIndex={-1}
                />
              </div>

              {uploadQueue ? (
                <div className="kb-upload" role="status" aria-live="polite">
                  <span className="kb-upload-icon" aria-hidden="true">
                    <i className="pi pi-spin pi-sync" />
                  </span>
                  <div className="kb-upload-copy">
                    <div className="kb-upload-row">
                      <strong title={uploadQueue.name}>{uploadQueue.name}</strong>
                      {uploadQueue.total > 1 ? (
                        <span className="ds-mono kb-text--cyan">
                          {uploadQueue.index} de {uploadQueue.total}
                        </span>
                      ) : null}
                    </div>
                    <span className="ds-mono-muted">
                      {formatBytes(uploadQueue.size)} · Subiendo y generando resumen de aprendizaje
                    </span>
                    <div className="kb-bar is-indeterminate" role="progressbar" aria-label={`Subiendo ${uploadQueue.name}`}>
                      <span />
                    </div>
                  </div>
                </div>
              ) : null}
            </section>

            {/* Filtros de documentos (ancho completo) */}
            <section className="ds-panel kb-panel km-filters" aria-label="Filtros de documentos">
              <div className="kb-toolbar">
                <div className="kb-status-tabs" role="tablist" aria-label="Filtrar por estado">
                  {STATUS_TABS.map((tab) => {
                    const isActive = statusFilter === tab.key;
                    return (
                      <button
                        key={tab.key}
                        type="button"
                        role="tab"
                        aria-selected={isActive}
                        className={`kb-status-tab${isActive ? " is-active" : ""}`}
                        onClick={() => {
                          setStatusFilter(tab.key);
                          setPage(1);
                        }}
                      >
                        {tab.tone ? <span className={`kb-dot kb-dot--${tab.tone}`} aria-hidden="true" /> : null}
                        {tab.label} ({statusCounts[tab.key] ?? 0})
                      </button>
                    );
                  })}
                </div>
                <div className="kb-selects">
                  <label className="kb-select">
                    <span className="kb-sr-only">Filtrar por módulo</span>
                    <select
                      value={sectionFilter}
                      onChange={(event) => {
                        setSectionFilter(event.target.value as "all" | SectionId);
                        setPage(1);
                      }}
                    >
                      <option value="all">Módulo: Todos</option>
                      {sectionStats.map((section) => (
                        <option key={section.id} value={section.id}>
                          Módulo: {section.label} ({section.count})
                        </option>
                      ))}
                    </select>
                    <i className="pi pi-chevron-down" aria-hidden="true" />
                  </label>
                  <label className="kb-select">
                    <span className="kb-sr-only">Filtrar por formato</span>
                    <select
                      value={typeFilter}
                      onChange={(event) => {
                        setTypeFilter(event.target.value);
                        setPage(1);
                      }}
                    >
                      <option value="all">Todos los formatos</option>
                      {typeOptions.map((ext) => (
                        <option key={ext} value={ext}>
                          {ext === "otro" ? "Sin extensión" : `.${ext} · ${TYPE_LABELS[ext] ?? ext.toUpperCase()}`}
                        </option>
                      ))}
                    </select>
                    <i className="pi pi-chevron-down" aria-hidden="true" />
                  </label>
                </div>
              </div>

              <label className="kb-search">
                <i className="pi pi-search" aria-hidden="true" />
                <span className="kb-sr-only">Buscar por nombre de archivo</span>
                <input
                  type="search"
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                    setPage(1);
                  }}
                  placeholder="Filtrar por nombre de archivo…"
                />
                {loading && hasLoaded ? (
                  <span className="ds-mono-muted kb-search-busy">
                    <i className="pi pi-spin pi-spinner" aria-hidden="true" /> Actualizando
                  </span>
                ) : null}
              </label>
            </section>

            {/* Mapa (8 col, centro) + documentos (4 col, derecha) */}
            <div className="ds-grid-12 km-layout">
              <KnowledgeMap
                className="ds-col-8 ds-col-md-full"
                data={indexMap}
                loading={mapLoading}
                error={mapError}
                onRetry={() => void loadMap()}
                highlightSource={hoverDoc ?? focusDoc}
                onFocusSource={focusSourceFromMap}
              />

              <section className="ds-panel ds-col-4 ds-col-md-full km-docs" aria-label="Documentos de la base de conocimiento">
                <header className="km-docs-head">
                  <h2>
                    <i className="pi pi-folder-open" aria-hidden="true" />
                    Documentos
                  </h2>
                  <span className="ds-mono-muted">
                    {filteredDocs.length}
                    {filtersActive ? ` de ${docs.length}` : ""}
                  </span>
                </header>

                {showSkeleton ? (
                  <div className="kb-table" aria-busy="true">
                    {[0, 1, 2].map((item) => (
                      <div className="kb-row kb-row--skeleton" key={item} aria-hidden="true">
                        <span className="ds-skel ds-skel--avatar" />
                        <span className="ds-skel ds-skel--line" />
                      </div>
                    ))}
                  </div>
                ) : docs.length === 0 ? (
                  <div className="kb-empty">
                    <span className="kb-empty-icon" aria-hidden="true">
                      <i className="pi pi-inbox" />
                    </span>
                    <h3>Aún no hay documentos</h3>
                    <p>
                      Sube manuales, políticas o FAQs para que el agente responda con contexto propio. Luego reconstruye el índice
                      para dejarlos disponibles en el retrieval.
                    </p>
                    <button type="button" className="ds-btn ds-btn--outline" onClick={openPicker} disabled={uploading}>
                      <i className="pi pi-file-plus" aria-hidden="true" />
                      Subir primer documento
                    </button>
                  </div>
                ) : filteredDocs.length === 0 ? (
                  <div className="kb-empty kb-empty--compact">
                    <span className="kb-empty-icon" aria-hidden="true">
                      <i className="pi pi-filter-slash" />
                    </span>
                    <h3>Ningún documento coincide con los filtros</h3>
                    <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={resetFilters}>
                      Limpiar filtros
                    </button>
                  </div>
                ) : (
                  <ul className="km-docs-list" ref={docsListRef} aria-label="Documentos">
                    {pageDocs.map((doc) => {
                      const statusMeta = DOC_STATUS_META[doc.status] ?? { label: doc.status, tone: "muted" };
                      const isExpanded = expandedIds.has(doc.document_id);
                      const isConfirming = confirmDeleteId === doc.document_id;
                      const isDeleting = deletingId === doc.document_id;
                      const summary = (doc.learning_summary || "").trim();
                      const ext = fileExt(doc.filename);
                      const key = sourceKey(doc.filename);
                      const chunkCount = chunksBySource.get(key) ?? 0;
                      const isLinked = focusDoc === key || hoverDoc === key;
                      return (
                        <li
                          key={doc.document_id}
                          data-doc-key={key}
                          className={`km-doc${isLinked ? " is-linked" : ""}${isConfirming ? " is-confirming" : ""}${
                            doc.status === "failed" ? " is-failed" : ""
                          }`}
                          tabIndex={0}
                          aria-current={focusDoc === key ? "true" : undefined}
                          title={chunkCount > 0 ? "Clic para fijar sus fragmentos en el mapa" : undefined}
                          onMouseEnter={() => setHoverDoc(key)}
                          onMouseLeave={() => setHoverDoc(null)}
                          onFocus={() => setHoverDoc(key)}
                          onBlur={() => setHoverDoc(null)}
                          onClick={() => setFocusDoc((prev) => (prev === key ? null : key))}
                          onKeyDown={(event) => {
                            if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
                              event.preventDefault();
                              setFocusDoc((prev) => (prev === key ? null : key));
                            }
                          }}
                        >
                          <span className={`kb-file-icon kb-file-icon--${ext || "file"}`} aria-hidden="true">
                            <i className={fileIcon(doc.filename)} />
                          </span>
                          <div className="km-doc-copy">
                            <strong title={doc.filename}>{doc.filename}</strong>
                            <span className="km-doc-meta" title={`${typeLabel(doc.filename)} · subido ${formatDate(doc.created_at)}`}>
                              <b>{formatBytes(doc.size_bytes)}</b> · {sectionLabel(doc.operational_section)}
                            </span>
                          </div>
                          <span className={`ds-status ds-status--${statusMeta.tone}`}>
                            <span className="ds-status-dot" aria-hidden="true" />
                            {statusMeta.label}
                          </span>
                          <div className="km-doc-foot">
                            <span className="km-doc-chunks" title="Fragmentos de este documento en el índice actual">
                              <i className="pi pi-th-large" aria-hidden="true" />
                              {chunkCount > 0 ? `${chunkCount} fragmento${chunkCount === 1 ? "" : "s"}` : "Sin fragmentos"}
                            </span>
                            <div
                              className="km-doc-actions"
                              onClick={(event) => event.stopPropagation()}
                              onKeyDown={(event) => event.stopPropagation()}
                              role="group"
                              aria-label={`Acciones de ${doc.filename}`}
                            >
                              {isConfirming ? (
                                <>
                                  <span className="ds-mono-muted">¿Eliminar?</span>
                                  <button
                                    type="button"
                                    className="kb-act kb-act--danger-solid"
                                    onClick={() => void handleDelete(doc.document_id)}
                                    disabled={isDeleting}
                                  >
                                    {isDeleting ? <i className="pi pi-spin pi-spinner" aria-hidden="true" /> : null}
                                    {isDeleting ? "Eliminando" : "Confirmar"}
                                  </button>
                                  <button
                                    type="button"
                                    className="kb-act"
                                    onClick={() => setConfirmDeleteId(null)}
                                    disabled={isDeleting}
                                  >
                                    Cancelar
                                  </button>
                                </>
                              ) : (
                                <>
                                  <button
                                    type="button"
                                    className={`kb-act${isExpanded ? " is-active" : ""}`}
                                    onClick={() => toggleExpanded(doc.document_id)}
                                    aria-expanded={isExpanded}
                                    disabled={!summary && !doc.error_message}
                                    title={summary || doc.error_message ? undefined : "Este documento no tiene resumen de aprendizaje"}
                                  >
                                    <i className={isExpanded ? "pi pi-eye-slash" : "pi pi-eye"} aria-hidden="true" />
                                    {isExpanded ? "Ocultar" : "Ver resumen"}
                                  </button>
                                  <button
                                    type="button"
                                    className="kb-act kb-act--danger"
                                    onClick={() => setConfirmDeleteId(doc.document_id)}
                                    aria-label={`Eliminar ${doc.filename}`}
                                    title="Eliminar"
                                  >
                                    <i className="pi pi-trash" aria-hidden="true" />
                                  </button>
                                </>
                              )}
                            </div>
                          </div>
                          {isExpanded ? (
                            <div className="km-doc-summary" onClick={(event) => event.stopPropagation()} role="presentation">
                              {doc.error_message ? (
                                <p className="kb-summary-error">
                                  <i className="pi pi-exclamation-triangle" aria-hidden="true" /> {doc.error_message}
                                </p>
                              ) : null}
                              {summary ? (
                                <>
                                  <span className="ds-label">
                                    Resumen de aprendizaje
                                    {doc.summary_updated_at ? ` · ${formatDate(doc.summary_updated_at)}` : ""}
                                  </span>
                                  <p>{summary}</p>
                                </>
                              ) : null}
                            </div>
                          ) : null}
                        </li>
                      );
                    })}
                  </ul>
                )}

                {!showSkeleton && filteredDocs.length > 0 ? (
                  <footer className="km-docs-pager">
                    <p className="ds-mono-muted">
                      <strong>
                        {pageStart + 1}–{pageStart + pageDocs.length}
                      </strong>{" "}
                      de {filteredDocs.length}
                      {filtersActive ? ` (filtrados de ${docs.length})` : ""}
                    </p>
                    {pageCount > 1 ? (
                      <nav className="kb-pages" aria-label="Paginación de documentos">
                        <button type="button" onClick={() => setPage(currentPage - 1)} disabled={currentPage === 1} aria-label="Página anterior">
                          <i className="pi pi-angle-left" aria-hidden="true" />
                        </button>
                        <span className="ds-mono-muted">
                          {currentPage} / {pageCount}
                        </span>
                        <button
                          type="button"
                          onClick={() => setPage(currentPage + 1)}
                          disabled={currentPage === pageCount}
                          aria-label="Página siguiente"
                        >
                          <i className="pi pi-angle-right" aria-hidden="true" />
                        </button>
                      </nav>
                    ) : null}
                  </footer>
                ) : null}
              </section>
            </div>

            {/* Simulador */}
            <section className="ds-panel kb-panel kb-sim" aria-label="Prueba de búsqueda">
              <header className="kb-panel-head">
                <div className="kb-sim-title">
                  <span className="kb-sim-icon" aria-hidden="true">
                    <i className="pi pi-search" />
                  </span>
                  <div>
                    <h2>Prueba de búsqueda</h2>
                    <p className="ds-mono-muted">
                      Ejecuta una consulta real contra el agente con su índice actual. Queda registrada en Conversaciones.
                    </p>
                  </div>
                </div>
                <span className="ds-tag ds-tag--violet">top_k: {CHAT_TOP_K}</span>
              </header>

              <form className="kb-sim-form" onSubmit={(event) => void handleSimulate(event)}>
                <label className="kb-sim-input">
                  <i className="pi pi-question-circle" aria-hidden="true" />
                  <span className="kb-sr-only">Consulta de prueba</span>
                  <input
                    type="text"
                    value={simQuery}
                    onChange={(event) => setSimQuery(event.target.value)}
                    placeholder="Escribe una pregunta que el agente debería responder con sus documentos…"
                    disabled={simRunning}
                  />
                </label>
                <button type="submit" className="ds-btn ds-btn--primary" disabled={simRunning || !simQuery.trim()}>
                  <i className={simRunning ? "pi pi-spin pi-spinner" : "pi pi-play"} aria-hidden="true" />
                  {simRunning ? "Consultando…" : "Ejecutar prueba"}
                </button>
              </form>

              {simError ? (
                <div className="ds-alert ds-alert--danger" role="alert">
                  <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                  <div>
                    <strong>La consulta de prueba falló</strong>
                    <span>{simError}</span>
                    {/org_id o company_id/i.test(simError) ? (
                      <small className="kb-sim-hint">
                        La API de chat no recibió la organización de esta consulta (tu cuenta tiene varias). El mismo error afecta
                        al Playground: requiere que el cliente de la API envíe company_id en el cuerpo de la petición.
                      </small>
                    ) : null}
                  </div>
                </div>
              ) : null}

              {simRunning ? (
                <div className="kb-sim-result" aria-busy="true">
                  <span className="ds-skel ds-skel--title" />
                  <span className="ds-skel ds-skel--line" />
                  <span className="ds-skel ds-skel--short" />
                </div>
              ) : simResult ? (
                <div className="kb-sim-result" aria-live="polite">
                  <div className="kb-sim-meta">
                    {simResult.payload.route ? (
                      <span className="kb-chip" title={simResult.payload.route_reason ?? undefined}>
                        Ruta <strong>{simResult.payload.route}</strong>
                      </span>
                    ) : null}
                    {simResult.payload.response_mode ? (
                      <span className="kb-chip">
                        Modo <strong>{simResult.payload.response_mode}</strong>
                      </span>
                    ) : null}
                    {typeof simResult.payload.fallback_applied === "boolean" ? (
                      <span className={`kb-chip${simResult.payload.fallback_applied ? " kb-chip--warn" : " kb-chip--ok"}`}>
                        Fallback <strong>{simResult.payload.fallback_applied ? "aplicado" : "no"}</strong>
                      </span>
                    ) : null}
                    {simResult.payload.intent_label && simResult.payload.intent_label !== "unknown" ? (
                      <span className="kb-chip">
                        Intención <strong>{simResult.payload.intent_label}</strong>
                      </span>
                    ) : null}
                    {typeof simResult.payload.retrieval_min_score === "number" ? (
                      <span className="kb-chip" title="Umbral mínimo configurado para aceptar un fragmento (no es un puntaje de resultado)">
                        Umbral mínimo <strong>{simResult.payload.retrieval_min_score}</strong>
                      </span>
                    ) : null}
                    <span className="kb-chip" title="Tiempo total de ida y vuelta medido en el navegador">
                      Respuesta en <strong>{(simResult.elapsedMs / 1000).toLocaleString("es-CL", { maximumFractionDigits: 1 })} s</strong>
                    </span>
                  </div>

                  <div className="kb-sim-answer">
                    <span className="ds-label">Pregunta</span>
                    <p className="kb-sim-q">{simResult.query}</p>
                    <span className="ds-label">Respuesta del agente</span>
                    <p>{simResult.payload.answer}</p>
                    {simResult.payload.route_reason ? (
                      <p className="ds-mono-muted kb-sim-reason">route_reason: {simResult.payload.route_reason}</p>
                    ) : null}
                  </div>

                  <div className="kb-sim-sources">
                    <span className="ds-label">
                      Fuentes devueltas ({simResult.payload.sources?.length ?? 0})
                    </span>
                    {simResult.payload.sources && simResult.payload.sources.length > 0 ? (
                      <ul>
                        {simResult.payload.sources.map((source, index) => {
                          const match = docsByName.get(source.split("/").pop()?.toLowerCase() ?? "");
                          return (
                            <li key={`${source}-${index}`} className="kb-source">
                              <div className="kb-source-head">
                                <span className="ds-mono kb-text--cyan">#{index + 1}</span>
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
                                  ? `${sectionLabel(match.operational_section)} · ${formatBytes(match.size_bytes)} · ${typeLabel(match.filename)}`
                                  : "Fuente fuera de los documentos listados"}
                              </span>
                            </li>
                          );
                        })}
                      </ul>
                    ) : (
                      <div className="am-empty-inline">
                        <i className="pi pi-info-circle" aria-hidden="true" />
                        <span>La respuesta no citó documentos de la base de conocimiento.</span>
                      </div>
                    )}
                  </div>

                  <p className="am-note">
                    <i className="pi pi-info-circle" aria-hidden="true" /> Sesión {simResult.payload.session_id} ·{" "}
                    {formatDate(new Date(simResult.at).toISOString())}. La API no expone puntajes de similitud ni fragmentos por
                    consulta; se muestran las fuentes que el agente reportó.
                  </p>
                </div>
              ) : !simError ? (
                <div className="am-empty-inline">
                  <i className="pi pi-comment" aria-hidden="true" />
                  <span>Escribe una pregunta para ver la respuesta del agente y los documentos que utilizó como fuente.</span>
                </div>
              ) : null}
            </section>
          </section>
        </main>
      </div>
    </div>
  );
}
