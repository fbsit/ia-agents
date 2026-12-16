"use client";

/* Datos del agente (nombre, objetivo, tono, descripcion, modelo y busqueda). Cada guardado deja una version
   en el historial (pestaña Versiones), desde donde se puede volver atras. */

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { agentModuleHref } from "@/components/agent-module-tabs";
import { type AgentPayload, type AgentUpdateInput, listAgents, updateAgent } from "@/lib/platform-api";
import { readSession } from "@/lib/session";
import "../herramientas/herramientas.css";
import "./budget.css";

type Draft = Required<AgentUpdateInput>;

const PROVIDERS: Array<{ key: Draft["generation_provider"]; label: string }> = [
  { key: "auto", label: "Automático (el que tenga clave)" },
  { key: "openai", label: "OpenAI" },
  { key: "anthropic", label: "Anthropic (Claude)" },
];

const RAG_BACKENDS: Array<{ key: string; label: string }> = [
  { key: "auto", label: "Automática" },
  { key: "tfidf", label: "Por palabras (sin costo)" },
  { key: "dense_openai", label: "Por significado (embeddings OpenAI)" },
  { key: "hybrid", label: "Híbrida (palabras + significado)" },
];

const MODEL_SUGGESTIONS = ["gpt-4o-mini", "gpt-4o", "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"];

function toDraft(agent: AgentPayload): Draft {
  return {
    name: agent.name,
    objective: agent.objective,
    tone: agent.tone,
    description: agent.description ?? "",
    rag_backend: agent.rag_backend,
    generation_provider: agent.generation_provider,
    use_openai_generation: agent.use_openai_generation,
    openai_model: agent.openai_model,
  };
}

export function AgentProfilePanel({ agentId, companyId, orgId }: { agentId: string; companyId?: string; orgId?: string }) {
  const scope = useMemo(() => ({ companyId, orgId }), [companyId, orgId]);
  const [saved, setSaved] = useState<Draft | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    const access = readSession()?.accessToken;
    if (!access) return;
    try {
      const agent = (await listAgents(access, scope)).find((item) => item.agent_id === agentId);
      if (!agent) throw new Error("No se encontró el agente");
      setSaved(toDraft(agent));
      setDraft(toDraft(agent));
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron cargar los datos del agente");
    }
  }, [agentId, scope]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const dirty = Boolean(saved && draft && JSON.stringify(saved) !== JSON.stringify(draft));
  const patch = (changes: Partial<Draft>) => {
    setNotice("");
    setDraft((current) => (current ? { ...current, ...changes } : current));
  };

  const save = async () => {
    const access = readSession()?.accessToken;
    if (!access || !draft || !saved) return;
    const changes = Object.fromEntries(
      Object.entries(draft).filter(([key, value]) => saved[key as keyof Draft] !== value)
    ) as AgentUpdateInput;
    setSaving(true);
    try {
      const agent = await updateAgent(access, agentId, changes, scope);
      setSaved(toDraft(agent));
      setDraft(toDraft(agent));
      setNotice("Cambios guardados como una versión nueva.");
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron guardar los cambios");
    } finally {
      setSaving(false);
    }
  };

  if (!draft || !saved) {
    return (
      <section className="ds-panel bg-panel" aria-label="Datos del agente" aria-busy={!error}>
        <div className="bg-head">
          <h2>Datos del agente</h2>
        </div>
        {error ? <p className="bg-error" role="alert">{error}</p> : <p className="bg-muted">Cargando…</p>}
      </section>
    );
  }

  return (
    <section className="ds-panel bg-panel" aria-label="Datos del agente" data-testid="agent-profile-panel">
      <div className="bg-head">
        <div>
          <h2>Datos del agente</h2>
          <p>Quién es el agente, cómo habla y con qué modelo responde. Los cambios aplican de inmediato en todos los canales.</p>
        </div>
        <Link className="ds-btn ds-btn--ghost ds-btn--sm" href={agentModuleHref(agentId, "versiones", scope)}>
          <i className="pi pi-history" aria-hidden="true" /> Ver versiones
        </Link>
      </div>

      <div className="bg-fields">
        <label className="bg-field">
          <span>Nombre</span>
          <input className="ht-input" value={draft.name} maxLength={120} onChange={(e) => patch({ name: e.target.value })} />
        </label>
        <label className="bg-field">
          <span>Tono</span>
          <input className="ht-input" value={draft.tone} maxLength={200} placeholder="Ej.: cercano, claro y breve" onChange={(e) => patch({ tone: e.target.value })} />
        </label>
      </div>
      <label className="bg-field">
        <span>Objetivo</span>
        <textarea className="ht-input bg-textarea" value={draft.objective} maxLength={2000} onChange={(e) => patch({ objective: e.target.value })} />
        <small>Qué tiene que lograr el agente en cada conversación. Mínimo 8 caracteres.</small>
      </label>
      <label className="bg-field">
        <span>Descripción interna</span>
        <textarea className="ht-input bg-textarea" value={draft.description} maxLength={2000} onChange={(e) => patch({ description: e.target.value })} />
        <small>Solo para tu equipo; el agente no la usa para responder.</small>
      </label>

      <div className="bg-fields">
        <label className="bg-field">
          <span>Proveedor del modelo</span>
          <select className="ht-input" value={draft.generation_provider} onChange={(e) => patch({ generation_provider: e.target.value as Draft["generation_provider"] })}>
            {PROVIDERS.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}
          </select>
        </label>
        <label className="bg-field">
          <span>Modelo</span>
          <input className="ht-input ds-mono" list="agent-model-suggestions" value={draft.openai_model} onChange={(e) => patch({ openai_model: e.target.value })} />
          <datalist id="agent-model-suggestions">
            {MODEL_SUGGESTIONS.map((model) => <option key={model} value={model} />)}
          </datalist>
        </label>
        <label className="bg-field">
          <span>Búsqueda en documentos</span>
          <select className="ht-input" value={draft.rag_backend} onChange={(e) => patch({ rag_backend: e.target.value })}>
            {RAG_BACKENDS.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}
          </select>
          {draft.rag_backend !== saved.rag_backend ? <small>Cambiar la búsqueda requiere reindexar los documentos (pestaña Conocimiento).</small> : null}
        </label>
      </div>

      <label className="bg-toggle">
        <span>
          <strong>Responder con IA</strong>
          <small>Apagado, el agente contesta solo con fragmentos de tus documentos (sin modelo de lenguaje).</small>
        </span>
        <input type="checkbox" role="switch" className="bg-switch" checked={draft.use_openai_generation}
               onChange={(e) => patch({ use_openai_generation: e.target.checked })} />
      </label>

      {error ? <p className="bg-error" role="alert">{error}</p> : null}
      <div className="bg-savebar">
        <span className={dirty ? "bg-dirty" : "bg-muted"}>{dirty ? "Tienes cambios sin guardar." : notice || "Todo guardado."}</span>
        {dirty ? (
          <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" disabled={saving} onClick={() => setDraft(saved)}>
            Descartar
          </button>
        ) : null}
        <button type="button" className="ds-btn ds-btn--primary" disabled={saving || !dirty} onClick={() => void save()}>
          <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" /> Guardar datos
        </button>
      </div>
    </section>
  );
}
