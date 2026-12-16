from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from clasificacion_langchain.evaluation.rag_eval_service import (  # noqa: E402
    RagEvalValidationError,
    RagEvaluationService,
)
from clasificacion_langchain.evaluation.rag_eval_store import RagEvalStore  # noqa: E402
from clasificacion_langchain.evaluation.rag_judge import _parse_json_object  # noqa: E402
from clasificacion_langchain.evaluation.rag_metrics import (  # noqa: E402
    EvalContext,
    answer_relevance,
    answer_relevance_score,
    context_precision,
    context_recall,
    cosine_similarity,
    evaluate_case,
    faithfulness,
    mean_or_none,
    rank_weighted_precision,
)
from clasificacion_langchain.rag.schemas import RAGAnswer, RetrievedChunk  # noqa: E402


@dataclass
class FakeJudge:
    """Juez determinista: devuelve respuestas fijas por tarea y vectores fijos por texto."""

    responses: dict[str, dict[str, Any]]
    vectors: dict[str, list[float]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    provider: str = "fake"
    model: str = "fake-judge"
    embedding_method: str = "fake"
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def json(self, task: str, system: str, user: str) -> dict[str, Any]:
        self.calls.append(task)
        value = self.responses.get(task)
        if isinstance(value, Exception):
            raise value
        return value or {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self.vectors.get(text, [0.0, 0.0, 1.0]) for text in texts]


CTX = [
    EvalContext("Felipe vive en Concepcion, Chile.", "cv.md", 0.9),
    EvalContext("Le gusta el futbol.", "hobbies.md", 0.5),
    EvalContext("Trabaja con Python y Java.", "cv.md", 0.4),
]


# ---------------------------------------------------------------- matematica


def test_rank_weighted_precision_matches_ragas_definition():
    assert rank_weighted_precision([True, True, True]) == pytest.approx(1.0)
    assert rank_weighted_precision([False, False]) == 0.0
    # relevantes en posiciones 1 y 3: (1/1 + 2/3) / 2
    assert rank_weighted_precision([True, False, True]) == pytest.approx((1 + 2 / 3) / 2)
    # el mismo chunk relevante pesa menos si llega tarde
    assert rank_weighted_precision([False, True]) == pytest.approx(0.5)
    assert rank_weighted_precision([True, False]) == pytest.approx(1.0)


def test_cosine_and_answer_relevance_score():
    assert cosine_similarity([1, 0], [1, 0]) == pytest.approx(1.0)
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    assert cosine_similarity([], [1]) == 0.0
    q = [1.0, 0.0]
    gens = [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]
    expected = (1.0 + 0.0 + (1 / 2**0.5)) / 3
    assert answer_relevance_score(q, gens, noncommittal=False) == pytest.approx(expected)
    assert answer_relevance_score(q, gens, noncommittal=True) == 0.0


def test_mean_or_none_ignores_missing():
    assert mean_or_none([None, None]) is None
    assert mean_or_none([0.5, None, 1.0]) == pytest.approx(0.75)


def test_parse_json_object_tolerates_wrapping_text():
    assert _parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}


# ------------------------------------------------------------------ metricas


def test_faithfulness_counts_supported_claims_and_lists_unsupported():
    judge = FakeJudge(
        {
            "faithfulness_claims": {"claims": ["Vive en Concepcion", "Tiene 40 anos", "Usa Python"]},
            "faithfulness_verify": {
                "verdicts": [
                    {"index": 1, "supported": True, "reason": "ctx 1"},
                    {"index": 2, "supported": False, "reason": "no aparece"},
                    {"index": 3, "supported": "true", "reason": "ctx 3"},
                ]
            },
        }
    )
    result = faithfulness(judge, "Quien es Felipe?", "...", CTX)
    assert result.score == pytest.approx(2 / 3)
    assert result.details["unsupported_claims"] == ["Tiene 40 anos"]


def test_faithfulness_without_claims_is_not_computable_and_without_context_is_zero():
    judge = FakeJudge({"faithfulness_claims": {"claims": []}})
    assert faithfulness(judge, "q", "Hola!", CTX).score is None
    judge = FakeJudge({"faithfulness_claims": {"claims": ["A", "B"]}})
    result = faithfulness(judge, "q", "A y B", [])
    assert result.score == 0.0
    assert "faithfulness_verify" not in judge.calls


def test_answer_relevance_uses_embeddings_and_penalizes_noncommittal():
    question = "Donde vive Felipe?"
    vectors = {question: [1.0, 0.0], "Donde vive?": [1.0, 0.0], "En que ciudad?": [0.6, 0.8]}
    judge = FakeJudge(
        {"answer_relevance_questions": {"questions": ["Donde vive?", "En que ciudad?"], "noncommittal": False}},
        vectors,
    )
    result = answer_relevance(judge, question, "Vive en Concepcion", CTX)
    assert result.score == pytest.approx((1.0 + 0.6) / 2)
    judge.responses["answer_relevance_questions"]["noncommittal"] = True
    assert answer_relevance(judge, question, "No lo se", CTX).score == 0.0


def test_context_precision_rank_weighted_with_judge_verdicts():
    judge = FakeJudge(
        {
            "context_precision": {
                "verdicts": [
                    {"index": 1, "relevant": True},
                    {"index": 2, "relevant": False},
                    {"index": 3, "relevant": True},
                ]
            }
        }
    )
    result = context_precision(judge, "q", CTX, "Vive en Concepcion y usa Python", "a")
    assert result.score == pytest.approx((1 + 2 / 3) / 2)
    assert [row["relevant"] for row in result.details["verdicts"]] == [True, False, True]
    assert result.details["judged_against"] == "Respuesta esperada"
    assert context_precision(judge, "q", [], None, "a").score is None


def test_context_recall_requires_reference():
    judge = FakeJudge(
        {
            "context_recall": {
                "statements": [
                    {"statement": "Vive en Concepcion", "attributed": True},
                    {"statement": "Nacio en 1990", "attributed": False},
                ]
            }
        }
    )
    assert context_recall(judge, "q", CTX, None).score is None
    assert context_recall(judge, "q", CTX, None).reason == "Requiere respuesta esperada."
    result = context_recall(judge, "q", CTX, "Vive en Concepcion. Nacio en 1990.")
    assert result.score == pytest.approx(0.5)
    assert result.details["missing_statements"] == ["Nacio en 1990"]


def test_evaluate_case_isolates_judge_errors():
    judge = FakeJudge(
        {
            "faithfulness_claims": RuntimeError("boom"),
            "answer_relevance_questions": {"questions": ["q"], "noncommittal": False},
            "context_precision": {"verdicts": [{"index": 1, "relevant": True}]},
        },
        {"q": [1.0, 0.0]},
    )
    results = evaluate_case(judge, "q", "respuesta", CTX[:1], None)
    assert results["faithfulness"].score is None
    assert "boom" in results["faithfulness"].reason
    assert results["answer_relevance"].score == pytest.approx(1.0)
    assert results["context_precision"].score == pytest.approx(1.0)
    assert results["context_recall"].score is None


# ------------------------------------------------------------------ servicio


@dataclass
class FakeAgent:
    agent_id: str = "agt1"
    company_id: str = "acme"
    org_id: str = "org1"
    rag_backend: str = "tfidf"
    index_path: str = "/nonexistent"
    openai_model: str = "gpt-4o-mini"


class FakeAgentService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def _chat_inner(self, *, agent, message, company_id, top_k, session_id, channel):
        self.calls.append((message, top_k))
        chunks = [
            RetrievedChunk(f"c{i}", company_id, "cv.md", f"texto {i}", 0.9 - i * 0.1, i) for i in range(top_k)
        ]
        return RAGAnswer(answer="Vive en Concepcion", company_id=company_id, sources=["cv.md"], retrieved_chunks=chunks)


def _service_judge() -> FakeJudge:
    return FakeJudge(
        {
            "faithfulness_claims": {"claims": ["Vive en Concepcion"]},
            "faithfulness_verify": {"verdicts": [{"index": 1, "supported": True}]},
            "answer_relevance_questions": {"questions": ["Donde vive?"], "noncommittal": False},
            "context_precision": {"verdicts": [{"index": 1, "relevant": True}, {"index": 2, "relevant": False}]},
            "context_recall": {"statements": [{"statement": "Vive en Concepcion", "attributed": True}]},
        },
        {"Donde vive Felipe?": [1.0, 0.0], "Donde vive?": [0.8, 0.6]},
    )


def test_service_dataset_crud_and_synchronous_run(tmp_path):
    store = RagEvalStore(str(tmp_path / "eval.db"))
    agent_service = FakeAgentService()
    judge = _service_judge()
    service = RagEvaluationService(store, agent_service, judge_factory=lambda *_: judge, validate_judge=False)
    agent = FakeAgent()

    with pytest.raises(RagEvalValidationError):
        service.start_run(agent, top_k=2, background=False)
    with pytest.raises(RagEvalValidationError):
        service.create_case(agent, "hey", None)

    c1 = service.create_case(agent, "Donde vive Felipe?", "Vive en Concepcion")
    c2 = service.create_case(agent, "Donde vive Felipe?", None)
    assert c1["origin"] == "manual"
    updated = service.update_case(agent, c2["case_id"], "Donde vive Felipe?", "  ")
    assert updated["reference_answer"] is None
    assert len(service.list_cases(agent)) == 2
    # aislamiento por agente
    assert service.list_cases(FakeAgent(agent_id="otro")) == []

    run = service.start_run(agent, top_k=2, background=False)
    assert run["status"] == "completed"
    assert run["cases_done"] == 2
    assert all(call[1] == 2 for call in agent_service.calls)
    agg = run["aggregates"]
    assert agg["faithfulness"] == pytest.approx(1.0)
    assert agg["answer_relevance"] == pytest.approx(0.8)
    assert agg["context_precision"] == pytest.approx(1.0)
    # recall solo en el caso con referencia
    assert agg["context_recall"] == pytest.approx(1.0)
    assert run["recall_cases"] == 1
    by_case = {r["case_id"]: r for r in run["results"]}
    assert by_case[c2["case_id"]]["metrics"]["context_recall"]["score"] is None
    assert len(by_case[c1["case_id"]]["contexts"]) == 2
    assert service.list_runs(agent)[0]["run_id"] == run["run_id"]

    service.delete_case(agent, c1["case_id"])
    assert len(service.list_cases(agent)) == 1


def test_service_rejects_invalid_top_k_and_marks_stale_runs(tmp_path):
    db = str(tmp_path / "eval.db")
    store = RagEvalStore(db)
    service = RagEvaluationService(store, FakeAgentService(), judge_factory=lambda *_: _service_judge(), validate_judge=False)
    agent = FakeAgent()
    service.create_case(agent, "Donde vive Felipe?", None)
    with pytest.raises(RagEvalValidationError):
        service.start_run(agent, top_k=11, background=False)
    running = store.create_run("acme", "agt1", 4, 1, "fake", "fake", "fake", "tfidf")
    assert running["status"] == "running"
    RagEvalStore(db)  # reinicio del motor
    assert store.get_run("acme", "agt1", running["run_id"])["status"] == "failed"
