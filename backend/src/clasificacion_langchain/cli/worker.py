"""Worker del motor: evaluacion offline + trabajo en segundo plano (memoria, skills, reindexado, evaluaciones
RAG, flujos disparados) + alertas operativas (operations/alerts.py).

Healthcheck: escribe un latido en `WORKER_HEARTBEAT_FILE` (default /tmp/worker-heartbeat) mientras el hilo de la cola
sigue vivo; el healthcheck del compose falla si el latido tiene mas de 90 s.

Corre en el contenedor `worker` (docker-compose.yml). Se puede escalar con `docker compose up --scale worker=N`:
cada job se reclama de forma atomica en la base, asi que dos workers nunca ejecutan el mismo.

    PYTHONPATH=backend/src python -m clasificacion_langchain.cli.worker
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

# Este proceso es el worker: el motor no debe arrancar otro dentro de el.
os.environ.setdefault("EVAL_EMBEDDED_WORKER_ENABLED", "false")
os.environ.setdefault("BACKGROUND_WORKER_EMBEDDED", "false")

from clasificacion_langchain.api.runtime import build_runtime  # noqa: E402
from clasificacion_langchain.operations.workers import evaluation_worker_loop, setup_services  # noqa: E402

logger = logging.getLogger(__name__)

HEARTBEAT_FILE = Path(os.getenv("WORKER_HEARTBEAT_FILE", "/tmp/worker-heartbeat"))


def _heartbeat_loop(threads: list[threading.Thread]) -> None:
    while True:
        if all(thread.is_alive() for thread in threads):
            try:
                HEARTBEAT_FILE.write_text(str(time.time()), encoding="utf-8")
            except OSError as exc:
                logger.warning("worker_heartbeat_failed detail=%s", exc)
        time.sleep(15)


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    runtime = build_runtime()
    setup_services(
        chat_audit_service=runtime.chat_audit_service,
        retrieval_audit_service=runtime.retrieval_audit_service,
        agent_service=runtime.agent_service,
        evaluation_job_store=runtime.evaluation_job_store,
        evaluation_job_queue=runtime.evaluation_job_queue,
        tenancy_service=runtime.tenancy_service,
    )
    jobs = runtime.background_jobs
    watched: list[threading.Thread] = [threading.current_thread()]
    if jobs is not None and jobs.durable:
        queue_thread = threading.Thread(target=jobs.worker_loop, name="background-worker", daemon=True)
        queue_thread.start()
        watched.append(queue_thread)
    else:
        logger.warning("background_jobs_not_durable mode=%s: sin REDIS_URL este worker solo procesa evaluaciones",
                       getattr(jobs, "mode", None))
    if os.getenv("ALERTS_ENABLED", "true").strip().lower() not in {"0", "false", "off"}:
        from clasificacion_langchain.operations.alerts import alert_loop
        from clasificacion_langchain.runtime.builders import sqlite_db_path

        threading.Thread(target=alert_loop, args=(sqlite_db_path(),), name="ops-alerts", daemon=True).start()
    threading.Thread(target=_heartbeat_loop, args=(watched,), name="worker-heartbeat", daemon=True).start()
    evaluation_worker_loop()


if __name__ == "__main__":
    main()
