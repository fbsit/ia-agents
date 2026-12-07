"""Reindexado asincrono, evaluaciones RAG y ejecuciones de triggers sobre la cola de segundo plano."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from clasificacion_langchain.agents.document_storage import RoutedDocumentStorage  # noqa: E402
from clasificacion_langchain.agents.index_builds import IndexBuildService, IndexBuildStore, build_payload  # noqa: E402
from clasificacion_langchain.connectors.triggers import TriggerRuntime  # noqa: E402
from clasificacion_langchain.evaluation.rag_eval_service import RagEvaluationService  # noqa: E402
from clasificacion_langchain.evaluation.rag_eval_store import RagEvalStore  # noqa: E402
from clasificacion_langchain.operations.background_jobs import BackgroundJobs, BackgroundJobStore, InMemoryJobQueue  # noqa: E402


def _db() -> str:
    return str(Path(tempfile.mkdtemp()) / f"q-{uuid4().hex}.db")


def _durable(db: str) -> BackgroundJobs:
    return BackgroundJobs("durable", store=BackgroundJobStore(db), queue=InMemoryJobQueue())


def _drain(jobs: BackgroundJobs) -> list[str]:
    results = []
    while True:
        job_id = jobs.queue.pop(timeout_seconds=1)
        if job_id is None:
            return results
        results.append(jobs.run_job(job_id))


class _FakeAgentService:
    def __init__(self, agent, *, fail: Exception | None = None) -> None:
        self.agent = agent
        self.fail = fail
        self.calls = 0
        self.repository = SimpleNamespace(get_agent=lambda agent_id: self.agent if agent_id == agent.agent_id else None)

    def rebuild_index(self, agent):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        return SimpleNamespace(backend="tfidf", total_documents=3, total_chunks=12)


def _agent(agent_id: str = "ag_1", company_id: str = "acme"):
    return SimpleNamespace(agent_id=agent_id, company_id=company_id, rag_backend="tfidf")


# ----------------------------------------------------------------- reindexado


def test_index_build_queued_then_done_by_worker() -> None:
    db = _db()
    jobs = _durable(db)
    agent = _agent()
    agent_service = _FakeAgentService(agent)
    service = IndexBuildService(IndexBuildStore(db), agent_service, jobs)

    build = service.start(agent)
    assert build["status"] == "queued"
    assert agent_service.calls == 0  # el request no construye nada

    assert _drain(jobs) == ["done"]
    done = service.get(agent, build["build_id"])
    assert done["status"] == "done"
    payload = build_payload(done)
    assert payload["backend"] == "tfidf" and payload["total_chunks"] == 12 and payload["duration_ms"] is not None


def test_index_build_reuses_active_build() -> None:
    db = _db()
    jobs = _durable(db)
    agent = _agent()
    service = IndexBuildService(IndexBuildStore(db), _FakeAgentService(agent), jobs)

    first = service.start(agent)
    second = service.start(agent)
    assert first["build_id"] == second["build_id"]
    assert jobs.store.counts() == {"queued": 1}


def test_index_build_failure_is_recorded_without_retry() -> None:
    db = _db()
    jobs = _durable(db)
    agent = _agent()
    agent_service = _FakeAgentService(agent, fail=ValueError("No se encontraron documentos validos"))
    service = IndexBuildService(IndexBuildStore(db), agent_service, jobs)

    build = service.start(agent)
    assert _drain(jobs) == ["done"]  # el job termina; el error queda en la fila del reindexado
    failed = service.get(agent, build["build_id"])
    assert failed["status"] == "failed" and "documentos" in failed["error"]
    assert agent_service.calls == 1


def test_index_build_is_scoped_to_agent_and_tenant() -> None:
    db = _db()
    jobs = BackgroundJobs("inline")
    agent = _agent()
    service = IndexBuildService(IndexBuildStore(db), _FakeAgentService(agent), jobs)
    build = service.start(agent)
    assert build["status"] == "done"  # inline: corre en el mismo request
    assert service.get(_agent("ag_1", "otra"), build["build_id"]) is None
    assert service.get(_agent("ag_2"), build["build_id"]) is None
    assert service.latest(_agent("ag_1", "otra")) is None


def test_abandoned_builds_are_closed_on_start() -> None:
    db = _db()
    store = IndexBuildStore(db, clock=lambda: 1000.0)
    store.create("acme", "ag_1")
    later = IndexBuildStore(db, clock=lambda: 5000.0)
    assert later.fail_abandoned(older_than=3600.0) == 1
    assert later.latest("ag_1")["status"] == "failed"


# ------------------------------------------------------- indice local obsoleto


class _FakeS3:
    def __init__(self) -> None:
        self.downloads = 0

    def download_artifact(self, agent_id: str, local_path: Path) -> bool:
        self.downloads += 1
        local_path.write_bytes(b"nuevo")
        return True


def test_stale_local_index_is_refreshed_from_bucket() -> None:
    s3 = _FakeS3()
    storage = RoutedDocumentStorage("s3", local_storage=None, s3_storage=s3)  # type: ignore[arg-type]
    path = Path(tempfile.mkdtemp()) / "index.joblib"
    path.write_bytes(b"viejo")
    old = time.time() - 3600
    os.utime(path, (old, old))

    assert storage.ensure_index_local("ag_1", path, indexed_at=time.time()) is True
    assert s3.downloads == 1 and path.read_bytes() == b"nuevo"

    # Copia fresca (la construyo este mismo proceso): no se vuelve a bajar.
    assert storage.ensure_index_local("ag_1", path, indexed_at=time.time()) is True
    assert s3.downloads == 1


# --------------------------------------------------------- evaluaciones RAG


def test_rag_eval_run_goes_through_queue() -> None:
    db = _db()
    jobs = _durable(db)
    agent = _agent()
    store = RagEvalStore(db)
    executed: list[tuple[str, int, int]] = []
    service = RagEvaluationService(store=store, agent_service=_FakeAgentService(agent), validate_judge=False)
    service._judge = lambda a: SimpleNamespace(provider="fake", model="fake", embedding_method="fake")  # type: ignore[method-assign]

    def fake_execute(a, run_id, cases, top_k, judge):
        executed.append((run_id, len(cases), top_k))
        store.finish_run(run_id, "completed", {})

    service._execute_run = fake_execute  # type: ignore[method-assign]
    service.use_background_jobs(jobs)
    service.create_case(agent, "¿Cuál es el horario de atención?", None)
    service.create_case(agent, "¿Hacen despachos a regiones?", None)

    run = service.start_run(agent, top_k=3)
    assert run["status"] == "running" and executed == []
    # Mientras esta en cola, no se puede lanzar otra para el mismo agente.
    try:
        service.start_run(agent, top_k=3)
        raise AssertionError("debio rechazar la segunda corrida")
    except Exception as exc:  # noqa: BLE001
        assert "en curso" in str(exc)

    assert _drain(jobs) == ["done"]
    assert executed == [(run["run_id"], 2, 3)]
    assert service.get_run(agent, run["run_id"])["status"] == "completed"


def test_rag_eval_store_keeps_recent_running_runs_with_durable_queue() -> None:
    db = _db()
    store = RagEvalStore(db)
    run = store.create_run("acme", "ag_1", 4, 1, "fake", "fake", "fake", None)
    # Otro proceso (worker) arranca con cola durable: no cierra una corrida reciente.
    RagEvalStore(db, interrupted_after_seconds=4 * 3600)
    assert store.get_run("acme", "ag_1", run["run_id"])["status"] == "running"
    # Sin cola durable, un arranque la cierra como interrumpida.
    RagEvalStore(db)
    assert store.get_run("acme", "ag_1", run["run_id"])["status"] == "failed"


# ------------------------------------------------------------------ triggers


class _FakeTriggerStore:
    def __init__(self) -> None:
        self.runs: list[tuple[str, str, str | None]] = []

    def mark_registration_run(self, flow_id: str, node_id: str, error: str | None) -> None:
        self.runs.append((flow_id, node_id, error))


def test_trigger_dispatch_enqueues_flow_run() -> None:
    db = _db()
    jobs = _durable(db)
    store = _FakeTriggerStore()
    ran: list[tuple[str, dict]] = []
    runtime = TriggerRuntime(SimpleNamespace(store=store), lambda reg, payload: ran.append((reg["flow_id"], payload)) or {"status": "done"})
    runtime.use_background_jobs(jobs)

    registration = {"flow_id": "fl_1", "node_id": "n1", "company_id": "acme", "connection_id": "c1"}
    runtime.dispatch(registration, {"message_id": "m1", "subject": "Hola"})
    assert ran == []  # quedo en la cola
    assert jobs.store.counts() == {"queued": 1}

    assert _drain(jobs) == ["done"]
    assert ran == [("fl_1", {"message_id": "m1", "subject": "Hola"})]
    assert store.runs == [("fl_1", "n1", None)]


def test_time_to_ready_measures_agent_onboarding() -> None:
    from datetime import UTC, datetime

    db = _db()
    clock = {"t": 1_000_000.0}
    store = IndexBuildStore(db, clock=lambda: clock["t"])
    agent = _agent()
    agent.created_at = datetime.fromtimestamp(1_000_000.0 - 240, tz=UTC)  # creado 4 min antes
    service = IndexBuildService(store, _FakeAgentService(agent), BackgroundJobs("inline"))
    assert service.time_to_ready_ms(agent) is None
    service.start(agent)
    assert service.time_to_ready_ms(agent) == 240_000
