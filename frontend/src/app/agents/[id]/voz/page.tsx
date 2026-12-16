"use client";

import "./voz.css";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, type KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { DisplayBlocks } from "@/components/display-blocks";
import { listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";
import {
  getVoiceCatalog,
  getVoiceConfig,
  saveVoiceConfig,
  type VoiceCatalog,
  type VoiceConfig,
  type VoiceRole,
  type VoiceTurnResult,
  voiceSpeak,
  voiceTurn,
} from "@/lib/voice-api";
import { playBase64Audio, VoiceRecorder } from "@/lib/voice-recorder";

/* Fase 25: canal de voz. Configuracion a la izquierda, prueba en vivo a la derecha. La voz usa el
   mismo chat del agente (RAG, memoria, herramientas, skills): aqui solo cambia la forma de hablar. */

const DEFAULT_CONFIG: VoiceConfig = {
  enabled: false,
  role: "web_support_seller",
  voice: "es-CL-LorenzoNeural",
  rate: 0,
  max_spoken_chars: 600,
  greeting: "",
};

const ROLE_COPY: Record<VoiceRole, { icon: string; hint: string }> = {
  web_support_seller: { icon: "pi-shopping-bag", hint: "Resuelve dudas y empuja la compra, ahora hablando." },
  personal_assistant: { icon: "pi-user", hint: "Conversa y ayuda sin ningún objetivo de venta (Jarvis)." },
  whatsapp_seller: { icon: "pi-whatsapp", hint: "Cierra ventas por etapas: necesidad, despacho y pago." },
};

const PROVIDER_LABEL: Record<string, string> = {
  chileno: "Whisper chileno (GPU local)",
  openai: "OpenAI",
  edge: "Voces neuronales Edge",
};

type Turn = VoiceTurnResult & { id: string; at: number };
type MicState = "idle" | "arming" | "recording" | "thinking";

function newSessionId(): string {
  return `voice-console-${Math.random().toString(36).slice(2, 10)}`;
}

function formatMs(value: number | undefined): string {
  if (value === undefined) return "—";
  return value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${value} ms`;
}

export default function AgentVoicePage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const companyId = searchParams.get("company_id") ?? undefined;
  const [orgId, setOrgId] = useState<string | null>(searchParams.get("org_id"));
  const [catalog, setCatalog] = useState<VoiceCatalog | null>(null);
  const [saved, setSaved] = useState<VoiceConfig | null>(null);
  const [draft, setDraft] = useState<VoiceConfig>(DEFAULT_CONFIG);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [previewing, setPreviewing] = useState<string | null>(null);

  const [mic, setMic] = useState<MicState>("idle");
  const [level, setLevel] = useState(0);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [typed, setTyped] = useState("");
  const [sessionId, setSessionId] = useState(newSessionId);
  const [testError, setTestError] = useState("");
  const recorderRef = useRef<VoiceRecorder | null>(null);
  const startingRef = useRef<Promise<void> | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const logEndRef = useRef<HTMLDivElement | null>(null);

  const scope = useMemo(() => ({ companyId, orgId: orgId ?? undefined }), [companyId, orgId]);
  const dirty = saved !== null && JSON.stringify({ ...saved, updated_at: null, updated_by: null }) !== JSON.stringify({ ...draft, updated_at: null, updated_by: null });

  const load = useCallback(async () => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    setLoading(true);
    try {
      const [cat, config] = await Promise.all([
        getVoiceCatalog(session.accessToken, { companyId }),
        getVoiceConfig(session.accessToken, params.id, { companyId }),
      ]);
      setCatalog(cat);
      setSaved(config);
      setDraft(config);
      if (!orgId) {
        const orgs = await listOrganizations(session.accessToken);
        setOrgId(orgs.find((item) => item.company_id === companyId)?.org_id ?? null);
      }
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar la configuración de voz");
    } finally {
      setLoading(false);
    }
  }, [params.id, companyId, orgId, router]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [turns.length]);

  useEffect(() => () => {
    recorderRef.current?.cancel();
    audioRef.current?.pause();
  }, []);

  const save = async () => {
    const session = readSession();
    if (!session) return;
    setSaving(true);
    try {
      const next = await saveVoiceConfig(session.accessToken, params.id, scope, draft);
      setSaved(next);
      setDraft(next);
      setNotice(next.enabled ? "Voz guardada: el canal está activo." : "Voz guardada (canal inactivo: solo se puede probar aquí).");
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar");
    } finally {
      setSaving(false);
    }
  };

  const play = (base64: string, mime: string) => {
    audioRef.current?.pause();
    audioRef.current = playBase64Audio(base64, mime);
  };

  const preview = async (voiceId: string) => {
    const session = readSession();
    if (!session) return;
    setPreviewing(voiceId);
    try {
      const label = catalog?.voices.find((item) => item.id === voiceId)?.label ?? "tu asistente";
      const text = draft.greeting.trim() || `Hola, soy ${label}. Así sueno cuando te respondo por voz.`;
      const speech = await voiceSpeak(session.accessToken, params.id, scope, { text, voice: voiceId, rate: draft.rate });
      play(speech.audio_base64, speech.mime_type);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo generar la muestra");
    } finally {
      setPreviewing(null);
    }
  };

  const runTurn = async (input: { audioBase64?: string; text?: string }) => {
    const session = readSession();
    if (!session) return;
    setMic("thinking");
    setTestError("");
    try {
      const result = await voiceTurn(session.accessToken, params.id, scope, { ...input, sessionId, preview: true });
      setTurns((current) => [...current, { ...result, id: `${Date.now()}`, at: Date.now() }]);
      if (result.speech) play(result.speech.audio_base64, result.speech.mime_type);
    } catch (exc) {
      setTestError(exc instanceof Error ? exc.message : "No se pudo completar el turno");
    } finally {
      setMic("idle");
    }
  };

  const startRecording = () => {
    if (mic !== "idle") return;
    if (!VoiceRecorder.supported()) {
      setTestError("Este navegador no permite grabar audio. Usa el campo de texto.");
      return;
    }
    audioRef.current?.pause();
    setTestError("");
    setMic("arming");
    const recorder = new VoiceRecorder(setLevel);
    recorderRef.current = recorder;
    startingRef.current = recorder
      .start()
      .then(() => setMic("recording"))
      .catch((exc: unknown) => {
        recorderRef.current = null;
        setMic("idle");
        setTestError(exc instanceof Error && exc.name === "NotAllowedError" ? "Permite el micrófono en el navegador para hablar." : "No se pudo abrir el micrófono.");
      });
  };

  const stopRecording = async () => {
    const recorder = recorderRef.current;
    if (!recorder) return;
    await startingRef.current;
    recorderRef.current = null;
    const audio = await recorder.stop();
    if (!audio || audio.seconds < 0.4) {
      setMic("idle");
      setTestError("Muy corto: mantén apretado mientras hablas.");
      return;
    }
    await runTurn({ audioBase64: audio.base64 });
  };

  const onMicKey = (event: KeyboardEvent<HTMLButtonElement>, down: boolean) => {
    if (event.key !== " " && event.key !== "Enter") return;
    event.preventDefault();
    if (down && !event.repeat) startRecording();
    if (!down) void stopRecording();
  };

  const submitText = (event: FormEvent) => {
    event.preventDefault();
    const text = typed.trim();
    if (!text || mic !== "idle") return;
    setTyped("");
    void runTurn({ text });
  };

  const engine = catalog?.engine;
  const voice = catalog?.voices.find((item) => item.id === draft.voice);
  const micLabel = { idle: "Mantén para hablar", arming: "Abriendo micrófono…", recording: "Escuchando… suelta para enviar", thinking: "Pensando…" }[mic];

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface vz-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="voz" />

            <section className="ds-panel vz-hero" aria-label="Resumen del canal de voz">
              <div className="vz-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Agente · Voz
                </p>
                <h2>Habla con tu agente</h2>
                <p>
                  La voz usa <strong>el mismo agente</strong> que el chat: su conocimiento (RAG), memoria, herramientas y skills. Lo único que cambia es la
                  forma: respuestas breves, pensadas para escucharse.
                </p>
              </div>
              <dl className="vz-hero-stats">
                <div>
                  <dt>Canal</dt>
                  <dd className={saved?.enabled ? "is-on" : "is-off"}>{saved ? (saved.enabled ? "Activo" : "Inactivo") : "—"}</dd>
                </div>
                <div>
                  <dt>Entiende</dt>
                  <dd>{engine ? PROVIDER_LABEL[engine.stt[0]] ?? engine.stt[0] : "—"}</dd>
                </div>
                <div>
                  <dt>Habla como</dt>
                  <dd>{voice ? `${voice.label} · ${voice.accent}` : "—"}</dd>
                </div>
              </dl>
            </section>

            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <p>{error}</p>
                </div>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert vz-alert-ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div>
                  <p>{notice}</p>
                </div>
              </div>
            ) : null}

            <div className="vz-grid">
              {/* ---------------------------------------------------------- configuracion */}
              <div className="vz-col vz-col--config">
                <section className="ds-panel vz-card" aria-labelledby="vz-config-title">
                  <header className="vz-card-head">
                    <div>
                      <h3 id="vz-config-title">Configuración</h3>
                      <p className="vz-sub">Cómo responde este agente cuando le hablan.</p>
                    </div>
                    <label className="vz-switch">
                      <input
                        type="checkbox"
                        role="switch"
                        checked={draft.enabled}
                        onChange={(e) => setDraft((c) => ({ ...c, enabled: e.target.checked }))}
                        data-testid="voice-enabled"
                      />
                      <span>{draft.enabled ? "Canal activo" : "Canal inactivo"}</span>
                    </label>
                  </header>

                  <fieldset className="vz-field">
                    <legend className="ds-label">Rol por voz</legend>
                    <div className="vz-roles">
                      {(catalog?.roles ?? []).map((role) => (
                        <label key={role.key} className="vz-option vz-role">
                          <input type="radio" name="vz-role" value={role.key} checked={draft.role === role.key} onChange={() => setDraft((c) => ({ ...c, role: role.key }))} />
                          <i className={`pi ${ROLE_COPY[role.key]?.icon ?? "pi-user"}`} aria-hidden="true" />
                          <span className="vz-option-title">{role.label}</span>
                          <span className="vz-option-hint">{ROLE_COPY[role.key]?.hint}</span>
                        </label>
                      ))}
                    </div>
                  </fieldset>

                  <fieldset className="vz-field">
                    <legend className="ds-label">Voz</legend>
                    <div className="vz-voices">
                      {(catalog?.voices ?? []).map((item) => (
                        <div key={item.id} className="vz-option vz-voice">
                          <label className="vz-voice-pick">
                            <input type="radio" name="vz-voice" value={item.id} checked={draft.voice === item.id} onChange={() => setDraft((c) => ({ ...c, voice: item.id }))} />
                            <span className="vz-option-title">{item.label}</span>
                            <span className="vz-option-hint">
                              {item.accent} · {item.gender}
                            </span>
                          </label>
                          <button
                            type="button"
                            className="vz-icon-btn"
                            onClick={() => void preview(item.id)}
                            disabled={previewing !== null}
                            aria-label={`Escuchar a ${item.label}`}
                            title="Escuchar muestra"
                          >
                            <i className={`pi ${previewing === item.id ? "pi-spin pi-spinner" : "pi-volume-up"}`} aria-hidden="true" />
                          </button>
                        </div>
                      ))}
                    </div>
                  </fieldset>

                  <div className="vz-sliders">
                    <label className="vz-slider">
                      <span className="ds-label">Velocidad</span>
                      <input type="range" min={-30} max={30} step={5} value={draft.rate} onChange={(e) => setDraft((c) => ({ ...c, rate: Number(e.target.value) }))} />
                      <output className="ds-mono">{draft.rate > 0 ? `+${draft.rate}` : draft.rate}%</output>
                    </label>
                    <label className="vz-slider">
                      <span className="ds-label">Largo máximo hablado</span>
                      <input
                        type="range"
                        min={200}
                        max={1500}
                        step={50}
                        value={draft.max_spoken_chars}
                        onChange={(e) => setDraft((c) => ({ ...c, max_spoken_chars: Number(e.target.value) }))}
                      />
                      <output className="ds-mono">≈{Math.round(draft.max_spoken_chars / 15)} s</output>
                    </label>
                  </div>

                  <label className="vz-field">
                    <span className="ds-label">Saludo (opcional, también se usa en la muestra de voz)</span>
                    <textarea
                      className="vz-input"
                      rows={2}
                      maxLength={300}
                      value={draft.greeting}
                      placeholder="Hola, soy Jarvis. ¿En qué te ayudo?"
                      onChange={(e) => setDraft((c) => ({ ...c, greeting: e.target.value }))}
                    />
                  </label>

                  <footer className="vz-card-foot">
                    <span className="ds-mono-muted">{saved?.updated_at ? `Guardado ${new Date(saved.updated_at * 1000).toLocaleString("es-CL")}` : "Sin guardar"}</span>
                    <button type="button" className="ds-btn ds-btn--primary vz-btn" onClick={() => void save()} disabled={saving || !dirty} data-testid="voice-save">
                      <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" /> {dirty ? "Guardar cambios" : "Guardado"}
                    </button>
                  </footer>
                </section>

                <section className="ds-panel vz-card" aria-labelledby="vz-engine-title">
                  <header className="vz-card-head">
                    <div>
                      <h3 id="vz-engine-title">Motor de voz</h3>
                      <p className="vz-sub">Se configura en el servidor (VOICE_STT / VOICE_TTS); si uno falla, responde el siguiente.</p>
                    </div>
                  </header>
                  <ol className="vz-chain" aria-label="Voz a texto">
                    <li className="vz-chain-head">Entender</li>
                    {(engine?.stt ?? []).map((name, index) => (
                      <li key={name} className={index === 0 ? "is-primary" : ""}>
                        <span>{PROVIDER_LABEL[name] ?? name}</span>
                        {name === "chileno" ? <span className="vz-pill">{engine?.chileno}</span> : null}
                        {name === "openai" ? <span className="vz-pill">{engine?.openai_key ? "clave lista" : "sin clave"}</span> : null}
                      </li>
                    ))}
                  </ol>
                  <ol className="vz-chain" aria-label="Texto a voz">
                    <li className="vz-chain-head">Hablar</li>
                    {(engine?.tts ?? []).map((name, index) => (
                      <li key={name} className={index === 0 ? "is-primary" : ""}>
                        <span>{PROVIDER_LABEL[name] ?? name}</span>
                      </li>
                    ))}
                  </ol>
                </section>
              </div>

              {/* ---------------------------------------------------------- prueba */}
              <section className="ds-panel vz-card vz-test" aria-labelledby="vz-test-title">
                <header className="vz-card-head">
                  <div>
                    <h3 id="vz-test-title">Probar en vivo</h3>
                    <p className="vz-sub">Usa la configuración guardada. Funciona aunque el canal esté inactivo.</p>
                  </div>
                  <button
                    type="button"
                    className="ds-btn ds-btn--outline ds-btn--sm vz-btn"
                    onClick={() => {
                      setTurns([]);
                      setSessionId(newSessionId());
                    }}
                    disabled={turns.length === 0 || mic !== "idle"}
                  >
                    <i className="pi pi-refresh" aria-hidden="true" /> Nueva conversación
                  </button>
                </header>

                <div className="vz-stage" data-state={mic}>
                  <button
                    type="button"
                    className="vz-mic"
                    aria-pressed={mic === "recording" || mic === "arming"}
                    aria-describedby="vz-mic-hint"
                    disabled={mic === "thinking" || loading}
                    style={{ ["--level" as string]: level.toFixed(3) }}
                    onPointerDown={(e) => {
                      e.currentTarget.setPointerCapture(e.pointerId);
                      startRecording();
                    }}
                    onPointerUp={() => void stopRecording()}
                    onPointerCancel={() => void stopRecording()}
                    onKeyDown={(e) => onMicKey(e, true)}
                    onKeyUp={(e) => onMicKey(e, false)}
                    data-testid="voice-mic"
                  >
                    <span className="vz-mic-ring" aria-hidden="true" />
                    <i className={`pi ${mic === "thinking" ? "pi-spin pi-spinner" : "pi-microphone"}`} aria-hidden="true" />
                    <span className="vz-visually-hidden">{micLabel}</span>
                  </button>
                  <p className="vz-mic-label" aria-live="polite">
                    {micLabel}
                  </p>
                  <p id="vz-mic-hint" className="vz-sub">
                    Con el teclado: mantén Espacio sobre el botón.
                  </p>
                </div>

                <form className="vz-typed" onSubmit={submitText}>
                  <label className="vz-visually-hidden" htmlFor="vz-typed-input">
                    O escribe lo que dirías
                  </label>
                  <input
                    id="vz-typed-input"
                    className="vz-input"
                    value={typed}
                    onChange={(e) => setTyped(e.target.value)}
                    placeholder="…o escribe lo que dirías y escucha la respuesta"
                    disabled={mic !== "idle"}
                  />
                  <button type="submit" className="ds-btn ds-btn--secondary vz-btn" disabled={!typed.trim() || mic !== "idle"}>
                    <i className="pi pi-send" aria-hidden="true" /> Enviar
                  </button>
                </form>

                {testError ? (
                  <p className="vz-error" role="alert">
                    <i className="pi pi-exclamation-circle" aria-hidden="true" /> {testError}
                  </p>
                ) : null}

                <div className="vz-log" aria-live="polite" data-testid="voice-log">
                  {turns.length === 0 ? (
                    <div className="vz-empty">
                      <i className="pi pi-comments" aria-hidden="true" />
                      <p>Mantén el micrófono y pregúntale algo de su conocimiento. Verás qué entendió, qué respondió y cuánto tardó cada paso.</p>
                    </div>
                  ) : null}
                  {turns.map((turn) => {
                    const t = turn.timings_ms;
                    const total = Math.max(1, (t.stt ?? 0) + (t.agent ?? 0) + (t.tts ?? 0));
                    return (
                      <article key={turn.id} className="vz-turn">
                        <div className="vz-bubble vz-bubble--user">
                          <span className="vz-bubble-meta">
                            <i className={`pi ${turn.stt_provider ? "pi-microphone" : "pi-pencil"}`} aria-hidden="true" />
                            {turn.stt_provider ? `Entendí (${PROVIDER_LABEL[turn.stt_provider] ?? turn.stt_provider})` : "Escribiste"}
                          </span>
                          <p>{turn.transcript}</p>
                        </div>
                        <div className="vz-bubble vz-bubble--agent">
                          <span className="vz-bubble-meta">
                            <i className="pi pi-sparkles" aria-hidden="true" /> Respuesta
                            {turn.sources.length ? <span className="vz-pill">{turn.sources.length} fuente(s)</span> : null}
                            {turn.route ? <span className="vz-pill ds-mono">{turn.route}</span> : null}
                          </span>
                          <p>{turn.answer}</p>
                          {turn.display_blocks.length ? <DisplayBlocks blocks={turn.display_blocks} onFollowUp={(text, sendNow) => (sendNow ? void runTurn({ text }) : setTyped(text))} /> : null}
                          <div className="vz-turn-foot">
                            {turn.speech ? (
                              <button type="button" className="vz-icon-btn" onClick={() => play(turn.speech!.audio_base64, turn.speech!.mime_type)} aria-label="Escuchar de nuevo">
                                <i className="pi pi-play" aria-hidden="true" />
                              </button>
                            ) : (
                              <span className="vz-pill vz-pill--warn" title={turn.speech_error ?? ""}>
                                sin audio
                              </span>
                            )}
                            <div className="vz-timeline" role="img" aria-label={`Entender ${formatMs(t.stt)}, pensar ${formatMs(t.agent)}, hablar ${formatMs(t.tts)}`}>
                              {t.stt !== undefined ? <span className="vz-seg vz-seg--stt" style={{ flexGrow: t.stt / total }} /> : null}
                              <span className="vz-seg vz-seg--agent" style={{ flexGrow: (t.agent ?? 0) / total }} />
                              {t.tts !== undefined ? <span className="vz-seg vz-seg--tts" style={{ flexGrow: t.tts / total }} /> : null}
                            </div>
                            <span className="vz-timings ds-mono">
                              {t.stt !== undefined ? `entender ${formatMs(t.stt)} · ` : ""}pensar {formatMs(t.agent)}
                              {t.tts !== undefined ? ` · hablar ${formatMs(t.tts)}` : ""}
                            </span>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                  <div ref={logEndRef} />
                </div>
              </section>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
