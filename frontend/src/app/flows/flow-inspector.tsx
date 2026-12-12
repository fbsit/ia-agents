"use client";

import { COMMERCE_STAGES, COMMERCE_TOOLS, FIXED_GUARDS } from "./flow-commerce";
import { useState } from "react";
import Link from "next/link";
import { type ConnectionPayload, type SlackChannelPayload, tenantConnectionsHref } from "@/lib/connections-api";
import type { AgentPayload } from "@/lib/platform-api";
import { WORKSPACE_BY_TYPE, WORKSPACE_NODES } from "./flow-workspace";
import {
  IF_OPERATORS,
  STATUS_LABEL,
  connectorProvider,
  type FlowGraph,
  type FlowNode,
  type SkillInfo,
  type TraceEntry,
  formatMs,
  metaFor,
  prettyJson,
  upstreamNodes,
} from "./flow-model";

/* Campos que el ejecutor real devuelve por tipo (contrato del motor, no datos de ejemplo). */
const OUTPUT_FIELDS: Record<string, string[]> = {
  "trigger.chat": ["message", "channel", "session_id"],
  "trigger.webhook": [],
  "agent.rag": ["answer", "sources", "route", "intent_label", "response_mode"],
  "skill.http": ["status_code", "ok", "json", "text"],
  "skill.prompt": ["text"],
  "logic.if": ["result", "branch"],
  "logic.guardrail": ["passed", "text", "violations"],
  "logic.handoff": ["handoff", "reason"],
  "logic.end": [],
  "logic.policy": ["passed", "violations"],
  "trigger.gmail": ["message_id", "thread_id", "from", "to", "subject", "snippet", "body_text", "date", "labels"],
  "trigger.slack": ["text", "text_clean", "user", "channel", "ts", "thread_ts", "reply_thread_ts", "event_kind", "team_id"],
  "gmail.send": ["message_id", "thread_id", "mode", "to", "subject"],
  "gmail.reply": ["message_id", "thread_id", "mode", "to", "subject"],
  "gmail.search": ["count", "messages", "query"],
  "gmail.get": ["message_id", "thread_id", "from", "to", "subject", "body_text", "date", "labels"],
  "gmail.label": ["message_id", "labels", "added", "removed"],
  "slack.post_message": ["ok", "channel", "ts", "thread_ts"],
  "slack.reply_thread": ["ok", "channel", "ts", "thread_ts"],
  "slack.list_channels": ["count", "channels"],
  "slack.get_user": ["id", "name", "real_name", "email"],
  ...Object.fromEntries(WORKSPACE_NODES.map((spec) => [spec.type, spec.outputs])),
};

const TOOL_FIELD_TYPES = ["string", "number", "boolean", "enum"] as const;

/* Acciones de escritura que un flujo-herramienta puede declarar realizar (etiqueta de accion). */
const WRITE_ACTIONS: Array<{ value: string; label: string }> = [
  { value: "gmail.send", label: "Gmail · Enviar correo" },
  { value: "gmail.reply", label: "Gmail · Responder correo" },
  { value: "gmail.label", label: "Gmail · Etiquetar correo" },
  { value: "slack.post_message", label: "Slack · Publicar mensaje" },
  { value: "slack.reply_thread", label: "Slack · Responder en hilo" },
  { value: "google.calendar.create_event", label: "Calendar · Crear evento" },
  { value: "google.calendar.update_event", label: "Calendar · Actualizar evento" },
  { value: "google.calendar.cancel_event", label: "Calendar · Cancelar evento" },
  { value: "google.drive.create_text_file", label: "Drive · Crear archivo" },
  { value: "google.sheets.append_rows", label: "Sheets · Agregar filas" },
  { value: "google.sheets.update_range", label: "Sheets · Actualizar rango" },
];
type ToolField = { name: string; type: string; required: boolean; description: string; enum?: string[] };

const SLACK_EVENTS: Array<{ value: string; label: string }> = [
  { value: "app_mention", label: "Mención al bot (@app)" },
  { value: "message", label: "Mensaje en canal" },
  { value: "direct_message", label: "Mensaje directo al bot" },
];

function listOf(value: unknown): string[] {
  if (Array.isArray(value)) {
    return value.map(String).filter((item) => item.trim());
  }
  if (typeof value === "string") {
    return value
      .split(/[,\n]/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return [];
}

type Props = {
  node: FlowNode;
  graph: FlowGraph;
  agents: AgentPayload[];
  skills: SkillInfo[];
  /** Conexiones Gmail/Slack del tenant (fase 16). */
  connections?: ConnectionPayload[];
  /** Tenant del flujo (enlace a su pestaña Conexiones). */
  orgId?: string | null;
  /** Lista real de canales de Slack de una conexión (via platform-api). */
  loadSlackChannels?: (connectionId: string) => Promise<SlackChannelPayload[]>;
  lastEntry: TraceEntry | null;
  lastOutputs: Record<string, unknown>;
  readOnly: boolean;
  testing: boolean;
  saving: boolean;
  dirty: boolean;
  onConfigChange: (config: Record<string, unknown>) => void;
  onRename: (name: string) => void;
  onDelete: () => void;
  onDuplicate: () => void;
  onTest: () => void;
  onSave: () => void;
  onClose?: () => void;
};

type Variable = { value: string; label: string };

function buildVariables(graph: FlowGraph, node: FlowNode, lastOutputs: Record<string, unknown>): Variable[] {
  const vars: Variable[] = [];
  const direct = graph.edges.filter((edge) => edge.target === node.id).map((edge) => graph.nodes.find((item) => item.id === edge.source));
  const directFields = new Set<string>();
  direct.forEach((source) => {
    if (source) {
      (OUTPUT_FIELDS[source.type] ?? []).forEach((field) => directFields.add(field));
      const real = lastOutputs[source.id];
      if (real && typeof real === "object" && !Array.isArray(real)) {
        Object.keys(real as Record<string, unknown>).forEach((field) => directFields.add(field));
      }
    }
  });
  vars.push({ value: "$input", label: "$input (salida del nodo anterior)" });
  [...directFields].forEach((field) => vars.push({ value: `$input.${field}`, label: `$input.${field}` }));
  upstreamNodes(graph, node.id).forEach((source) => {
    const ref = `$node['${source.name.replace(/'/g, "\\'")}'].output`;
    vars.push({ value: ref, label: ref });
    const fields = new Set(OUTPUT_FIELDS[source.type] ?? []);
    const real = lastOutputs[source.id];
    if (real && typeof real === "object" && !Array.isArray(real)) {
      Object.keys(real as Record<string, unknown>).forEach((field) => fields.add(field));
    }
    fields.forEach((field) => vars.push({ value: `${ref}.${field}`, label: `${ref}.${field}` }));
  });
  vars.push({ value: "$execution.input", label: "$execution.input (entrada de la ejecución)" });
  return vars;
}

function TemplateField({
  id,
  label,
  hint,
  value,
  onChange,
  variables,
  multiline,
  readOnly,
  placeholder,
}: {
  id: string;
  label: string;
  hint?: string;
  value: string;
  onChange: (value: string) => void;
  variables: Variable[];
  multiline?: boolean;
  readOnly: boolean;
  placeholder?: string;
}) {
  return (
    <div className="fl-field">
      <div className="fl-field-row">
        <label htmlFor={id} className="fl-field-label">
          {label}
        </label>
        {!readOnly && variables.length > 0 ? (
          <select
            className="fl-var-select"
            aria-label={`Insertar variable en ${label}`}
            value=""
            onChange={(event) => {
              const expression = `{{ ${event.target.value} }}`;
              onChange(value.trim() ? `${value}${value.endsWith(" ") ? "" : " "}${expression}` : expression);
            }}
          >
            <option value="">+ Variable</option>
            {variables.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        ) : null}
      </div>
      {multiline ? (
        <textarea
          id={id}
          className="fl-input fl-input--code"
          rows={3}
          value={value}
          readOnly={readOnly}
          spellCheck={false}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          id={id}
          className="fl-input fl-input--mono"
          value={value}
          readOnly={readOnly}
          spellCheck={false}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
      {hint ? <p className="fl-hint">{hint}</p> : null}
    </div>
  );
}

function str(value: unknown): string {
  if (value === undefined || value === null) {
    return "";
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}

function num(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

export function FlowInspector({
  node,
  graph,
  agents,
  skills,
  connections = [],
  orgId = null,
  loadSlackChannels,
  lastEntry,
  lastOutputs,
  readOnly,
  testing,
  saving,
  dirty,
  onConfigChange,
  onRename,
  onDelete,
  onDuplicate,
  onTest,
  onSave,
  onClose,
}: Props) {
  const meta = metaFor(node.type);
  const config = node.config;
  const variables = buildVariables(graph, node, lastOutputs);
  const [nameDraft, setNameDraft] = useState(node.name);
  const [newParam, setNewParam] = useState("");
  const [outputTab, setOutputTab] = useState<"output" | "input" | "error">("output");
  const [endDraft, setEndDraft] = useState(() => (typeof config.response === "string" ? config.response : prettyJson(config.response)));
  const [channels, setChannels] = useState<SlackChannelPayload[] | null>(null);
  const [channelsState, setChannelsState] = useState<{ loading: boolean; error: string }>({ loading: false, error: "" });
  const [blocksDraft, setBlocksDraft] = useState(() => (typeof config.blocks === "string" ? config.blocks : prettyJson(config.blocks)));

  const set = (key: string, value: unknown) => onConfigChange({ ...config, [key]: value });
  const fieldId = (key: string) => `fl-${node.id}-${key}`;

  const commitName = () => {
    const clean = nameDraft.trim();
    if (!clean || clean === node.name) {
      setNameDraft(node.name);
      return;
    }
    onRename(clean);
  };

  /* -------- Secciones por tipo -------- */

  const renderAgent = () => {
    const agentId = str(config.agent_id);
    const agent = agents.find((item) => item.agent_id === agentId);
    return (
      <section className="fl-insp-section">
        <span className="ds-label">Agente de la organización</span>
        <select id={fieldId("agent")} className="fl-input" value={agentId} disabled={readOnly} onChange={(event) => set("agent_id", event.target.value)}>
          <option value="">Selecciona un agente</option>
          {agents.map((item) => (
            <option key={item.agent_id} value={item.agent_id}>
              {item.name}
            </option>
          ))}
          {agentId && !agent ? <option value={agentId}>Agente no disponible ({agentId.slice(0, 8)})</option> : null}
        </select>
        {agent ? (
          <p className="fl-hint">
            {agent.documents_count} documento(s) · índice {agent.indexed_at ? "construido" : "sin construir"} · {agent.rag_backend}
          </p>
        ) : null}
        <TemplateField
          id={fieldId("message")}
          label="Mensaje para el agente"
          value={str(config.message)}
          onChange={(value) => set("message", value)}
          variables={variables}
          multiline
          readOnly={readOnly}
        />
      </section>
    );
  };

  const renderSkill = () => {
    const skillId = str(config.skill_id);
    const info = skills.find((item) => item.skill.skill_id === skillId);
    const mapping = (config.mapping && typeof config.mapping === "object" ? config.mapping : {}) as Record<string, unknown>;
    const schemaNames = new Set(info?.params.map((param) => param.name) ?? []);
    const extra = Object.keys(mapping).filter((key) => !schemaNames.has(key));
    const setMapping = (key: string, value: string) => set("mapping", { ...mapping, [key]: value });
    const removeMapping = (key: string) => {
      const next = { ...mapping };
      delete next[key];
      set("mapping", next);
    };
    const definition = info?.definition ?? null;
    return (
      <>
        <section className="fl-insp-section">
          <span className="ds-label">Skill publicada</span>
          <select
            id={fieldId("skill")}
            className="fl-input"
            value={skillId}
            disabled={readOnly}
            onChange={(event) => {
              const next = skills.find((item) => item.skill.skill_id === event.target.value);
              const nextMapping: Record<string, string> = {};
              next?.params.forEach((param) => {
                nextMapping[param.name] = typeof mapping[param.name] === "string" ? (mapping[param.name] as string) : "";
              });
              onConfigChange({ ...config, skill_id: event.target.value, mapping: nextMapping });
            }}
          >
            <option value="">Selecciona una skill</option>
            {skills.map((item) => (
              <option key={item.skill.skill_id} value={item.skill.skill_id} disabled={!item.executable}>
                {item.skill.name}
                {item.skill.status !== "published" ? " (borrador)" : item.kind === "other" ? " (tipo no ejecutable)" : ` · ${item.kind}`}
              </option>
            ))}
          </select>
          {info ? (
            <>
              {info.skill.description ? <p className="fl-hint">{info.skill.description}</p> : null}
              {info.kind === "http" && definition ? (
                <p className="fl-endpoint ds-mono">
                  <span className="fl-method">{str(definition.method || "GET").toUpperCase()}</span>
                  <span title={str(definition.url)}>{str(definition.url)}</span>
                </p>
              ) : null}
              <p className="fl-hint">
                {info.skill.published_version ? `Versión publicada v${info.skill.published_version}` : "Sin versión publicada"}
                {info.skill.status !== "published" ? " · publícala en Skills para ejecutarla" : ""}
              </p>
            </>
          ) : skillId ? (
            <p className="fl-hint fl-hint--warn">La skill seleccionada ya no existe en el catálogo.</p>
          ) : null}
        </section>

        <section className="fl-insp-section">
          <div className="fl-section-head">
            <span className="ds-label">Mapeo de variables</span>
            {!readOnly ? (
              <span className="fl-add-param">
                <input
                  className="fl-input fl-input--sm fl-input--mono"
                  placeholder="parametro"
                  value={newParam}
                  aria-label="Nombre del parámetro nuevo"
                  onChange={(event) => setNewParam(event.target.value.replace(/[^A-Za-z0-9_]/g, ""))}
                />
                <button
                  type="button"
                  className="fl-link-btn"
                  disabled={!newParam || newParam in mapping}
                  onClick={() => {
                    setMapping(newParam, "");
                    setNewParam("");
                  }}
                >
                  <i className="pi pi-plus" aria-hidden="true" /> Añadir
                </button>
              </span>
            ) : null}
          </div>
          {info && info.params.length === 0 && extra.length === 0 ? <p className="fl-hint">La skill no declara parámetros en input_schema.</p> : null}
          {(info?.params ?? []).map((param) => (
            <div key={param.name} className="fl-map-row">
              <div className="fl-map-head">
                <span className="fl-map-name ds-mono">{param.name}</span>
                <span className={`fl-map-type${param.required ? " is-required" : ""}`}>
                  {param.type}
                  {param.required ? " · requerido" : ""}
                  {param.enumValues.length > 0 ? ` · ${param.enumValues.join(" | ")}` : ""}
                </span>
              </div>
              <TemplateField
                id={fieldId(`map-${param.name}`)}
                label={param.description || "Valor"}
                value={str(mapping[param.name])}
                onChange={(value) => setMapping(param.name, value)}
                variables={variables}
                readOnly={readOnly}
                placeholder="{{ $input.campo }} o valor fijo"
              />
            </div>
          ))}
          {extra.map((key) => (
            <div key={key} className="fl-map-row">
              <div className="fl-map-head">
                <span className="fl-map-name ds-mono">{key}</span>
                <span className="fl-map-type">fuera del esquema</span>
                {!readOnly ? (
                  <button type="button" className="fl-icon-btn fl-icon-btn--sm" aria-label={`Quitar ${key}`} onClick={() => removeMapping(key)}>
                    <i className="pi pi-times" aria-hidden="true" />
                  </button>
                ) : null}
              </div>
              <TemplateField
                id={fieldId(`map-${key}`)}
                label="Valor"
                value={str(mapping[key])}
                onChange={(value) => setMapping(key, value)}
                variables={variables}
                readOnly={readOnly}
              />
            </div>
          ))}
        </section>
      </>
    );
  };

  const renderIf = () => {
    const op = str(config.op) || "==";
    const unary = IF_OPERATORS.find((item) => item.value === op)?.unary ?? false;
    return (
      <section className="fl-insp-section">
        <span className="ds-label">Condición</span>
        <TemplateField id={fieldId("left")} label="Valor a evaluar" value={str(config.left)} onChange={(value) => set("left", value)} variables={variables} readOnly={readOnly} />
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("op")}>
            Operador
          </label>
          <select id={fieldId("op")} className="fl-input" value={op} disabled={readOnly} onChange={(event) => set("op", event.target.value)}>
            {IF_OPERATORS.map((item) => (
              <option key={item.value} value={item.value}>
                {item.value} · {item.label}
              </option>
            ))}
          </select>
        </div>
        {!unary ? (
          <TemplateField id={fieldId("right")} label="Comparar con" value={str(config.right)} onChange={(value) => set("right", value)} variables={variables} readOnly={readOnly} />
        ) : null}
        <p className="fl-hint">Si se cumple sigue por la salida Verdadero; si no, por Falso. La rama no tomada queda omitida.</p>
      </section>
    );
  };

  const renderGuardrail = () => {
    const terms = Array.isArray(config.forbidden_terms) ? config.forbidden_terms.map(String) : [];
    return (
      <section className="fl-insp-section">
        <span className="ds-label">Reglas del guardrail</span>
        <TemplateField id={fieldId("text")} label="Texto a validar" value={str(config.text)} onChange={(value) => set("text", value)} variables={variables} readOnly={readOnly} />
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("max")}>
            Longitud máxima (caracteres, 0 = sin límite)
          </label>
          <input
            id={fieldId("max")}
            type="number"
            min={0}
            className="fl-input fl-input--mono"
            value={num(config.max_length, 0)}
            readOnly={readOnly}
            onChange={(event) => set("max_length", Math.max(0, Number(event.target.value) || 0))}
          />
        </div>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("terms")}>
            Términos prohibidos (uno por línea)
          </label>
          <textarea
            id={fieldId("terms")}
            className="fl-input fl-input--code"
            rows={3}
            value={terms.join("\n")}
            readOnly={readOnly}
            onChange={(event) => set("forbidden_terms", event.target.value.split("\n"))}
          />
        </div>
        <label className="fl-check">
          <input type="checkbox" checked={config.require_non_empty !== false} disabled={readOnly} onChange={(event) => set("require_non_empty", event.target.checked)} />
          Exigir texto no vacío
        </label>
        <label className="fl-check">
          <input type="checkbox" checked={config.require_sources === true} disabled={readOnly} onChange={(event) => set("require_sources", event.target.checked)} />
          Exigir fuentes recuperadas del agente
        </label>
        {config.require_sources === true ? (
          <TemplateField id={fieldId("sources")} label="Fuentes" value={str(config.sources)} onChange={(value) => set("sources", value)} variables={variables} readOnly={readOnly} />
        ) : null}
        <p className="fl-hint">Si alguna regla falla, el nodo queda Bloqueado y la rama se detiene.</p>
      </section>
    );
  };

  const renderHandoff = () => (
    <section className="fl-insp-section">
      <span className="ds-label">Derivación</span>
      <TemplateField id={fieldId("reason")} label="Motivo" value={str(config.reason)} onChange={(value) => set("reason", value)} variables={variables} multiline readOnly={readOnly} />
      <p className="fl-hint">Marca la ejecución como derivada a una persona y detiene el flujo.</p>
    </section>
  );

  const renderEnd = () => {
    let parsedOk = true;
    if (endDraft.trim().startsWith("{")) {
      try {
        JSON.parse(endDraft);
      } catch {
        parsedOk = false;
      }
    }
    return (
      <section className="fl-insp-section">
        <span className="ds-label">Respuesta de la ejecución</span>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("response")}>
            Plantilla (texto o JSON con variables; vacío = salida del nodo anterior)
          </label>
          <textarea
            id={fieldId("response")}
            className="fl-input fl-input--code"
            rows={5}
            value={endDraft}
            readOnly={readOnly}
            spellCheck={false}
            onChange={(event) => {
              const text = event.target.value;
              setEndDraft(text);
              if (text.trim().startsWith("{")) {
                try {
                  set("response", JSON.parse(text));
                } catch {
                  /* se guarda cuando el JSON sea valido */
                }
              } else {
                set("response", text);
              }
            }}
          />
          {!parsedOk ? <p className="fl-hint fl-hint--warn">JSON no válido: se mantiene la última versión válida.</p> : null}
        </div>
      </section>
    );
  };

  const renderTrigger = () => (
    <section className="fl-insp-section">
      <span className="ds-label">Disparador</span>
      {node.type === "trigger.chat" ? (
        <>
          <div className="fl-field">
            <label className="fl-field-label" htmlFor={fieldId("channel")}>
              Canal por defecto (si la entrada no trae channel)
            </label>
            <select id={fieldId("channel")} className="fl-input" value={str(config.channel) || "web"} disabled={readOnly} onChange={(event) => set("channel", event.target.value)}>
              <option value="web">web</option>
              <option value="whatsapp">whatsapp</option>
              <option value="flow">flow</option>
            </select>
          </div>
          <p className="fl-hint">Requiere input.message. Salida: message, channel y session_id si viene en la entrada.</p>
        </>
      ) : (
        <p className="fl-hint">La salida es el payload JSON completo de la ejecución (POST /flows/&#123;id&#125;/execute o la entrada de depuración).</p>
      )}
    </section>
  );


  /* -------- Conectores Gmail / Slack (fase 16) -------- */

  const provider = connectorProvider(node.type);
  const providerLabel = provider === "slack" ? "Slack" : "Google Workspace";
  const usable = connections.filter((item) => item.provider === provider && item.status !== "revoked");
  const connectionId = str(config.connection_id);
  const selectedConnection = connections.find((item) => item.connection_id === connectionId) ?? null;

  const fetchChannels = async () => {
    if (!loadSlackChannels || !connectionId) {
      return;
    }
    setChannelsState({ loading: true, error: "" });
    try {
      setChannels(await loadSlackChannels(connectionId));
      setChannelsState({ loading: false, error: "" });
    } catch (exc) {
      setChannelsState({ loading: false, error: exc instanceof Error ? exc.message : "No se pudieron listar los canales" });
    }
  };

  const renderConnection = () => (
    <section className="fl-insp-section">
      <span className="ds-label">Conexión de {providerLabel}</span>
      <select
        id={fieldId("connection")}
        className="fl-input"
        value={connectionId}
        disabled={readOnly}
        aria-label={`Conexión de ${providerLabel}`}
        onChange={(event) => {
          setChannels(null);
          set("connection_id", event.target.value);
        }}
      >
        <option value="">Selecciona una cuenta</option>
        {usable.map((item) => (
          <option key={item.connection_id} value={item.connection_id}>
            {item.account_label}
            {item.status === "error" ? " (con error)" : ""}
          </option>
        ))}
        {connectionId && !selectedConnection ? <option value={connectionId}>Conexión no disponible ({connectionId.slice(0, 12)})</option> : null}
      </select>
      {usable.length === 0 ? (
        <p className="fl-hint fl-hint--warn">
          Esta organización no tiene cuentas de {providerLabel} conectadas. <Link href={tenantConnectionsHref(orgId)}>Conectar en Tenant &gt; Conexiones</Link>
        </p>
      ) : selectedConnection?.status === "error" ? (
        <p className="fl-hint fl-hint--warn">{selectedConnection.last_error ?? "La conexión tiene un error; pruébala en Conexiones."}</p>
      ) : null}
    </section>
  );

  const field = (key: string, label: string, options: { multiline?: boolean; hint?: string; placeholder?: string } = {}) => (
    <TemplateField
      id={fieldId(key)}
      label={label}
      hint={options.hint}
      value={str(config[key])}
      onChange={(value) => set(key, value)}
      variables={variables}
      multiline={options.multiline}
      readOnly={readOnly}
      placeholder={options.placeholder}
    />
  );

  const selectField = (key: string, label: string, choices: Array<{ value: string; label: string }>, fallback: string) => (
    <div className="fl-field">
      <label className="fl-field-label" htmlFor={fieldId(key)}>
        {label}
      </label>
      <select id={fieldId(key)} className="fl-input" value={str(config[key]) || fallback} disabled={readOnly} onChange={(event) => set(key, event.target.value)}>
        {choices.map((item) => (
          <option key={item.value} value={item.value}>
            {item.label}
          </option>
        ))}
      </select>
    </div>
  );

  const numberField = (key: string, label: string, fallback: number, min: number, max: number) => (
    <div className="fl-field">
      <label className="fl-field-label" htmlFor={fieldId(key)}>
        {label}
      </label>
      <input
        id={fieldId(key)}
        type="number"
        min={min}
        max={max}
        className="fl-input fl-input--mono"
        value={num(config[key], fallback)}
        readOnly={readOnly}
        onChange={(event) => set(key, Math.max(min, Math.min(max, Number(event.target.value) || min)))}
      />
    </div>
  );

  const listField = (key: string, label: string, hint?: string) => (
    <div className="fl-field">
      <label className="fl-field-label" htmlFor={fieldId(key)}>
        {label}
      </label>
      <input
        id={fieldId(key)}
        className="fl-input fl-input--mono"
        value={listOf(config[key]).join(", ")}
        readOnly={readOnly}
        spellCheck={false}
        onChange={(event) => set(key, listOf(event.target.value))}
      />
      {hint ? <p className="fl-hint">{hint}</p> : null}
    </div>
  );

  const channelPicker = (key: string, label: string, allowTemplate: boolean) => {
    const current = str(config[key]);
    return (
      <div className="fl-field">
        <div className="fl-field-row">
          <label className="fl-field-label" htmlFor={fieldId(key)}>
            {label}
          </label>
          {!readOnly ? (
            <button type="button" className="fl-link-btn" disabled={!connectionId || channelsState.loading} onClick={() => void fetchChannels()}>
              <i className={channelsState.loading ? "pi pi-spin pi-spinner" : "pi pi-refresh"} aria-hidden="true" /> {channels ? "Actualizar canales" : "Cargar canales"}
            </button>
          ) : null}
        </div>
        {channels ? (
          <select
            className="fl-input"
            aria-label="Canales de Slack"
            value={channels.some((item) => item.id === current) ? current : ""}
            disabled={readOnly}
            onChange={(event) => event.target.value && set(key, event.target.value)}
          >
            <option value="">{channels.length === 0 ? "El bot no ve canales" : "Elegir canal de la lista"}</option>
            {channels.map((item) => (
              <option key={item.id} value={item.id}>
                #{item.name}
                {item.is_private ? " (privado)" : ""}
                {item.is_member ? "" : " · el bot no es miembro"}
              </option>
            ))}
          </select>
        ) : null}
        <TemplateField
          id={fieldId(key)}
          label={allowTemplate ? "ID, #nombre o variable" : "ID o #nombre"}
          value={current}
          onChange={(value) => set(key, value)}
          variables={allowTemplate ? variables : []}
          readOnly={readOnly}
          placeholder="C0123ABCD o #soporte"
        />
        {channelsState.error ? <p className="fl-hint fl-hint--warn">{channelsState.error}</p> : null}
      </div>
    );
  };

  const renderConnectorConfig = () => {
    switch (node.type) {
      case "trigger.gmail":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Correos que disparan el flujo</span>
            {field("query", "Filtro de búsqueda de Gmail", { placeholder: "is:unread from:cliente@dominio.cl", hint: "Misma sintaxis que el buscador de Gmail. Vacío = todo correo nuevo de la bandeja." })}
            {listField("labels", "Etiquetas requeridas (separadas por coma)", "Ej.: INBOX, IMPORTANT o el nombre exacto de una etiqueta.")}
            <p className="fl-hint">
              Al publicar, el motor guarda el punto actual del historial (sin reprocesar correos antiguos) y consulta solo los cambios con una llamada liviana por
              intervalo. Cada correo nuevo que cumpla el filtro ejecuta el flujo una vez. Salida: from, subject, snippet, body_text, message_id, thread_id, date.
            </p>
          </section>
        );
      case "trigger.slack": {
        const events = listOf(config.events);
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Eventos que disparan el flujo</span>
            {SLACK_EVENTS.map((item) => (
              <label key={item.value} className="fl-check">
                <input
                  type="checkbox"
                  checked={events.includes(item.value)}
                  disabled={readOnly}
                  onChange={(event) => set("events", event.target.checked ? [...events, item.value] : events.filter((value) => value !== item.value))}
                />
                {item.label}
              </label>
            ))}
            {channelPicker("channel_pick", "Agregar canal al filtro", false)}
            {str(config.channel_pick) ? (
              <button
                type="button"
                className="fl-link-btn"
                disabled={readOnly}
                onClick={() => {
                  const pick = str(config.channel_pick);
                  const next = { ...config, channels: Array.from(new Set([...listOf(config.channels), pick])) };
                  delete (next as Record<string, unknown>).channel_pick;
                  onConfigChange(next);
                }}
              >
                <i className="pi pi-plus" aria-hidden="true" /> Agregar {str(config.channel_pick)} al filtro
              </button>
            ) : null}
            {listField("channels", "Canales (IDs, vacío = todos)", "Los mensajes directos no se filtran por canal.")}
            {field("text_contains", "Solo si el texto contiene (opcional)")}
            <p className="fl-hint">
              Slack envía cada evento firmado al AI Engine; se ignoran reintentos duplicados y mensajes de bots. Salida: text, text_clean (sin la mención), user, channel, ts,
              thread_ts y reply_thread_ts (para responder en el hilo).
            </p>
          </section>
        );
      }
      case "gmail.send":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Correo</span>
            {field("to", "Para", { placeholder: "cliente@dominio.cl o {{ $input.from }}" })}
            {field("cc", "CC (opcional)")}
            {field("subject", "Asunto", { hint: "Si respondes a un mensaje y lo dejas vacío se usa Re: asunto original." })}
            {field("body", "Cuerpo", { multiline: true })}
            {selectField("body_format", "Formato del cuerpo", [{ value: "text", label: "Texto plano" }, { value: "html", label: "HTML" }], "text")}
            {field("reply_to_message_id", "Responder en el hilo de (message_id, opcional)", { hint: "Agrega In-Reply-To / References y el threadId del correo original." })}
            {selectField("mode", "Acción", [{ value: "send", label: "Enviar" }, { value: "draft", label: "Crear borrador (revisión humana)" }], "send")}
          </section>
        );
      case "gmail.reply":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Respuesta</span>
            {field("message_id", "message_id del correo a responder")}
            {field("body", "Cuerpo", { multiline: true })}
            {selectField("body_format", "Formato del cuerpo", [{ value: "text", label: "Texto plano" }, { value: "html", label: "HTML" }], "text")}
            <label className="fl-check">
              <input type="checkbox" checked={config.reply_all === true} disabled={readOnly} onChange={(event) => set("reply_all", event.target.checked)} />
              Responder a todos (To y CC originales)
            </label>
            {selectField("mode", "Acción", [{ value: "send", label: "Enviar" }, { value: "draft", label: "Crear borrador (revisión humana)" }], "send")}
          </section>
        );
      case "gmail.search":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Búsqueda</span>
            {field("query", "Consulta de Gmail", { placeholder: "is:unread newer_than:1d" })}
            {numberField("max_results", "Máximo de resultados (1 a 50)", 10, 1, 50)}
            <label className="fl-check">
              <input type="checkbox" checked={config.include_body === true} disabled={readOnly} onChange={(event) => set("include_body", event.target.checked)} />
              Incluir cuerpo en texto (recortado)
            </label>
            {config.include_body === true ? numberField("body_max_chars", "Caracteres de cuerpo por correo", 1500, 200, 8000) : null}
          </section>
        );
      case "gmail.get":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Correo a leer</span>
            {field("message_id", "message_id")}
            {numberField("body_max_chars", "Caracteres máximos del cuerpo", 8000, 200, 20000)}
          </section>
        );
      case "gmail.label":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Etiquetas</span>
            {field("message_id", "message_id")}
            {listField("add_labels", "Agregar etiquetas", "Nombre de la etiqueta o del sistema (STARRED, IMPORTANT...).")}
            {listField("remove_labels", "Quitar etiquetas")}
            {selectField("mark_as", "Estado de lectura", [{ value: "", label: "Sin cambios" }, { value: "read", label: "Marcar como leído" }, { value: "unread", label: "Marcar como no leído" }], "")}
          </section>
        );
      case "slack.post_message":
      case "slack.reply_thread":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Mensaje</span>
            {channelPicker("channel", "Canal", true)}
            {field("text", "Texto", { multiline: true, hint: "Admite formato mrkdwn de Slack." })}
            {field("thread_ts", node.type === "slack.reply_thread" ? "thread_ts del hilo" : "thread_ts (opcional, responde en un hilo)")}
            {node.type === "slack.post_message" ? (
              <div className="fl-field">
                <label className="fl-field-label" htmlFor={fieldId("blocks")}>
                  Bloques (JSON opcional, Block Kit)
                </label>
                <textarea
                  id={fieldId("blocks")}
                  className="fl-input fl-input--code"
                  rows={3}
                  value={blocksDraft}
                  readOnly={readOnly}
                  spellCheck={false}
                  onChange={(event) => {
                    setBlocksDraft(event.target.value);
                    set("blocks", event.target.value);
                  }}
                />
              </div>
            ) : null}
          </section>
        );
      case "slack.list_channels":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Canales</span>
            {field("query", "Filtrar por nombre (opcional)")}
          </section>
        );
      case "slack.get_user":
        return (
          <section className="fl-insp-section">
            <span className="ds-label">Usuario</span>
            {field("user_id", "user_id de Slack")}
          </section>
        );
      default: {
        const spec = WORKSPACE_BY_TYPE[node.type];
        if (!spec) {
          return null;
        }
        return (
          <section className="fl-insp-section">
            <span className="ds-label">
              {spec.label} · {spec.sideEffect === "write" ? "escribe en Google" : "solo lectura"}
            </span>
            {spec.fields.map((item) =>
              item.type === "boolean" ? (
                <label key={item.name} className="fl-check">
                  <input type="checkbox" checked={config[item.name] === true} disabled={readOnly} onChange={(event) => set(item.name, event.target.checked)} />
                  {item.label}
                </label>
              ) : item.type === "list" ? (
                <div key={item.name}>{listField(item.name, item.label)}</div>
              ) : (
                <div key={item.name}>{field(item.name, `${item.label}${item.required ? " *" : ""}`, { multiline: item.multiline, placeholder: item.placeholder })}</div>
              ),
            )}
            <p className="fl-hint">
              Usa la cuenta de Google del tenant elegida arriba. Si la cuenta no otorgó permiso de {spec.family === "calendar" ? "Calendar" : spec.family === "drive" ? "Drive" : "Sheets"}, el
              nodo falla con un aviso para ampliar permisos en Tenant &gt; Conexiones.
            </p>
          </section>
        );
      }
    }
  };

  const renderPolicy = () => (
    <section className="fl-insp-section">
      <span className="ds-label">Política de la acción</span>
      {listField("required", "Campos requeridos (de la entrada)")}
      <div className="fl-field">
        <label className="fl-field-label" htmlFor={fieldId("max_length")}>
          Largo máximo de textos (0 = sin límite)
        </label>
        <input
          id={fieldId("max_length")}
          type="number"
          min={0}
          className="fl-input fl-input--mono"
          value={num(config.max_length, 0)}
          readOnly={readOnly}
          onChange={(event) => set("max_length", Math.max(0, Number(event.target.value) || 0))}
        />
      </div>
      {listField("recipient_fields", "Campos con destinatarios", "Ej.: to, cc, attendees")}
      {listField("allowed_recipients", "Destinatarios permitidos (vacío = cualquiera)", "Dominios (@empresa.cl) o correos exactos.")}
      <div className="fl-field">
        <label className="fl-field-label" htmlFor={fieldId("max_recipients")}>
          Máximo de destinatarios
        </label>
        <input
          id={fieldId("max_recipients")}
          type="number"
          min={0}
          className="fl-input fl-input--mono"
          value={num(config.max_recipients, 0)}
          readOnly={readOnly}
          onChange={(event) => set("max_recipients", Math.max(0, Number(event.target.value) || 0))}
        />
      </div>
      <p className="fl-hint">Si algo no cumple, el nodo queda Bloqueado y la acción no se ejecuta. Los límites del agente (Herramientas) se aplican además, antes de pedir confirmación.</p>
    </section>
  );

  const renderCommerceStage = () => {
    const key = str(config.stage);
    const meta = COMMERCE_STAGES[key];
    if (!meta) {
      return <p className="fl-field-label">Etapa desconocida: {key}</p>;
    }
    const slots = Array.isArray(config.required_slots) ? (config.required_slots as string[]) : [];
    const guards = (config.guards && typeof config.guards === "object" ? config.guards : {}) as Record<string, boolean>;
    const behavior = (config.channel_behavior && typeof config.channel_behavior === "object" ? config.channel_behavior : {}) as Record<string, string>;
    return (
      <section className="fl-insp-section" data-testid="commerce-stage-inspector">
        <span className="ds-label">Etapa de compra · {meta.label}</span>
        <p className="fl-field-label">
          Esta configuración la lee el motor de compra al publicar el flujo.{meta.capability ? ` Requiere la capacidad ${meta.capability} de la tienda (si no la tiene, se apaga sola).` : ""}
        </p>
        <label className="fl-field-label">
          <input type="checkbox" checked={config.enabled !== false} disabled={readOnly || meta.mandatory} onChange={(event) => set("enabled", event.target.checked)} /> Etapa activa
          {meta.mandatory ? " (obligatoria)" : ""}
        </label>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("stage_tool")}>Herramienta canónica</label>
          <select id={fieldId("stage_tool")} className="fl-input" value={str(config.tool)} disabled={readOnly} onChange={(event) => set("tool", event.target.value)}>
            {COMMERCE_TOOLS.map((tool) => (
              <option key={tool} value={tool}>{tool || "Sin herramienta"}</option>
            ))}
          </select>
        </div>
        {meta.slots.length ? (
          <div className="fl-field">
            <span className="fl-field-label">Datos que pide (slots)</span>
            {meta.slots.map((slot) => (
              <label key={slot} className="fl-field-label">
                <input type="checkbox" checked={slots.includes(slot)} disabled={readOnly}
                  onChange={(event) => set("required_slots", event.target.checked ? [...slots, slot] : slots.filter((item) => item !== slot))} /> {slot}
              </label>
            ))}
          </div>
        ) : null}
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("stage_message")}>Mensaje propio (opcional; {"{respuesta}"} incluye la respuesta del motor)</label>
          <textarea id={fieldId("stage_message")} className="fl-input fl-input--code" rows={3} value={str(config.message)} readOnly={readOnly} onChange={(event) => set("message", event.target.value)} />
        </div>
        {key === "document" ? (
          <div className="fl-field">
            <label className="fl-field-label" htmlFor={fieldId("stage_default")}>Documento si la etapa está apagada</label>
            <select id={fieldId("stage_default")} className="fl-input" value={str(config.default_value) || "boleta"} disabled={readOnly} onChange={(event) => set("default_value", event.target.value)}>
              <option value="boleta">Boleta</option>
              <option value="factura">Factura</option>
            </select>
          </div>
        ) : null}
        {key === "order" ? (
          <>
            <label className="fl-field-label">
              <input type="checkbox" checked={guards.require_auth !== false} disabled={readOnly} onChange={(event) => set("guards", { ...guards, require_auth: event.target.checked })} /> Exigir autenticación antes de crear la orden
            </label>
            {(["web", "whatsapp"] as const).map((channel) => (
              <div key={channel} className="fl-field">
                <label className="fl-field-label" htmlFor={fieldId(`behavior_${channel}`)}>Canal {channel === "web" ? "web / widget" : "WhatsApp"}</label>
                <select id={fieldId(`behavior_${channel}`)} className="fl-input" value={behavior[channel] ?? "payment_link_in_chat"} disabled={readOnly || channel === "whatsapp"}
                  onChange={(event) => set("channel_behavior", { ...behavior, [channel]: event.target.value })}>
                  {channel === "web" ? <option value="redirect_checkout_link">Redirigir al link de checkout</option> : null}
                  <option value="payment_link_in_chat">Link de pago en el chat</option>
                </select>
              </div>
            ))}
          </>
        ) : null}
        <p className="fl-field-label">Reglas fijas: {FIXED_GUARDS.join(" · ")}.</p>
      </section>
    );
  };

  const renderMemoryDueTrigger = () => {
    const types = Array.isArray(config.types) ? (config.types as string[]) : ["evento", "pendiente"];
    const toggle = (kind: string, on: boolean) => set("types", on ? Array.from(new Set([...types, kind])) : types.filter((item) => item !== kind));
    return (
      <section className="fl-insp-section">
        <span className="ds-label">Recordatorio de memoria</span>
        <p className="fl-field-label">
          Se dispara una vez por memoria cuando falta la anticipación indicada para su fecha. La entrada trae memory, subject (con email si la persona lo tiene), due_at y due_label.
        </p>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("lead_minutes")}>
            Anticipación (minutos; 1440 = un día)
          </label>
          <input
            id={fieldId("lead_minutes")}
            className="fl-input fl-input--mono"
            type="number"
            min={0}
            value={String(config.lead_minutes ?? 1440)}
            readOnly={readOnly}
            onChange={(event) => set("lead_minutes", Number(event.target.value) || 0)}
          />
        </div>
        <div className="fl-field">
          <span className="fl-field-label">Tipos de memoria</span>
          {["evento", "pendiente"].map((kind) => (
            <label key={kind} className="fl-field-label">
              <input type="checkbox" checked={types.includes(kind)} disabled={readOnly} onChange={(event) => toggle(kind, event.target.checked)} /> {kind}
            </label>
          ))}
        </div>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("memory_agent")}>
            Agente (vacío = todos los agentes del tenant)
          </label>
          <input id={fieldId("memory_agent")} className="fl-input fl-input--mono" value={str(config.agent_id)} readOnly={readOnly} onChange={(event) => set("agent_id", event.target.value.trim())} />
        </div>
      </section>
    );
  };

  const renderAgentToolTrigger = () => {
    const fields: ToolField[] = Array.isArray(config.fields) ? (config.fields as ToolField[]) : [];
    const setFields = (next: ToolField[]) => set("fields", next);
    const updateField = (index: number, patch: Partial<ToolField>) => setFields(fields.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    return (
      <section className="fl-insp-section">
        <span className="ds-label">Herramienta del agente</span>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("tool_name")}>
            Nombre de la herramienta (snake_case, único en el tenant)
          </label>
          <input
            id={fieldId("tool_name")}
            className="fl-input fl-input--mono"
            value={str(config.tool_name)}
            readOnly={readOnly}
            placeholder="agendar_reunion"
            onChange={(event) => set("tool_name", event.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))}
          />
        </div>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("tool_desc")}>
            Descripción para el agente (cuándo usarla)
          </label>
          <textarea id={fieldId("tool_desc")} className="fl-input fl-input--code" rows={3} value={str(config.description)} readOnly={readOnly} onChange={(event) => set("description", event.target.value)} />
        </div>
        <div className="fl-field">
          <label className="fl-field-label" htmlFor={fieldId("side_effect")}>
            Efecto
          </label>
          <select id={fieldId("side_effect")} className="fl-input" value={str(config.side_effect) || "read"} disabled={readOnly} onChange={(event) => set("side_effect", event.target.value)}>
            <option value="read">Lectura (se ejecuta directo)</option>
            <option value="write">Escritura (el usuario debe confirmar)</option>
          </select>
        </div>
        {str(config.side_effect) === "write" ? (
          <div className="fl-field">
            <label className="fl-field-label" htmlFor={fieldId("action")}>
              Acción que realiza (para asociarlo en Agentes &gt; Herramientas)
            </label>
            <select
              id={fieldId("action")}
              className="fl-input"
              value={str(config.action)}
              disabled={readOnly}
              onChange={(event) => onConfigChange({ ...config, action: event.target.value, side_effect: "write" })}
            >
              <option value="">Ninguna (herramienta libre)</option>
              {WRITE_ACTIONS.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>
        ) : null}
        <div className="fl-section-head">
          <span className="ds-label">Parámetros de entrada</span>
          {!readOnly ? (
            <button type="button" className="fl-link-btn" onClick={() => setFields([...fields, { name: "", type: "string", required: false, description: "" }])}>
              <i className="pi pi-plus" aria-hidden="true" /> Añadir
            </button>
          ) : null}
        </div>
        {fields.length === 0 ? <p className="fl-hint">Sin parámetros: el agente la invoca sin argumentos.</p> : null}
        {fields.map((item, index) => (
          <div key={index} className="fl-map-row">
            <div className="fl-map-head">
              <input
                className="fl-input fl-input--sm fl-input--mono"
                aria-label="Nombre del parámetro"
                value={item.name}
                readOnly={readOnly}
                placeholder="nombre"
                onChange={(event) => updateField(index, { name: event.target.value.replace(/[^A-Za-z0-9_]/g, "") })}
              />
              <select className="fl-input fl-input--sm" aria-label="Tipo" value={item.type} disabled={readOnly} onChange={(event) => updateField(index, { type: event.target.value })}>
                {TOOL_FIELD_TYPES.map((kind) => (
                  <option key={kind} value={kind}>
                    {kind}
                  </option>
                ))}
              </select>
              <label className="fl-check">
                <input type="checkbox" checked={item.required} disabled={readOnly} onChange={(event) => updateField(index, { required: event.target.checked })} />
                requerido
              </label>
              {!readOnly ? (
                <button type="button" className="fl-icon-btn fl-icon-btn--sm" aria-label={`Quitar ${item.name}`} onClick={() => setFields(fields.filter((_, i) => i !== index))}>
                  <i className="pi pi-times" aria-hidden="true" />
                </button>
              ) : null}
            </div>
            <input
              className="fl-input fl-input--sm"
              aria-label="Descripción del parámetro"
              value={item.description}
              readOnly={readOnly}
              placeholder="Descripción para el agente"
              onChange={(event) => updateField(index, { description: event.target.value })}
            />
            {item.type === "enum" ? (
              <input
                className="fl-input fl-input--sm fl-input--mono"
                aria-label="Valores permitidos"
                value={(item.enum ?? []).join(", ")}
                readOnly={readOnly}
                placeholder="valor1, valor2"
                onChange={(event) => updateField(index, { enum: listOf(event.target.value) })}
              />
            ) : null}
          </div>
        ))}
        <p className="fl-hint">
          Al publicar, el flujo queda disponible en Agentes &gt; Herramientas. Salida del nodo: los argumentos validados. El agente recibe la salida final del flujo (Respuesta
          final o el último nodo).
        </p>
      </section>
    );
  };

  const showResilience =
    node.type === "agent.rag" || node.type === "skill.http" || node.type === "skill.prompt" || (provider !== null && !node.type.startsWith("trigger."));

  const entryStatusTone = (status: string) =>
    status === "ok" ? "ok" : status === "error" ? "danger" : status === "blocked" ? "warn" : "muted";

  return (
    <div className="fl-inspector" data-testid="flow-inspector">
      <header className="fl-insp-head">
        <span className={`fl-insp-icon fl-insp-icon--${meta.tone}`} aria-hidden="true">
          <i className={`pi ${meta.icon}`} />
        </span>
        <div className="fl-insp-title">
          <h2>Inspector del nodo</h2>
          <p className="ds-mono-muted">
            {node.id} · {meta.label}
          </p>
        </div>
        {!readOnly ? (
          <>
            <button type="button" className="fl-icon-btn" onClick={onDuplicate} aria-label="Duplicar nodo" title="Duplicar nodo">
              <i className="pi pi-copy" aria-hidden="true" />
            </button>
            <button type="button" className="fl-icon-btn fl-icon-btn--danger" onClick={onDelete} aria-label="Eliminar nodo" title="Eliminar nodo (Supr)">
              <i className="pi pi-trash" aria-hidden="true" />
            </button>
          </>
        ) : null}
        {onClose ? (
          <button type="button" className="fl-icon-btn fl-drawer-close" onClick={onClose} aria-label="Cerrar inspector">
            <i className="pi pi-times" aria-hidden="true" />
          </button>
        ) : null}
      </header>

      <div className="fl-insp-body">
        <section className="fl-insp-section">
          <span className="ds-label">Identificador &amp; nombre</span>
          <input
            id={fieldId("name")}
            className="fl-input"
            value={nameDraft}
            readOnly={readOnly}
            aria-label="Nombre del nodo"
            onChange={(event) => setNameDraft(event.target.value)}
            onBlur={commitName}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.currentTarget.blur();
              }
            }}
          />
          <p className="fl-hint">
            Se referencia como <code>{`$node['${node.name}']`}</code>. Al renombrar se actualizan las variables del flujo.
          </p>
        </section>

        {node.type === "trigger.chat" || node.type === "trigger.webhook" ? renderTrigger() : null}
        {node.type === "agent.rag" ? renderAgent() : null}
        {node.type === "skill.http" || node.type === "skill.prompt" ? renderSkill() : null}
        {node.type === "logic.if" ? renderIf() : null}
        {node.type === "logic.guardrail" ? renderGuardrail() : null}
        {node.type === "logic.handoff" ? renderHandoff() : null}
        {node.type === "logic.end" ? renderEnd() : null}
        {node.type === "trigger.agent_tool" ? renderAgentToolTrigger() : null}
        {node.type === "trigger.memory_due" ? renderMemoryDueTrigger() : null}
        {node.type === "commerce.stage" ? renderCommerceStage() : null}
        {node.type === "logic.policy" ? renderPolicy() : null}
        {provider ? renderConnection() : null}
        {provider ? renderConnectorConfig() : null}

        {showResilience ? (
          <section className="fl-insp-section">
            <span className="ds-label">Resiliencia</span>
            <div className="fl-resilience">
              <label className="fl-res-cell">
                <span className="fl-field-label">Timeout máx (ms)</span>
                <input
                  type="number"
                  min={100}
                  max={120000}
                  step={100}
                  className="fl-input fl-input--mono"
                  value={num(config.timeout_ms, 30000)}
                  readOnly={readOnly}
                  onChange={(event) => set("timeout_ms", Math.max(100, Math.min(120000, Number(event.target.value) || 0)))}
                />
              </label>
              <label className="fl-res-cell">
                <span className="fl-field-label">Reintentos (backoff x2)</span>
                <input
                  type="number"
                  min={0}
                  max={5}
                  className="fl-input fl-input--mono"
                  value={num(config.retries, 0)}
                  readOnly={readOnly}
                  onChange={(event) => set("retries", Math.max(0, Math.min(5, Number(event.target.value) || 0)))}
                />
              </label>
            </div>
          </section>
        ) : null}

        <section className="fl-insp-section" aria-label="Última ejecución del nodo">
          <div className="fl-section-head">
            <span className="ds-label">Última ejecución (JSON)</span>
            {lastEntry ? (
              <span className={`ds-status ds-status--${entryStatusTone(lastEntry.status)}`}>
                <span className="ds-status-dot" aria-hidden="true" />
                {STATUS_LABEL[lastEntry.status] ?? lastEntry.status}
                {lastEntry.status !== "skipped" ? ` · ${lastEntry.pinned ? "fijado" : formatMs(lastEntry.duration_ms)}` : ""}
              </span>
            ) : null}
          </div>
          {lastEntry ? (
            <>
              <div className="fl-tabs" role="tablist">
                {(["output", "input", "error"] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    role="tab"
                    aria-selected={outputTab === tab}
                    className={`fl-tab${outputTab === tab ? " is-active" : ""}`}
                    onClick={() => setOutputTab(tab)}
                  >
                    {tab === "output" ? "Salida" : tab === "input" ? "Entrada" : "Error"}
                    {tab === "error" && lastEntry.error ? <span className="fl-tab-dot" aria-hidden="true" /> : null}
                  </button>
                ))}
              </div>
              {lastEntry.attempts > 1 ? (
                <p className="fl-hint">
                  {lastEntry.attempts} intentos con backoff
                  {lastEntry.attempt_errors?.length && new Set(lastEntry.attempt_errors).size > 1 ? `: ${lastEntry.attempt_errors.join(" · ")}` : ""}
                </p>
              ) : null}
              {lastEntry.status === "skipped" && lastEntry.reason ? <p className="fl-hint">{lastEntry.reason}</p> : null}
              <pre className={`fl-code${outputTab === "error" && lastEntry.error ? " fl-code--error" : ""}`} data-testid="inspector-output">
                {outputTab === "output"
                  ? lastEntry.output === null || lastEntry.output === undefined
                    ? "Sin salida"
                    : prettyJson(lastEntry.output)
                  : outputTab === "input"
                    ? lastEntry.input === null || lastEntry.input === undefined
                      ? "Sin entrada"
                      : prettyJson(lastEntry.input)
                    : lastEntry.error ?? "Sin errores"}
              </pre>
            </>
          ) : (
            <p className="fl-hint">Este nodo aún no se ejecutó en esta sesión. Usa Probar nodo o Depurar flujo.</p>
          )}
        </section>
      </div>

      {!readOnly ? (
        <footer className="fl-insp-foot">
          <button type="button" className="ds-btn ds-btn--outline fl-btn" onClick={onTest} disabled={testing}>
            <i className={testing ? "pi pi-spin pi-spinner" : "pi pi-play"} aria-hidden="true" />
            Probar nodo
          </button>
          <button type="button" className="ds-btn ds-btn--primary fl-btn" onClick={onSave} disabled={saving || !dirty}>
            <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" />
            Guardar
          </button>
        </footer>
      ) : null}
    </div>
  );
}
