"""Worker del motor: evaluacion offline + trabajo en segundo plano (memoria, artefactos de skills).

Corre en el contenedor `worker` (docker-compose.yml). Se puede escalar con `docker compose up --scale worker=N`:
cada job se reclama de forma atomica en la base, asi que dos workers nunca ejecutan el mismo.

    PYTHONPATH=backend/src python -m clasificacion_langchain.cli.worker
"""

from __future__ import annotations

import logging
import os
import threading

# Este proceso es el worker: el motor no debe arrancar otro dentro de el.
os.environ.setdefault("EVAL_EMBEDDED_WORKER_ENABLED", "false")
os.environ.setdefault("BACKGROUND_WORKER_EMBEDDED", "false")

from clasificacion_langchain.api.runtime import build_runtime  # noqa: E402
from clasificacion_langchain.operations.workers import evaluation_worker_loop, setup_services  # noqa: E402

logger = logging.getLogger(__name__)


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
    if jobs is not None and jobs.durable:
        threading.Thread(target=jobs.worker_loop, name="background-worker", daemon=True).start()
    else:
        logger.warning("background_jobs_not_durable mode=%s: sin REDIS_URL este worker solo procesa evaluaciones",
                       getattr(jobs, "mode", None))
    evaluation_worker_loop()


if __name__ == "__main__":
    main()
