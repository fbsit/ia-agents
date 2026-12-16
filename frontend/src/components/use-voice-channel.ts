"use client";

/* Fase 25: canal de voz activo del agente (Agente > Voz). Con el canal activo, Conversaciones muestra
   la pestana Voz aunque todavia no haya conversaciones, igual que WhatsApp con un numero conectado. */

import { useEffect, useState } from "react";
import { readSession } from "@/lib/session";
import { getVoiceConfig } from "@/lib/voice-api";

export function useVoiceChannelEnabled(agentId: string, companyId?: string): boolean {
  const [enabled, setEnabled] = useState(false);
  useEffect(() => {
    const token = readSession()?.accessToken;
    if (!token) return;
    let cancelled = false;
    void (async () => {
      try {
        const config = await getVoiceConfig(token, agentId, { companyId });
        if (!cancelled) setEnabled(config.enabled);
      } catch {
        // motor sin canal de voz: la pestana depende solo de las conversaciones
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [agentId, companyId]);
  return enabled;
}
