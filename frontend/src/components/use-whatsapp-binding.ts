"use client";

/* Fase 25: numero de WhatsApp (conexion del tenant) que atiende un agente, o null. */

import { useEffect, useState } from "react";
import { listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";
import { type WhatsAppConnection, listWhatsAppConnections } from "@/lib/whatsapp-api";

export function useWhatsAppBinding(agentId: string, companyId?: string): WhatsAppConnection | null {
  const [connection, setConnection] = useState<WhatsAppConnection | null>(null);
  useEffect(() => {
    const token = readSession()?.accessToken;
    if (!token || !companyId) return;
    let cancelled = false;
    void (async () => {
      try {
        const org = (await listOrganizations(token)).find((item) => item.company_id === companyId);
        if (!org) return;
        const payload = await listWhatsAppConnections(token, { orgId: org.org_id, companyId });
        if (!cancelled) setConnection(payload.items.find((item) => item.agent_id === agentId) ?? null);
      } catch {
        // sin conexiones de WhatsApp visibles: la pestana sigue dependiendo solo de las conversaciones
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [agentId, companyId]);
  return connection;
}
