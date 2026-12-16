/* Fase 25: canal de voz del agente (platform-api /agents/{id}/voice/*, /voice/catalog). */

import type { DisplayBlockPayload, PendingActionPayload } from "@/lib/platform-api";

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type VoiceRole = "web_support_seller" | "personal_assistant" | "whatsapp_seller";

export type VoiceConfig = {
  enabled: boolean;
  role: VoiceRole;
  voice: string;
  rate: number;
  max_spoken_chars: number;
  greeting: string;
  updated_at?: number | null;
  updated_by?: string | null;
};

export type VoiceOption = { id: string; label: string; gender: string; accent: string };

export type VoiceCatalog = {
  voices: VoiceOption[];
  roles: Array<{ key: VoiceRole; label: string }>;
  engine: { stt: string[]; tts: string[]; chileno: string; chileno_load_seconds: number | null; openai_key: boolean };
};

export type VoiceSpeech = { spoken_text: string; audio_base64: string; mime_type: string; provider: string; voice: string };

export type VoiceTurnResult = {
  agent_id: string;
  session_id: string;
  transcript: string;
  stt_provider: string | null;
  answer: string;
  speech: VoiceSpeech | null;
  speech_error: string | null;
  role: VoiceRole;
  route: string | null;
  response_mode: string | null;
  sources: string[];
  tool_calls: Array<Record<string, unknown>>;
  display_blocks: DisplayBlockPayload[];
  pending_action: PendingActionPayload | null;
  timings_ms: { stt?: number; agent?: number; tts?: number; total?: number };
};

type Scope = { companyId?: string; orgId?: string };

function query(scope: Scope): string {
  const params = new URLSearchParams();
  if (scope.companyId) params.set("company_id", scope.companyId);
  if (scope.orgId) params.set("org_id", scope.orgId);
  return params.size > 0 ? `?${params.toString()}` : "";
}

async function send<T>(accessToken: string, path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}${path}`, {
    ...init,
    headers: { Authorization: `Bearer ${accessToken}`, ...(init.body ? { "Content-Type": "application/json" } : {}) },
    cache: "no-store",
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const payload = (await response.json()) as { detail?: string; message?: string };
      detail = payload.detail || payload.message || detail;
    } catch {
      // cuerpo no JSON
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export function getVoiceCatalog(accessToken: string, scope: Scope): Promise<VoiceCatalog> {
  return send(accessToken, `/voice/catalog${query(scope)}`);
}

export function getVoiceConfig(accessToken: string, agentId: string, scope: Scope): Promise<VoiceConfig> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/voice/config${query(scope)}`);
}

export function saveVoiceConfig(accessToken: string, agentId: string, scope: Scope, config: VoiceConfig): Promise<VoiceConfig> {
  const { enabled, role, voice, rate, max_spoken_chars, greeting } = config;
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/voice/config${query(scope)}`, {
    method: "PUT",
    body: JSON.stringify({ enabled, role, voice, rate, max_spoken_chars, greeting }),
  });
}

export function voiceTurn(
  accessToken: string,
  agentId: string,
  scope: Scope,
  input: { audioBase64?: string; mimeType?: string; text?: string; sessionId: string; preview?: boolean },
): Promise<VoiceTurnResult> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/voice/turn${query(scope)}`, {
    method: "POST",
    body: JSON.stringify({
      audio_base64: input.audioBase64,
      mime_type: input.mimeType ?? "audio/wav",
      text: input.text,
      session_id: input.sessionId,
      preview: input.preview ?? true,
    }),
  });
}

export function voiceSpeak(
  accessToken: string,
  agentId: string,
  scope: Scope,
  input: { text: string; voice?: string; rate?: number },
): Promise<VoiceSpeech & { ms: number }> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/voice/speak${query(scope)}`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}
