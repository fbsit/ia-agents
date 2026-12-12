"use client";

/* Fase 21: memorias de la persona usadas en una respuesta y las nuevas que se extrajeron de ese turno. */

import "@/app/agents/[id]/memoria/memoria.css";
import type { MemoryExtraction } from "@/lib/memory-api";
import type { AgentChatMemoryPayload } from "@/lib/platform-api";

const ACTION: Record<string, string> = { ADD: "nueva", UPDATE: "actualizada", REINFORCE: "reforzada", SUPERSEDE: "reemplaza", NOOP: "sin cambios" };

export function MemoryStrip({ memory, extraction }: { memory?: AgentChatMemoryPayload | null; extraction?: MemoryExtraction | null }) {
  if (!memory || memory.mode === "off") {
    return null;
  }
  const used = memory.used ?? [];
  const fresh = (extraction?.results ?? []).filter((item) => item.action !== "NOOP" && item.memory);
  return (
    <div className="pgm-wrap" data-testid="memory-strip">
      <div className="pgm-strip">
        <span className="pgm-label">
          <i className="pi pi-bookmark" aria-hidden="true" /> Memoria {memory.mode === "persistent" ? "eterna" : "de sesión"} · {memory.subject?.kind_label ?? ""}
          {memory.subject?.verified ? " verificada" : ""} · usadas en esta respuesta:
        </span>
        {used.length === 0 ? <span className="pgm-label">ninguna</span> : null}
        {used.map((item) => (
          <span key={item.id} className="pgm-chip" title={`${item.type} · ${item.topic}`}>
            <b>{item.topic}</b> {item.content}
          </span>
        ))}
      </div>
      {fresh.length || extraction?.omitted?.length ? (
        <div className="pgm-strip" data-testid="memory-new">
          <span className="pgm-label">Nuevas memorias de este mensaje:</span>
          {fresh.map((item, index) => (
            <span key={`${item.memory?.id}-${index}`} className={`pgm-chip is-new${item.action === "SUPERSEDE" ? " is-replaced" : ""}`}>
              <b>{ACTION[item.action] ?? item.action}</b> {item.memory?.content}
            </span>
          ))}
          {(extraction?.omitted ?? []).map((reason) => (
            <span key={reason} className="pgm-chip is-replaced">
              <b>omitida</b> {reason}
            </span>
          ))}
        </div>
      ) : null}
      {memory.compaction?.has_summary ? (
        <div className="pgm-strip">
          <span className="pgm-label">
            Conversación compactada: {memory.compaction.compacted_turns} turnos resumidos · {memory.compaction.tokens_before} → {memory.compaction.tokens_after} tokens aprox.
          </span>
        </div>
      ) : null}
    </div>
  );
}
