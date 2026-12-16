"""Servicio de evaluacion RAG por agente (dataset, generacion, corridas en segundo plano).

Cada caso ejecuta la recuperacion + generacion REAL del agente (AgentService._chat_inner,
el mismo camino que el chat, sin sesion ni auditoria) y luego las cuatro metricas con
el LLM juez del tenant. Las corridas se ejecutan en un hilo y se consultan por polling.
"""

from __future__ import annotations

import logging
import random
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import joblib

from clasificacion_langchain.usage.budget import agent_spend
from clasificacion_langchain.evaluation.rag_eval_store import RagEvalStore
from clasificacion_langchain.evaluation.rag_judge import EvalConfigError, LlmJudge, build_judge_for_agent
from clasificacion_langchain.evaluation.rag_metrics import (
    METRIC_KEYS,
    EvalContext,
    EvalJudge,
    evaluate_case,
    mean_or_none,
)

logger = logging.getLogger(__name__)

MAX_CASES_PER_RUN = 20
MAX_CASES_PER_DATASET = 100
RUN_CONCURRENCY = 3
RUN_JOB_KIND = "rag_eval_run"
MIN_TOP_K = 1
MAX_TOP_K = 10
DEFAULT_TOP_K = 4  # mismo default que AgentChatRequestPayload.top_k
VALID_ORIGINS = {"manual", "generated", "conversation"}


class RagEvalValidationError(Exception):
    pass


class RagEvalNotFoundError(Exception):
    pass


def _normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", (text or "").lower())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


_GREETING_RE = re.compile(r"^(hola|buenas|buenos dias|buenas tardes|gracias|ok|chao|adios|hi|hello)\b")


def load_index_chunks(index_path: str | Path) -> list[Any]:
    """Chunks reales del indice del agente (tfidf, dense o hibrido)."""
    path = Path(index_path)
    if not path.exists():
        return []
    artifact = joblib.load(path)
    if not isinstance(artifact, dict):
        return []
    index_type = artifact.get("index_type", "")
    if index_type == "dense_openai":
        return list(artifact.get("chunks") or [])
    if index_type == "hybrid_openai":
        tfidf = artifact.get("tfidf") or {}
        dense = artifact.get("dense") or {}
        return list(tfidf.get("chunks") or dense.get("chunks") or [])
    return list(artifact.get("chunks") or [])


class RagEvaluationService:
    def __init__(
        self,
        store: RagEvalStore,
        agent_service: Any,
        chat_audit_service: Any = None,
        judge_factory: Callable[[Any, Any], EvalJudge] | None = None,
        validate_judge: bool = True,
    ) -> None:
        self.store = store
        self.agent_service = agent_service
        self.chat_audit_service = chat_audit_service
        self.judge_factory = judge_factory or build_judge_for_agent
        self.validate_judge = validate_judge
        self._active: dict[str, threading.Thread] = {}
        self._active_lock = threading.Lock()
        # Cola durable (operations/background_jobs.py): la corrida la ejecuta el worker y sobrevive a un reinicio.
        self.jobs: Any = None

    def use_background_jobs(self, jobs: Any) -> None:
        self.jobs = jobs
        jobs.register(RUN_JOB_KIND, self._run_job_payload)

    def _run_job_payload(self, payload: dict[str, Any]) -> None:
        run_id = str(payload.get("run_id") or "")
        company_id = str(payload.get("company_id") or "")
        agent_id = str(payload.get("agent_id") or "")
        run = self.store.get_run(company_id, agent_id, run_id)
        if run is None or run.get("status") != "running":
            return  # job repetido o corrida ya cerrada
        agent = self.agent_service.repository.get_agent(agent_id)
        if agent is None or agent.company_id != company_id:
            self.store.finish_run(run_id, "failed", {"error": "El agente ya no existe"})
            return
        wanted = set(payload.get("case_ids") or [])
        cases = [case for case in self.list_cases(agent) if case["case_id"] in wanted]
        if not cases:
            self.store.finish_run(run_id, "failed", {"error": "Los casos de la corrida ya no existen"})
            return
        try:
            judge = self._judge(agent)
        except Exception as exc:  # noqa: BLE001 - p. ej. la clave del tenant se borro entre encolar y ejecutar
            self.store.finish_run(run_id, "failed", {"error": str(exc)[:500]})
            return
        self._execute_run(agent, run_id, cases, int(payload.get("top_k") or DEFAULT_TOP_K), judge)

    # -------------------------------------------------------------- dataset

    def list_cases(self, agent: Any) -> list[dict[str, Any]]:
        return self.store.list_cases(agent.company_id, agent.agent_id)

    @staticmethod
    def _clean_case_input(question: str | None, reference_answer: str | None) -> tuple[str, str | None]:
        q = (question or "").strip()
        ref = (reference_answer or "").strip() or None
        if len(q) < 5:
            raise RagEvalValidationError("La pregunta debe tener al menos 5 caracteres")
        if len(q) > 1000:
            raise RagEvalValidationError("La pregunta no puede superar 1000 caracteres")
        if ref is not None and len(ref) > 4000:
            raise RagEvalValidationError("La respuesta esperada no puede superar 4000 caracteres")
        return q, ref

    def _ensure_capacity(self, agent: Any, extra: int = 1) -> None:
        if len(self.list_cases(agent)) + extra > MAX_CASES_PER_DATASET:
            raise RagEvalValidationError(f"El dataset admite como maximo {MAX_CASES_PER_DATASET} casos")

    def create_case(self, agent: Any, question: str, reference_answer: str | None) -> dict[str, Any]:
        q, ref = self._clean_case_input(question, reference_answer)
        self._ensure_capacity(agent)
        return self.store.create_case(agent.company_id, agent.agent_id, q, ref, "manual")

    def update_case(self, agent: Any, case_id: str, question: str, reference_answer: str | None) -> dict[str, Any]:
        q, ref = self._clean_case_input(question, reference_answer)
        updated = self.store.update_case(agent.company_id, agent.agent_id, case_id, q, ref)
        if updated is None:
            raise RagEvalNotFoundError("Caso de evaluacion no encontrado")
        return updated

    def delete_case(self, agent: Any, case_id: str) -> None:
        if not self.store.delete_case(agent.company_id, agent.agent_id, case_id):
            raise RagEvalNotFoundError("Caso de evaluacion no encontrado")

    def _judge(self, agent: Any) -> EvalJudge:
        judge = self.judge_factory(self.agent_service, agent)
        if self.validate_judge and isinstance(judge, LlmJudge):
            try:
                judge.ping()
            except Exception as exc:  # noqa: BLE001
                raise EvalConfigError(f"El LLM juez no responde ({judge.provider}/{judge.model}): {exc}") from exc
        return judge

    def generate_from_knowledge(self, agent: Any, count: int = 5) -> list[dict[str, Any]]:
        count = max(1, min(int(count or 5), 10))
        self._ensure_capacity(agent, extra=count)
        if not self.agent_service.ensure_index_local(agent):
            raise RagEvalValidationError("El agente no tiene indice. Reconstruye el indice antes de generar casos.")
        chunks = [c for c in load_index_chunks(agent.index_path) if len((getattr(c, "text", "") or "").strip()) >= 120]
        if not chunks:
            raise RagEvalValidationError("El indice del agente no tiene fragmentos con texto suficiente.")
        judge = self._judge(agent)
        sample = random.sample(chunks, k=min(count, len(chunks)))
        existing = {_normalize(c["question"]) for c in self.list_cases(agent)}

        def _one(chunk: Any) -> dict[str, Any] | None:
            with agent_spend(agent, "evaluation"):
                return _generate_case(chunk)

        def _generate_case(chunk: Any) -> dict[str, Any] | None:
            payload = judge.json(
                "generate_case",
                (
                    "Eres un generador de datasets de evaluacion RAG. A partir del fragmento, escribe UNA "
                    "pregunta realista que un usuario haria y que el fragmento responde, y la respuesta "
                    "esperada usando SOLO informacion del fragmento (1-3 frases). En espanol. "
                    'Responde SOLO JSON: {"question": "...", "reference_answer": "..."}'
                ),
                f"Fragmento (fuente: {getattr(chunk, 'source', '')}):\n{(chunk.text or '')[:2500]}",
            )
            question = str(payload.get("question") or "").strip()
            reference = str(payload.get("reference_answer") or "").strip()
            if len(question) < 5 or not reference:
                return None
            return {"question": question[:1000], "reference": reference[:4000], "source": getattr(chunk, "source", "")}

        with ThreadPoolExecutor(max_workers=min(4, len(sample))) as pool:
            generated = list(pool.map(_one, sample))

        created = []
        for item in generated:
            if not item or _normalize(item["question"]) in existing:
                continue
            existing.add(_normalize(item["question"]))
            created.append(
                self.store.create_case(
                    agent.company_id, agent.agent_id, item["question"], item["reference"], "generated", item["source"]
                )
            )
        if not created:
            raise RagEvalValidationError("El LLM no genero casos validos. Intenta nuevamente.")
        return created

    def sample_conversation_questions(self, agent: Any, count: int = 5) -> list[dict[str, Any]]:
        count = max(1, min(int(count or 5), 20))
        self._ensure_capacity(agent, extra=1)
        if self.chat_audit_service is None:
            raise RagEvalValidationError("La auditoria de conversaciones no esta habilitada en este motor.")
        conversations = self.chat_audit_service.list_conversations(
            company_id=agent.company_id, agent_id=agent.agent_id, status=None, limit=200
        )
        existing = {_normalize(c["question"]) for c in self.list_cases(agent)}
        candidates: dict[str, tuple[str, str]] = {}
        for conv in conversations:
            for message in self.chat_audit_service.list_messages(
                company_id=agent.company_id, agent_id=agent.agent_id, session_id=conv.session_id, channel=conv.channel
            ):
                if message.role != "user":
                    continue
                text = (message.message_text or "").strip()
                key = _normalize(text)
                if len(key) < 12 or len(key.split()) < 3 or _GREETING_RE.match(key) and len(key.split()) < 5:
                    continue
                if key in existing or key in candidates:
                    continue
                candidates[key] = (text[:1000], conv.session_id)
        if not candidates:
            raise RagEvalValidationError(
                "No hay preguntas reales nuevas en las conversaciones del agente para agregar."
            )
        picked = random.sample(list(candidates.values()), k=min(count, len(candidates)))
        room = MAX_CASES_PER_DATASET - len(existing)
        return [
            self.store.create_case(agent.company_id, agent.agent_id, text, None, "conversation", session_id)
            for text, session_id in picked[: max(0, room)]
        ]

    # -------------------------------------------------------------- corridas

    def list_runs(self, agent: Any, limit: int = 30) -> list[dict[str, Any]]:
        return self.store.list_runs(agent.company_id, agent.agent_id, limit)

    def get_run(self, agent: Any, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(agent.company_id, agent.agent_id, run_id)
        if run is None:
            raise RagEvalNotFoundError("Corrida de evaluacion no encontrada")
        run["results"] = self.store.list_results(run_id)
        return run

    def start_run(
        self,
        agent: Any,
        top_k: int | None = None,
        case_ids: list[str] | None = None,
        background: bool = True,
    ) -> dict[str, Any]:
        top_k = int(top_k or DEFAULT_TOP_K)
        if top_k < MIN_TOP_K or top_k > MAX_TOP_K:
            raise RagEvalValidationError(f"top_k debe estar entre {MIN_TOP_K} y {MAX_TOP_K}")
        cases = self.list_cases(agent)
        if case_ids:
            wanted = set(case_ids)
            cases = [c for c in cases if c["case_id"] in wanted]
        if not cases:
            raise RagEvalValidationError("El dataset de evaluacion esta vacio. Agrega casos antes de ejecutar.")
        if len(cases) > MAX_CASES_PER_RUN:
            raise RagEvalValidationError(
                f"Una corrida admite como maximo {MAX_CASES_PER_RUN} casos (el dataset tiene {len(cases)}). "
                "Selecciona un subconjunto."
            )
        with self._active_lock:
            busy = any(key.startswith(f"{agent.agent_id}:") and thread.is_alive() for key, thread in self._active.items())
        if busy or (self._queued(background) and self.store.has_running(agent.company_id, agent.agent_id)):
            raise RagEvalValidationError("Ya hay una evaluacion en curso para este agente.")

        judge = self._judge(agent)  # lanza EvalConfigError sin crear corrida
        run = self.store.create_run(
            company_id=agent.company_id,
            agent_id=agent.agent_id,
            top_k=top_k,
            cases_total=len(cases),
            judge_provider=getattr(judge, "provider", "custom"),
            judge_model=getattr(judge, "model", "custom"),
            embedding_method=getattr(judge, "embedding_method", "custom"),
            rag_backend=getattr(agent, "rag_backend", None),
        )
        run_id = run["run_id"]
        if not background:
            self._execute_run(agent, run_id, cases, top_k, judge)
            return self.get_run(agent, run_id)
        if self._queued(background):
            try:
                self.jobs.submit(RUN_JOB_KIND, company_id=agent.company_id, agent_id=agent.agent_id, payload={
                    "run_id": run_id, "agent_id": agent.agent_id, "company_id": agent.company_id, "top_k": top_k,
                    "case_ids": [case["case_id"] for case in cases],
                })
            except Exception as exc:  # noqa: BLE001
                self.store.finish_run(run_id, "failed", {"error": f"No se pudo encolar la evaluacion: {exc}"[:500]})
            return self.get_run(agent, run_id)

        thread = threading.Thread(
            target=self._execute_run,
            args=(agent, run_id, cases, top_k, judge),
            name=f"rag-eval-{run_id}",
            daemon=True,
        )
        with self._active_lock:
            self._active[f"{agent.agent_id}:{run_id}"] = thread
        thread.start()
        return self.get_run(agent, run_id)

    def _queued(self, background: bool) -> bool:
        return background and self.jobs is not None and getattr(self.jobs, "durable", False)

    def _run_case(self, agent: Any, case: dict[str, Any], top_k: int, judge: EvalJudge) -> dict[str, Any]:
        question = case["question"]
        reference = case.get("reference_answer")
        base = {
            "case_id": case["case_id"],
            "question": question,
            "reference_answer": reference,
            "origin": case.get("origin"),
        }
        started = time.perf_counter()
        try:
            answer = self.agent_service._chat_inner(
                agent=agent,
                message=question,
                company_id=agent.company_id,
                top_k=top_k,
                session_id=None,
                channel="api",
            )
        except Exception as exc:  # noqa: BLE001
            return {**base, "error": f"El agente fallo al responder: {str(exc)[:300]}", "metrics": {}, "contexts": []}
        latency_ms = int((time.perf_counter() - started) * 1000)
        contexts = [
            EvalContext(text=chunk.text or "", source=chunk.source or "", score=float(chunk.score or 0.0))
            for chunk in (answer.retrieved_chunks or [])
        ]
        metrics = evaluate_case(judge, question, answer.answer or "", contexts, reference)
        return {
            **base,
            "answer": answer.answer,
            "response_mode": answer.response_mode,
            "latency_ms": latency_ms,
            "contexts": [
                {"rank": idx, "source": ctx.source, "score": round(ctx.score, 4), "text": ctx.text}
                for idx, ctx in enumerate(contexts, start=1)
            ],
            "metrics": {key: result.to_dict() for key, result in metrics.items()},
        }

    def _execute_run(self, agent: Any, run_id: str, cases: list[dict[str, Any]], top_k: int, judge: EvalJudge) -> None:
        results: list[dict[str, Any]] = []
        lock = threading.Lock()
        try:
            def _work(position: int, case: dict[str, Any]) -> None:
                with agent_spend(agent, "evaluation"):  # respuestas del agente + juez cuentan en el tope
                    result = self._run_case(agent, case, top_k, judge)
                self.store.add_result(run_id, position, result)
                with lock:
                    results.append(result)

            with ThreadPoolExecutor(max_workers=RUN_CONCURRENCY) as pool:
                futures = [pool.submit(_work, pos, case) for pos, case in enumerate(cases)]
                for future in futures:
                    future.result()

            aggregates = {
                key: mean_or_none([(r.get("metrics") or {}).get(key, {}).get("score") for r in results])
                for key in METRIC_KEYS
            }
            latencies = [r["latency_ms"] for r in results if r.get("latency_ms") is not None]
            recall_cases = sum(
                1 for r in results if (r.get("metrics") or {}).get("context_recall", {}).get("score") is not None
            )
            failed_cases = sum(1 for r in results if r.get("error"))
            all_none = all(value is None for value in aggregates.values())
            status = "failed" if all_none else "completed"
            error_text = None
            if failed_cases:
                error_text = f"{failed_cases} caso(s) fallaron al ejecutarse"
            if all_none:
                first_reason = next(
                    (
                        m.get("reason")
                        for r in results
                        for m in (r.get("metrics") or {}).values()
                        if isinstance(m, dict) and m.get("reason")
                    ),
                    None,
                )
                error_text = error_text or first_reason or "Ninguna metrica pudo calcularse"
            self.store.finish_run(
                run_id,
                status,
                {
                    **{k: (None if v is None else round(v, 4)) for k, v in aggregates.items()},
                    "recall_cases": recall_cases,
                    "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
                    "prompt_tokens": getattr(judge, "prompt_tokens", 0),
                    "completion_tokens": getattr(judge, "completion_tokens", 0),
                    "error": error_text,
                },
            )
            logger.info("rag_eval_run_finished run_id=%s status=%s aggregates=%s", run_id, status, aggregates)
        except Exception as exc:  # noqa: BLE001
            logger.exception("rag_eval_run_failed run_id=%s", run_id)
            self.store.finish_run(run_id, "failed", {"error": str(exc)[:500]})
        finally:
            with self._active_lock:
                self._active.pop(f"{agent.agent_id}:{run_id}", None)


_SERVICES: dict[int, RagEvaluationService] = {}
_SERVICES_LOCK = threading.Lock()


def get_rag_evaluation_service(runtime: Any) -> RagEvaluationService:
    """Instancia perezosa por RuntimeContainer (no requiere tocar runtime.py)."""
    key = id(runtime)
    with _SERVICES_LOCK:
        service = _SERVICES.get(key)
        if service is None:
            from clasificacion_langchain.runtime.builders import sqlite_db_path

            jobs = getattr(runtime, "background_jobs", None)
            durable = jobs is not None and getattr(jobs, "durable", False)
            store = RagEvalStore(sqlite_db_path(), interrupted_after_seconds=4 * 3600 if durable else 0.0)
            service = RagEvaluationService(
                store=store,
                agent_service=runtime.agent_service,
                chat_audit_service=getattr(runtime, "chat_audit_service", None),
            )
            if durable:
                service.use_background_jobs(jobs)
            _SERVICES[key] = service
        return service
