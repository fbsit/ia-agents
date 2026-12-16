"""Metricas de evaluacion RAG estilo RAGAS, implementadas sin dependencias extra.

Cada metrica recibe un "juez" (LLM + embeddings) y devuelve un MetricResult con
score en [0, 1] (o None si no es computable), un motivo corto y detalles para
mostrar en la consola. La matematica esta separada en funciones puras para que
los tests unitarios puedan validarla con un juez falso determinista.

- Faithfulness: afirmaciones de la respuesta soportadas por los contextos / total.
- Answer Relevance: coseno medio entre la pregunta original y N preguntas que el
  LLM genera a partir de la respuesta; 0 si la respuesta es evasiva.
- Context Precision: precision@k promedio sobre los chunks relevantes (ponderada
  por rango, como RAGAS).
- Context Recall: enunciados de la respuesta esperada atribuibles a los
  contextos / total. Requiere respuesta esperada; si no hay, es None.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Protocol


class EvalJudge(Protocol):
    """Contrato minimo del juez: una llamada JSON y embeddings."""

    def json(self, task: str, system: str, user: str) -> dict[str, Any]:
        ...

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


@dataclass
class EvalContext:
    text: str
    source: str = ""
    score: float = 0.0


@dataclass
class MetricResult:
    score: float | None
    reason: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": None if self.score is None else round(float(self.score), 4),
            "reason": self.reason,
            "details": self.details,
        }


MAX_CONTEXT_CHARS = 1800
NONCOMMITTAL_PENALTY_REASON = "La respuesta es evasiva o no se compromete con una respuesta."


# --------------------------------------------------------------------------
# Matematica pura
# --------------------------------------------------------------------------


def safe_ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return max(0.0, min(1.0, numerator / denominator))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def rank_weighted_precision(verdicts: list[bool]) -> float:
    """Context precision de RAGAS: sum_k(precision@k * v_k) / total_relevantes."""
    relevant_total = sum(1 for item in verdicts if item)
    if relevant_total == 0:
        return 0.0
    hits = 0
    acc = 0.0
    for k, relevant in enumerate(verdicts, start=1):
        if relevant:
            hits += 1
            acc += hits / k
    return acc / relevant_total


def answer_relevance_score(
    question_vector: list[float],
    generated_vectors: list[list[float]],
    noncommittal: bool,
) -> float:
    if noncommittal or not generated_vectors:
        return 0.0
    sims = [max(0.0, cosine_similarity(question_vector, vec)) for vec in generated_vectors]
    return max(0.0, min(1.0, sum(sims) / len(sims)))


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value >= 1
    text = str(value or "").strip().lower()
    return text in {"1", "true", "yes", "si", "sí", "supported", "relevant", "verdadero"}


def _clip(text: str, limit: int = MAX_CONTEXT_CHARS) -> str:
    value = (text or "").strip()
    return value if len(value) <= limit else value[: limit - 3] + "..."


def _numbered_contexts(contexts: list[EvalContext]) -> str:
    return "\n\n".join(
        f"[{idx}] (fuente: {ctx.source or 'desconocida'})\n{_clip(ctx.text)}"
        for idx, ctx in enumerate(contexts, start=1)
    )


def _str_list(value: Any, limit: int = 20) -> list[str]:
    if not isinstance(value, list):
        return []
    items = [str(item).strip() for item in value if str(item or "").strip()]
    return items[:limit]


# --------------------------------------------------------------------------
# Lexical fallback para embeddings (solo si no hay proveedor de embeddings)
# --------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z0-9áéíóúñü]+", re.IGNORECASE)


def lexical_vectors(texts: list[str]) -> list[list[float]]:
    vocab: dict[str, int] = {}
    bags: list[dict[int, float]] = []
    for text in texts:
        bag: dict[int, float] = {}
        for token in _TOKEN_RE.findall((text or "").lower()):
            if len(token) < 3:
                continue
            idx = vocab.setdefault(token, len(vocab))
            bag[idx] = bag.get(idx, 0.0) + 1.0
        bags.append(bag)
    size = len(vocab)
    return [[bag.get(i, 0.0) for i in range(size)] for bag in bags]


# --------------------------------------------------------------------------
# Metricas
# --------------------------------------------------------------------------

_JSON_RULE = "Responde SOLO con un objeto JSON valido, sin texto adicional."


def faithfulness(judge: EvalJudge, question: str, answer: str, contexts: list[EvalContext]) -> MetricResult:
    if not (answer or "").strip():
        return MetricResult(None, "La respuesta esta vacia.")

    extracted = judge.json(
        "faithfulness_claims",
        (
            "Eres un evaluador de sistemas RAG. Descompone la respuesta en afirmaciones "
            "atomicas y verificables (hechos concretos). Ignora saludos, cortesias y "
            "ofrecimientos de ayuda. " + _JSON_RULE + ' Formato: {"claims": ["..."]}'
        ),
        f"Pregunta: {question}\n\nRespuesta:\n{answer}",
    )
    claims = _str_list(extracted.get("claims"))
    if not claims:
        return MetricResult(
            None,
            "La respuesta no contiene afirmaciones verificables.",
            {"claims": [], "unsupported_claims": []},
        )

    if not contexts:
        return MetricResult(
            0.0,
            "No se recupero contexto: ninguna afirmacion puede estar respaldada.",
            {
                "claims": [{"claim": c, "supported": False, "reason": "Sin contexto"} for c in claims],
                "unsupported_claims": claims,
            },
        )

    claims_block = "\n".join(f"{idx}. {claim}" for idx, claim in enumerate(claims, start=1))
    verified = judge.json(
        "faithfulness_verify",
        (
            "Eres un evaluador estricto. Para cada afirmacion decide si se puede inferir "
            "DIRECTAMENTE del contexto entregado (no uses conocimiento externo). "
            + _JSON_RULE
            + ' Formato: {"verdicts": [{"index": 1, "supported": true, "reason": "breve"}]}'
        ),
        f"Contexto:\n{_numbered_contexts(contexts)}\n\nAfirmaciones:\n{claims_block}",
    )
    verdict_map: dict[int, tuple[bool, str]] = {}
    for item in verified.get("verdicts") or []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        verdict_map[idx] = (_as_bool(item.get("supported")), str(item.get("reason") or "").strip())

    rows = []
    supported = 0
    unsupported: list[str] = []
    for idx, claim in enumerate(claims, start=1):
        ok, reason = verdict_map.get(idx, (False, "Sin veredicto del juez"))
        rows.append({"claim": claim, "supported": ok, "reason": reason})
        if ok:
            supported += 1
        else:
            unsupported.append(claim)

    score = safe_ratio(supported, len(claims))
    reason = (
        f"{supported} de {len(claims)} afirmaciones respaldadas por el contexto."
        if unsupported
        else f"Las {len(claims)} afirmaciones estan respaldadas por el contexto."
    )
    return MetricResult(score, reason, {"claims": rows, "unsupported_claims": unsupported})


def answer_relevance(
    judge: EvalJudge,
    question: str,
    answer: str,
    contexts: list[EvalContext],
    n_questions: int = 3,
) -> MetricResult:
    if not (answer or "").strip():
        return MetricResult(None, "La respuesta esta vacia.")

    generated = judge.json(
        "answer_relevance_questions",
        (
            f"Genera {n_questions} preguntas distintas que la siguiente respuesta contesta "
            "directamente, en el mismo idioma. Indica ademas si la respuesta es evasiva "
            "(noncommittal = true cuando dice que no sabe, que no tiene informacion o no se "
            "compromete). " + _JSON_RULE + ' Formato: {"questions": ["..."], "noncommittal": false}'
        ),
        f"Respuesta:\n{answer}\n\nContexto de apoyo:\n{_numbered_contexts(contexts[:3]) or 'Sin contexto'}",
    )
    questions = _str_list(generated.get("questions"), limit=n_questions)
    noncommittal = _as_bool(generated.get("noncommittal"))
    if not questions:
        return MetricResult(0.0, "El juez no pudo derivar preguntas de la respuesta.", {"generated_questions": []})

    vectors = judge.embed([question, *questions])
    similarities = [round(max(0.0, cosine_similarity(vectors[0], vec)), 4) for vec in vectors[1:]]
    score = answer_relevance_score(vectors[0], vectors[1:], noncommittal)
    if noncommittal:
        reason = NONCOMMITTAL_PENALTY_REASON
    else:
        reason = f"Similitud media {score:.2f} entre la pregunta y {len(questions)} preguntas derivadas de la respuesta."
    return MetricResult(
        score,
        reason,
        {
            "generated_questions": [
                {"question": q, "similarity": s} for q, s in zip(questions, similarities)
            ],
            "noncommittal": noncommittal,
        },
    )


def context_precision(
    judge: EvalJudge,
    question: str,
    contexts: list[EvalContext],
    reference: str | None,
    answer: str,
) -> MetricResult:
    if not contexts:
        return MetricResult(None, "No se recuperaron contextos.", {"verdicts": []})

    target_label = "Respuesta esperada" if (reference or "").strip() else "Respuesta del agente"
    target = (reference or "").strip() or (answer or "").strip()
    judged = judge.json(
        "context_precision",
        (
            "Eres un evaluador de recuperacion. Para cada fragmento numerado decide si es "
            "util para responder la pregunta (contiene informacion usada o necesaria para la "
            f"{target_label.lower()}). " + _JSON_RULE
            + ' Formato: {"verdicts": [{"index": 1, "relevant": true, "reason": "breve"}]}'
        ),
        f"Pregunta: {question}\n{target_label}: {target}\n\nFragmentos:\n{_numbered_contexts(contexts)}",
    )
    verdict_map: dict[int, tuple[bool, str]] = {}
    for item in judged.get("verdicts") or []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        verdict_map[idx] = (_as_bool(item.get("relevant")), str(item.get("reason") or "").strip())

    verdicts: list[bool] = []
    rows = []
    for idx, ctx in enumerate(contexts, start=1):
        ok, reason = verdict_map.get(idx, (False, "Sin veredicto del juez"))
        verdicts.append(ok)
        rows.append({"index": idx, "source": ctx.source, "relevant": ok, "reason": reason})

    score = rank_weighted_precision(verdicts)
    relevant = sum(1 for v in verdicts if v)
    reason = f"{relevant} de {len(verdicts)} fragmentos relevantes (ponderado por posicion)."
    return MetricResult(score, reason, {"verdicts": rows, "judged_against": target_label})


def context_recall(
    judge: EvalJudge,
    question: str,
    contexts: list[EvalContext],
    reference: str | None,
) -> MetricResult:
    if not (reference or "").strip():
        return MetricResult(None, "Requiere respuesta esperada.", {"statements": []})
    if not contexts:
        return MetricResult(0.0, "No se recuperaron contextos: nada de la respuesta esperada esta cubierto.", {"statements": []})

    judged = judge.json(
        "context_recall",
        (
            "Divide la respuesta esperada en enunciados atomicos y, para cada uno, decide si "
            "puede atribuirse al contexto recuperado. " + _JSON_RULE
            + ' Formato: {"statements": [{"statement": "...", "attributed": true, "reason": "breve"}]}'
        ),
        f"Pregunta: {question}\nRespuesta esperada: {reference}\n\nContexto:\n{_numbered_contexts(contexts)}",
    )
    rows = []
    attributed = 0
    for item in judged.get("statements") or []:
        if not isinstance(item, dict):
            continue
        statement = str(item.get("statement") or "").strip()
        if not statement:
            continue
        ok = _as_bool(item.get("attributed"))
        rows.append({"statement": statement, "attributed": ok, "reason": str(item.get("reason") or "").strip()})
        if ok:
            attributed += 1

    if not rows:
        return MetricResult(None, "El juez no pudo descomponer la respuesta esperada.", {"statements": []})
    score = safe_ratio(attributed, len(rows))
    missing = [row["statement"] for row in rows if not row["attributed"]]
    reason = f"{attributed} de {len(rows)} enunciados de la respuesta esperada estan en el contexto."
    return MetricResult(score, reason, {"statements": rows, "missing_statements": missing})


METRIC_KEYS = ("faithfulness", "answer_relevance", "context_precision", "context_recall")


def evaluate_case(
    judge: EvalJudge,
    question: str,
    answer: str,
    contexts: list[EvalContext],
    reference: str | None,
) -> dict[str, MetricResult]:
    """Calcula las cuatro metricas; un fallo en una no invalida las demas."""
    results: dict[str, MetricResult] = {}
    calls = {
        "faithfulness": lambda: faithfulness(judge, question, answer, contexts),
        "answer_relevance": lambda: answer_relevance(judge, question, answer, contexts),
        "context_precision": lambda: context_precision(judge, question, contexts, reference, answer),
        "context_recall": lambda: context_recall(judge, question, contexts, reference),
    }
    for key, fn in calls.items():
        try:
            results[key] = fn()
        except Exception as exc:  # noqa: BLE001
            results[key] = MetricResult(None, f"Error del juez: {str(exc)[:240]}", {"error": True})
    return results


def mean_or_none(values: list[float | None]) -> float | None:
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None
    return sum(clean) / len(clean)
