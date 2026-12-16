"use client";

import Link from "next/link";
import { useState } from "react";
import { type ConnectionPayload, tenantConnectionsHref } from "@/lib/connections-api";
import type { AgentPayload } from "@/lib/platform-api";
import { NODE_META, connectorProvider, type FlowNodeType, type SkillInfo } from "./flow-model";
import { WORKSPACE_NODES } from "./flow-workspace";

const GMAIL_TYPES: FlowNodeType[] = ["trigger.gmail", "gmail.send", "gmail.reply", "gmail.search", "gmail.get", "gmail.label"];
const SLACK_TYPES: FlowNodeType[] = ["trigger.slack", "slack.post_message", "slack.reply_thread", "slack.list_channels", "slack.get_user"];

/** Item de paleta para un nodo de conector: deshabilitado si el tenant no tiene una conexión activa del proveedor. */
function connectorItem(type: FlowNodeType, connections: ConnectionPayload[]): PaletteItem {
  const meta = NODE_META[type];
  const provider = connectorProvider(type) ?? "gmail";
  const usable = connections.filter((item) => item.provider === provider && item.status !== "revoked");
  const label = provider === "gmail" ? (type.startsWith("google.") ? "Google Workspace" : "Google (Gmail)") : "Slack";
  return {
    key: type,
    type,
    title: meta.label,
    subtitle: meta.summary,
    icon: meta.icon,
    tone: meta.tone,
    preset: usable.length > 0 ? { connection_id: usable[0].connection_id } : undefined,
    disabled: usable.length === 0,
    disabledReason: `Conecta una cuenta de ${label} en Tenant > Conexiones para usar este nodo`,
  };
}

export type PaletteItem = {
  key: string;
  type: FlowNodeType;
  title: string;
  subtitle: string;
  icon: string;
  tone: string;
  preset?: Record<string, unknown>;
  disabled?: boolean;
  disabledReason?: string;
  badge?: string;
};

type Props = {
  agents: AgentPayload[];
  skills: SkillInfo[];
  /** Conexiones Gmail/Slack del tenant (fase 16). */
  connections?: ConnectionPayload[];
  /** Tenant del flujo: el enlace "Conexiones" abre su pestaña. */
  orgId?: string | null;
  readOnly: boolean;
  onAdd: (item: PaletteItem) => void;
};

function baseItem(type: FlowNodeType, subtitle?: string): PaletteItem {
  const meta = NODE_META[type];
  return { key: type, type, title: meta.label, subtitle: subtitle ?? meta.summary, icon: meta.icon, tone: meta.tone };
}

export function FlowPalette({ agents, skills, connections = [], orgId = null, readOnly, onAdd }: Props) {
  const [query, setQuery] = useState("");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});

  const groups: Array<{ id: string; title: string; items: PaletteItem[]; empty: string }> = [
    {
      id: "trigger",
      title: "Disparadores",
      items: [
        baseItem("trigger.webhook", "HTTP POST · payload JSON"),
        baseItem("trigger.chat", "input.message · canal"),
        baseItem("trigger.agent_tool", "El agente lo invoca como herramienta"),
        baseItem("trigger.memory_due", "Evento recordado de una persona por vencer"),
      ],
      empty: "",
    },
    {
      id: "agent",
      title: "Agentes & inferencia LLM",
      items: agents.map((agent) => ({
        key: `agent:${agent.agent_id}`,
        type: "agent.rag" as const,
        title: agent.name,
        subtitle: `Agente RAG · ${agent.documents_count} doc${agent.documents_count === 1 ? "" : "s"}${agent.indexed_at ? "" : " · sin índice"}`,
        icon: NODE_META["agent.rag"].icon,
        tone: NODE_META["agent.rag"].tone,
        preset: { agent_id: agent.agent_id },
      })),
      empty: "La organización no tiene agentes.",
    },
    {
      id: "skill",
      title: "Skills registradas",
      items: skills.map((info) => {
        const type: FlowNodeType = info.kind === "prompt" ? "skill.prompt" : "skill.http";
        const method = info.definition && typeof info.definition.method === "string" ? info.definition.method.toUpperCase() : null;
        return {
          key: `skill:${info.skill.skill_id}`,
          type,
          title: info.skill.name,
          subtitle: info.kind === "prompt" ? "Prompt · LLM" : info.kind === "http" ? `HTTP ${method ?? "GET"}` : "Tipo no ejecutable",
          icon: NODE_META[type].icon,
          tone: NODE_META[type].tone,
          preset: {
            skill_id: info.skill.skill_id,
            mapping: Object.fromEntries(info.params.map((param) => [param.name, ""])),
          },
          disabled: !info.executable,
          disabledReason:
            info.skill.status !== "published" ? "Borrador: publícala en Skills para usarla" : "Solo se ejecutan skills http o prompt",
          badge: info.skill.published_version ? `v${info.skill.published_version}` : info.skill.status === "draft" ? "borrador" : undefined,
        };
      }),
      empty: "No hay skills registradas.",
    },
    {
      id: "logic",
      title: "Lógica & guardrails",
      items: [
        baseItem("logic.if"),
        baseItem("logic.guardrail"),
        baseItem("logic.policy"),
        baseItem("logic.handoff"),
        baseItem("logic.end"),
      ],
      empty: "",
    },
    {
      id: "gmail",
      title: "Gmail",
      items: GMAIL_TYPES.map((type) => connectorItem(type, connections)),
      empty: "",
    },
    {
      id: "google",
      title: "Google Workspace",
      items: WORKSPACE_NODES.map((spec) => ({
        ...connectorItem(spec.type as FlowNodeType, connections),
        subtitle: `${spec.family === "calendar" ? "Calendar" : spec.family === "drive" ? "Drive" : "Sheets"} · ${spec.summary}${spec.sideEffect === "write" ? " · escribe" : ""}`,
      })),
      empty: "",
    },
    {
      id: "slack",
      title: "Slack",
      items: SLACK_TYPES.map((type) => connectorItem(type, connections)),
      empty: "",
    },
  ];

  const needle = query.trim().toLowerCase();
  const filtered = groups.map((group) => ({
    ...group,
    items: needle ? group.items.filter((item) => `${item.title} ${item.subtitle}`.toLowerCase().includes(needle)) : group.items,
  }));
  const publishedSkills = skills.filter((item) => item.skill.status === "published").length;

  return (
    <div className="fl-palette" data-testid="flow-palette">
      <label className="fl-search">
        <i className="pi pi-search" aria-hidden="true" />
        <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Filtrar nodos, agentes, skills…" aria-label="Filtrar paleta" />
      </label>
      <div className="fl-palette-groups">
        {filtered.map((group) => {
          const isCollapsed = collapsed[group.id] && !needle;
          return (
            <section key={group.id} className="fl-pal-group" aria-label={group.title}>
              <button
                type="button"
                className="fl-pal-head"
                aria-expanded={!isCollapsed}
                onClick={() => setCollapsed((prev) => ({ ...prev, [group.id]: !prev[group.id] }))}
              >
                <span className="ds-label">{group.title}</span>
                <span className="fl-pal-count ds-mono">{group.items.length}</span>
                <i className={`pi ${isCollapsed ? "pi-chevron-down" : "pi-chevron-up"}`} aria-hidden="true" />
              </button>
              {!isCollapsed ? (
                <div className="fl-pal-items">
                  {group.items.length === 0 ? <p className="fl-hint">{needle ? "Sin coincidencias." : group.empty}</p> : null}
                  {group.items.map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      className={`fl-pal-item fl-pal-item--${item.tone}`}
                      draggable={!readOnly && !item.disabled}
                      disabled={readOnly || item.disabled}
                      title={item.disabled ? item.disabledReason : "Arrastra al lienzo o haz clic para añadir"}
                      data-palette-key={item.key}
                      onDragStart={(event) => {
                        event.dataTransfer.setData("application/x-flow-item", item.key);
                        event.dataTransfer.effectAllowed = "copy";
                      }}
                      onClick={() => onAdd(item)}
                    >
                      <span className="fl-pal-icon" aria-hidden="true">
                        <i className={`pi ${item.icon}`} />
                      </span>
                      <span className="fl-pal-text">
                        <strong>
                          {item.title}
                          {item.badge ? <em className="fl-pal-badge">{item.badge}</em> : null}
                        </strong>
                        <span>{item.disabled ? item.disabledReason : item.subtitle}</span>
                      </span>
                      <i className="pi pi-ellipsis-v fl-pal-grip" aria-hidden="true" />
                    </button>
                  ))}
                </div>
              ) : null}
            </section>
          );
        })}
      </div>
      <footer className="fl-palette-foot">
        <span className="ds-mono">
          {publishedSkills} skill{publishedSkills === 1 ? "" : "s"} publicada{publishedSkills === 1 ? "" : "s"} · {agents.length} agente{agents.length === 1 ? "" : "s"}
        </span>
        <Link href="/skills" className="fl-link-btn">
          Gestionar
        </Link>
        <Link href={tenantConnectionsHref(orgId)} className="fl-link-btn">
          Conexiones
        </Link>
      </footer>
    </div>
  );
}

export function paletteItemByKey(key: string, agents: AgentPayload[], skills: SkillInfo[], connections: ConnectionPayload[] = []): PaletteItem | null {
  if (key in NODE_META && connectorProvider(key)) {
    const item = connectorItem(key as FlowNodeType, connections);
    return item.disabled ? null : item;
  }
  if (key in NODE_META) {
    const type = key as FlowNodeType;
    return { key, type, title: NODE_META[type].label, subtitle: "", icon: NODE_META[type].icon, tone: NODE_META[type].tone };
  }
  if (key.startsWith("agent:")) {
    const agent = agents.find((item) => item.agent_id === key.slice(6));
    return agent
      ? { key, type: "agent.rag", title: agent.name, subtitle: "", icon: NODE_META["agent.rag"].icon, tone: "violet", preset: { agent_id: agent.agent_id } }
      : null;
  }
  if (key.startsWith("skill:")) {
    const info = skills.find((item) => item.skill.skill_id === key.slice(6));
    if (!info || !info.executable) {
      return null;
    }
    const type: FlowNodeType = info.kind === "prompt" ? "skill.prompt" : "skill.http";
    return {
      key,
      type,
      title: info.skill.name,
      subtitle: "",
      icon: NODE_META[type].icon,
      tone: NODE_META[type].tone,
      preset: { skill_id: info.skill.skill_id, mapping: Object.fromEntries(info.params.map((param) => [param.name, ""])) },
    };
  }
  return null;
}
