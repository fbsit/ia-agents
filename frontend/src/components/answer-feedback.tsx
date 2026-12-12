"use client";

/* Voto de una respuesta del agente (POST /agents/{id}/feedback en platform-api, rol operador).
   El voto negativo pide opcionalmente un comentario y la respuesta esperada: alimentan la evaluación. */

import "./answer-feedback.css";
import { type FormEvent, useState } from "react";
import { readSession } from "@/lib/session";

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

type Rating = "up" | "down";

export type AnswerFeedbackProps = {
  agentId: string;
  companyId?: string;
  orgId?: string;
  question: string;
  answer: string;
  sources?: string[] | null;
  sessionId?: string;
  channel?: string;
};

async function sendFeedback(props: AnswerFeedbackProps, rating: Rating, comment: string, expected: string): Promise<void> {
  const token = readSession()?.accessToken;
  if (!token) throw new Error("La sesión expiró");
  const params = new URLSearchParams();
  if (props.companyId) params.set("company_id", props.companyId);
  if (props.orgId) params.set("org_id", props.orgId);
  const suffix = params.size ? `?${params.toString()}` : "";
  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(props.agentId)}/feedback${suffix}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      rating,
      question: props.question,
      answer: props.answer,
      sources: props.sources ?? [],
      comment: comment.trim() || undefined,
      expected_answer: expected.trim() || undefined,
      session_id: props.sessionId,
      source_channel: props.channel,
    }),
  });
  if (!response.ok) {
    let detail = `Error ${response.status}`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      /* sin cuerpo JSON */
    }
    throw new Error(detail);
  }
}

export function AnswerFeedback(props: AnswerFeedbackProps) {
  const [sent, setSent] = useState<Rating | null>(null);
  const [draft, setDraft] = useState(false);
  const [comment, setComment] = useState("");
  const [expected, setExpected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (rating: Rating) => {
    setBusy(true);
    setError("");
    try {
      await sendFeedback(props, rating, comment, expected);
      setSent(rating);
      setDraft(false);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar el voto");
    } finally {
      setBusy(false);
    }
  };

  if (sent) {
    return (
      <p className="af af-done" role="status">
        <i className={`pi ${sent === "up" ? "pi-thumbs-up-fill" : "pi-thumbs-down-fill"}`} aria-hidden="true" />
        Gracias, el voto quedó registrado.
      </p>
    );
  }

  const onSubmitDown = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void submit("down");
  };

  return (
    <div className="af">
      <div className="af-bar">
        <span>¿Sirvió esta respuesta?</span>
        <button type="button" className="af-btn" aria-label="Respuesta útil" disabled={busy} onClick={() => void submit("up")}>
          <i className="pi pi-thumbs-up" aria-hidden="true" />
        </button>
        <button
          type="button"
          className="af-btn"
          aria-label="Respuesta no útil"
          aria-expanded={draft}
          disabled={busy}
          onClick={() => setDraft((value) => !value)}
        >
          <i className="pi pi-thumbs-down" aria-hidden="true" />
        </button>
      </div>
      {draft ? (
        <form className="af-form" onSubmit={onSubmitDown}>
          <label>
            <span>Qué estuvo mal (opcional)</span>
            <textarea rows={2} value={comment} onChange={(event) => setComment(event.target.value)} maxLength={1000} />
          </label>
          <label>
            <span>Respuesta esperada (opcional, se usa en la evaluación)</span>
            <textarea rows={2} value={expected} onChange={(event) => setExpected(event.target.value)} maxLength={2000} />
          </label>
          <div className="af-actions">
            <button type="submit" className="ds-btn ds-btn--sm ds-btn--primary" disabled={busy}>
              Enviar voto negativo
            </button>
            <button type="button" className="ds-btn ds-btn--sm ds-btn--outline" onClick={() => setDraft(false)}>
              Cancelar
            </button>
          </div>
        </form>
      ) : null}
      {error ? (
        <p className="af-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}
