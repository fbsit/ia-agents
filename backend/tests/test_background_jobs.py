"""Cola de trabajo en segundo plano: tabla background_jobs + transporte (Redis en produccion, en memoria aca)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from clasificacion_langchain.memory import MemoryService  # noqa: E402
from clasificacion_langchain.memory.config import MemoryConfig  # noqa: E402
from clasificacion_langchain.memory.service import MemorySubject  # noqa: E402
from clasificacion_langchain.memory.store import MemoryStore  # noqa: E402
from clasificacion_langchain.operations.background_jobs import (  # noqa: E402
    BackgroundJobs,
    BackgroundJobStore,
    InMemoryJobQueue,
    build_background_jobs_from_env,
)
from clasificacion_langchain.settings.llm_keys import env_key  # noqa: E402
from clasificacion_langchain.skills import LocalArtifactContentStore, SkillArtifactStore, SkillRegistry, SkillService  # noqa: E402
from clasificacion_langchain.skills.registry import DEFAULT_SKILLS_DIR  # noqa: E402


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _tmp() -> Path:
    path = Path(tempfile.gettempdir()) / f"bgjobs_{uuid4().hex}"
    path.mkdir(parents=True)
    return path


def _jobs(tmp: Path, clock: Clock | None = None, **kwargs) -> BackgroundJobs:
    store = BackgroundJobStore(tmp / "db.sqlite", clock=clock or Clock())
    return BackgroundJobs("durable", store=store, queue=InMemoryJobQueue(), **kwargs)


def _drain(jobs: BackgroundJobs) -> list[str]:
    results = []
    while (job_id := jobs.queue.pop(timeout_seconds=0)) is not None:
        results.append(jobs.run_job(job_id))
    return results


def test_durable_job_runs_once_inside_tenant_scope(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-plataforma")
    monkeypatch.delenv("LLM_PLATFORM_KEY_FALLBACK", raising=False)
    jobs = _jobs(_tmp())
    seen: list[tuple[dict, str]] = []
    jobs.register("demo", lambda payload: seen.append((payload, env_key("openai"))))

    job_id = jobs.submit("demo", company_id="empresa-a", agent_id="agt1", payload={"x": 1, "texto": "ñandú"})
    assert jobs.store.get(job_id).status == "queued"
    jobs.queue.push(job_id)  # el mismo id dos veces en Redis: solo se ejecuta una vez

    assert _drain(jobs) == ["done", "skipped"]
    # el payload llega como JSON y el handler corre como el tenant: sin permiso no ve la clave de plataforma
    assert seen == [({"x": 1, "texto": "ñandú"}, "")]
    job = jobs.store.get(job_id)
    assert job.status == "done" and job.attempts == 1 and job.company_id == "empresa-a"


def test_failed_job_is_retried_then_marked_failed() -> None:
    jobs = _jobs(_tmp(), max_attempts=2)
    calls: list[int] = []

    def flaky(payload: dict) -> None:
        calls.append(1)
        raise RuntimeError("proveedor caido")

    jobs.register("flaky", flaky)
    job_id = jobs.submit("flaky", company_id="empresa-a", agent_id="agt1", payload={})
    assert _drain(jobs) == ["queued", "failed"]
    job = jobs.store.get(job_id)
    assert len(calls) == 2 and job.status == "failed" and job.attempts == 2 and "proveedor caido" in job.error


def test_retry_succeeds_on_second_attempt() -> None:
    jobs = _jobs(_tmp())
    attempts: list[int] = []

    def once_broken(payload: dict) -> None:
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError("timeout")

    jobs.register("once", once_broken)
    job_id = jobs.submit("once", company_id="empresa-a", agent_id="agt1", payload={})
    assert _drain(jobs) == ["queued", "done"]
    assert jobs.store.get(job_id).status == "done"


def test_sweep_recovers_lost_messages_and_dead_workers() -> None:
    clock = Clock()
    jobs = _jobs(_tmp(), clock, running_timeout=600, requeue_after=60, max_attempts=2)
    ran: list[str] = []
    jobs.register("demo", lambda payload: ran.append(payload["n"]))

    lost = jobs.submit("demo", company_id="e", agent_id="a", payload={"n": "perdido"})
    jobs.queue.pop(timeout_seconds=0)  # Redis perdio el mensaje
    hung = jobs.submit("demo", company_id="e", agent_id="a", payload={"n": "colgado"})
    jobs.queue.pop(timeout_seconds=0)
    jobs.store.claim(hung)  # un worker lo tomo y murio
    exhausted = jobs.submit("demo", company_id="e", agent_id="a", payload={"n": "agotado"})
    jobs.queue.pop(timeout_seconds=0)
    jobs.store.claim(exhausted)
    with jobs.store._connect() as conn:  # noqa: SLF001 - simula que ya agoto sus intentos
        conn.execute("UPDATE background_jobs SET attempts = 2 WHERE job_id = ?", (exhausted,))

    assert jobs.sweep() == 0  # todavia es pronto: nada se toca
    clock.now += 601
    jobs.sweep()
    assert sorted(_drain(jobs)) == ["done", "done"]
    assert sorted(ran) == ["colgado", "perdido"]
    assert jobs.store.get(lost).status == "done" and jobs.store.get(hung).status == "done"
    assert jobs.store.get(exhausted).status == "failed"


def test_builder_picks_mode_from_env(monkeypatch) -> None:
    tmp = _tmp()
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("BACKGROUND_JOBS_REDIS_URL", raising=False)
    monkeypatch.delenv("BACKGROUND_JOBS_BACKEND", raising=False)
    assert build_background_jobs_from_env(tmp / "db.sqlite").mode == "thread"
    monkeypatch.setenv("BACKGROUND_JOBS_BACKEND", "inline")
    assert build_background_jobs_from_env(tmp / "db.sqlite").mode == "inline"
    monkeypatch.setenv("BACKGROUND_JOBS_BACKEND", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # sin Redis alcanzable: cae a hilos, no rompe el arranque
    assert build_background_jobs_from_env(tmp / "db.sqlite").mode == "thread"


# ------------------------------------------------------------------ integracion con los servicios
def _agent() -> SimpleNamespace:
    return SimpleNamespace(agent_id="agt1", company_id="empresa-a", org_id="org-a", openai_model="gpt-4o-mini")


def test_memory_extraction_goes_through_the_queue_with_a_serializable_payload() -> None:
    tmp = _tmp()
    jobs = _jobs(tmp)
    service = MemoryService(MemoryStore(tmp / "memory.sqlite"), sync=False)
    service.use_background_jobs(jobs, lambda agent_id: _agent() if agent_id == "agt1" else None)
    service.config_for = lambda agent: MemoryConfig(mode="persistent")
    extracted: list[tuple] = []
    service._extract_job = lambda *args: extracted.append(args)  # noqa: SLF001

    subject = MemorySubject(kind="phone", subject_id="+56911111111", verified=True, display_name="Ana")
    service.after_turn(_agent(), session_id="s1", subject=subject, message="me gusta el anime", answer="anotado",
                       tool_calls=None, context={"mode": "persistent"})
    assert extracted == []  # nada corre en el hilo del chat
    assert _drain(jobs) == ["done"]
    agent, _config, got_subject, session_id, mode, message, answer = extracted[0]
    assert agent.agent_id == "agt1" and got_subject == subject
    assert (session_id, mode, message, answer) == ("s1", "persistent", "me gusta el anime", "anotado")


def test_skill_artifact_is_generated_by_the_worker_and_not_twice(monkeypatch) -> None:
    from test_fase24_skill_packages import FakeClient  # noqa: PLC0415 - reutiliza el cliente falso de la fase 24

    tmp = _tmp()
    jobs = _jobs(tmp)
    client = FakeClient()
    artifacts = SkillArtifactStore(tmp / "db.sqlite", LocalArtifactContentStore(tmp / "artifacts"))
    service = SkillService(SkillRegistry([DEFAULT_SKILLS_DIR]), artifacts, lambda agent, model: client,
                           base_url=lambda: "https://motor.example/api")
    service.use_background_jobs(jobs, lambda agent_id: _agent())

    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "A -> B"}, "s1")
    artifact_id = result["output"]["artifact"]["artifact_id"]
    assert result["output"]["artifact"]["status"] == "pending" and client.calls == []

    job_id = _drain_one_id(jobs)
    assert jobs.run_job(job_id) == "done"
    assert artifacts.get(artifact_id).status == "ready" and len(client.calls) == 1

    # un reintento tardio del mismo job no regenera un artefacto ya listo
    with jobs.store._connect() as conn:  # noqa: SLF001
        conn.execute("UPDATE background_jobs SET status = 'queued' WHERE job_id = ?", (job_id,))
    assert jobs.run_job(job_id) == "done"
    assert len(client.calls) == 1


def _drain_one_id(jobs: BackgroundJobs) -> str:
    job_id = jobs.queue.pop(timeout_seconds=0)
    assert job_id is not None
    return job_id


@pytest.mark.parametrize("missing", ["agent", "skill"])
def test_skill_job_fails_the_artifact_when_agent_or_skill_disappeared(missing: str) -> None:
    tmp = _tmp()
    jobs = _jobs(tmp)
    artifacts = SkillArtifactStore(tmp / "db.sqlite", LocalArtifactContentStore(tmp / "artifacts"))
    service = SkillService(SkillRegistry([DEFAULT_SKILLS_DIR]), artifacts, lambda agent, model: None)
    service.use_background_jobs(jobs, lambda agent_id: None if missing == "agent" else _agent())
    record = artifacts.create_pending(company_id="empresa-a", org_id="org-a", agent_id="agt1", session_id="s1",
                                      skill_key="diagram-design", skill_version="1", title="T", content_type="text/html")
    jobs.submit("skill_artifact", company_id="empresa-a", agent_id="agt1", payload={
        "artifact_id": record.artifact_id, "agent_id": "agt1", "skill_key": "no-existe" if missing == "skill" else "diagram-design", "args": {},
    })
    assert _drain(jobs) == ["done"]
    assert artifacts.get(record.artifact_id).status == "failed"
