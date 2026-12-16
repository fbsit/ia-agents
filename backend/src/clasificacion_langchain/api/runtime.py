from __future__ import annotations

import os

from dataclasses import dataclass
from typing import Any

from clasificacion_langchain.analytics import (
    build_agent_feedback_service_from_env,
    build_chat_audit_service_from_env,
    build_retrieval_audit_service_from_env,
)
from clasificacion_langchain.analytics.chat_audit import ChatAuditService
from clasificacion_langchain.analytics.chat_telemetry import (
    ChatTelemetryService,
    build_chat_telemetry_service_from_env,
)
from clasificacion_langchain.connectors.service import ConnectionService, build_connection_service_from_env
from clasificacion_langchain.connectors.triggers import TriggerRuntime, build_flow_runner, build_tool_executor
from clasificacion_langchain.flows.execution_store import (
    FlowExecutionService,
    build_flow_execution_service_from_env,
)
from clasificacion_langchain.analytics.feedback_audit import AgentFeedbackService
from clasificacion_langchain.analytics.retrieval_audit import RetrievalAuditService
from clasificacion_langchain.agents.service import AgentService
from clasificacion_langchain.auth.service import AuthService
from clasificacion_langchain.auth.token_service import TokenService
from clasificacion_langchain.evaluation.jobs import (
    EvaluationJobQueue,
    EvaluationJobStore,
    build_evaluation_job_queue_from_env,
    build_evaluation_job_store_from_env,
)
from clasificacion_langchain.api.support.runtime_builders import (
    build_agent_service,
    build_identity_stack,
    build_llm_settings_service,
    build_service,
    persistence_backend,
    sqlite_db_path,
)
from clasificacion_langchain.chat.service import ChatService
from clasificacion_langchain.settings.service import TenantLlmSettingsService
from clasificacion_langchain.tenancy.service import TenancyService


@dataclass(slots=True)
class RuntimeContainer:
    chat_service: ChatService
    auth_service: AuthService
    tenancy_service: TenancyService
    token_service: TokenService
    llm_settings_service: TenantLlmSettingsService
    agent_service: AgentService
    chat_audit_service: ChatAuditService
    retrieval_audit_service: RetrievalAuditService
    feedback_service: AgentFeedbackService
    evaluation_job_store: EvaluationJobStore
    evaluation_job_queue: EvaluationJobQueue
    # Telemetria por turno (latencias, modelo/tokens reales) e historial de flujos.
    # Con default para no romper a quien construya el contenedor a mano.
    telemetry_service: ChatTelemetryService | None = None
    flow_execution_service: FlowExecutionService | None = None
    # Fase 16: conexiones Gmail/Slack por tenant y disparadores por evento.
    connection_service: ConnectionService | None = None
    trigger_runtime: TriggerRuntime | None = None
    # Fase 21: memoria por persona y compactacion de conversaciones.
    memory_service: Any = None
    # Fase 24: paquetes de skill genericos (backend/skills/).
    skill_service: Any = None
    # Fase 25: canal de voz (voz -> chat del agente -> voz).
    voice_service: Any = None
    # Fase 26: tareas de codigo delegadas al runner local del dueno.
    coding_service: Any = None
    # Biblioteca de conocimiento (library/): aportes de developers por MCP.
    library_service: Any = None
    routine_service: Any = None
    local_tool_service: Any = None
    task_service: Any = None
    # Tope de gasto mensual por agente (usage/budget.py).
    budget_service: Any = None
    # Planes, cobro y limites por empresa (billing/).
    billing_service: Any = None
    tenant_guard: Any = None
    # Cola de trabajo en segundo plano (operations/background_jobs.py).
    background_jobs: Any = None
    # Reindexado asincrono (agents/index_builds.py), sobre la misma cola.
    index_build_service: Any = None
    # Historial de versiones de la configuracion del agente (agents/versions.py).
    version_service: Any = None


def build_runtime() -> RuntimeContainer:
    chat_service = build_service()
    auth_service, tenancy_service, token_service = build_identity_stack()
    llm_settings_service = build_llm_settings_service()
    chat_audit_service = build_chat_audit_service_from_env()
    agent_service = build_agent_service(llm_settings_service, chat_audit_service)
    retrieval_audit_service = build_retrieval_audit_service_from_env()
    feedback_service = build_agent_feedback_service_from_env()
    evaluation_job_store = build_evaluation_job_store_from_env(
        persistence_backend=persistence_backend(),
        sqlite_db_path=sqlite_db_path(),
    )
    evaluation_job_queue = build_evaluation_job_queue_from_env()
    telemetry_service = build_chat_telemetry_service_from_env(sqlite_db_path())
    agent_service.telemetry_service = telemetry_service
    flow_execution_service = build_flow_execution_service_from_env(sqlite_db_path())
    connection_service = build_connection_service_from_env(sqlite_db_path())
    container = RuntimeContainer(
        chat_service=chat_service,
        auth_service=auth_service,
        tenancy_service=tenancy_service,
        token_service=token_service,
        llm_settings_service=llm_settings_service,
        agent_service=agent_service,
        chat_audit_service=chat_audit_service,
        retrieval_audit_service=retrieval_audit_service,
        feedback_service=feedback_service,
        evaluation_job_store=evaluation_job_store,
        evaluation_job_queue=evaluation_job_queue,
        telemetry_service=telemetry_service,
        flow_execution_service=flow_execution_service,
        connection_service=connection_service,
    )
    if connection_service is not None:
        container.trigger_runtime = TriggerRuntime(connection_service, build_flow_runner(container))
        # Fase 18: herramientas del agente (flujos como herramienta + acciones de conectores del tenant).
        try:
            from clasificacion_langchain.agents.tool_agent import AgentToolkit, ToolAgent, build_pending_store
            from clasificacion_langchain.agents.tool_policies import ToolUsageStore

            agent_service.tool_agent = ToolAgent(
                AgentToolkit(connection_service.store, connection_service),
                build_pending_store(sqlite_db_path()),
                build_tool_executor(container),
                usage=ToolUsageStore(sqlite_db_path()),
            )
        except Exception as exc:  # noqa: BLE001 - el chat funciona igual sin herramientas
            import logging

            logging.getLogger(__name__).warning("agent_tools_disabled detail=%s", exc)
    try:
        # Fase 22: comercio por proveedor (conexiones de tienda del tenant + flujo de compra en BD).
        from clasificacion_langchain.commerce.infrastructure.bootstrap import build_commerce_service

        agent_service.commerce_service = build_commerce_service(
            sqlite_db_path(), cipher=getattr(connection_service, "cipher", None), execution_service=flow_execution_service
        )
        if container.trigger_runtime is not None:
            container.trigger_runtime.commerce_workflows = agent_service.commerce_service.workflows
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).warning("commerce_service_disabled detail=%s", exc)
    try:
        # Fase 24: WhatsApp como conexion del tenant (+ migracion automatica e idempotente desde whatsapp.config.json).
        init_whatsapp_connections(container)
    except Exception as exc:  # noqa: BLE001 - sin conexiones de WhatsApp sigue la configuracion antigua
        import logging

        logging.getLogger(__name__).warning("whatsapp_connections_disabled detail=%s", exc)
    try:
        # Fase 23: libro de uso (billable_events) para medir consumo por tenant / agente / dia.
        from clasificacion_langchain.usage import UsageLedger, configure as configure_usage

        ledger = UsageLedger(sqlite_db_path())
        configure_usage(ledger)
        build_billing(container, ledger)
    except Exception as exc:  # noqa: BLE001 - sin libro de uso el resto sigue igual
        import logging

        logging.getLogger(__name__).warning("usage_ledger_disabled detail=%s", exc)
    try:
        # Eventos operativos (5xx, fallbacks del LLM y del indice) para las alertas del worker.
        from clasificacion_langchain.operations.alerts import OpsEventStore, configure as configure_ops

        configure_ops(OpsEventStore(sqlite_db_path()))
    except Exception as exc:  # noqa: BLE001 - sin eventos operativos el resto sigue igual
        import logging

        logging.getLogger(__name__).warning("ops_events_disabled detail=%s", exc)
    # Trabajo en segundo plano (memoria, artefactos de skills): Redis + tabla si hay REDIS_URL, si no hilos en proceso.
    from clasificacion_langchain.operations.background_jobs import build_background_jobs_from_env

    container.background_jobs = build_background_jobs_from_env(sqlite_db_path())
    container.index_build_service = build_index_build_service(container)
    try:
        container.memory_service = build_memory_service(container)
    except Exception as exc:  # noqa: BLE001 - sin memoria el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("memory_disabled detail=%s", exc)
    try:
        container.voice_service = build_voice_service(container)
    except Exception as exc:  # noqa: BLE001 - sin voz el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("voice_disabled detail=%s", exc)
    try:
        # Tope de gasto mensual por agente: gasto desde la telemetria de turnos, precio por modelo.
        from clasificacion_langchain.usage.budget import BudgetService, BudgetStore, configure as configure_budget

        container.budget_service = BudgetService(BudgetStore(sqlite_db_path()), getattr(container.telemetry_service, "store", None))
        container.agent_service.budget_service = container.budget_service
        configure_budget(container.budget_service)  # gasto fuera del chat (reindexado, evaluaciones, memoria, skills)
        budget_store = container.budget_service.store
        container.agent_service.agent_deleted_hooks = (*container.agent_service.agent_deleted_hooks, budget_store.delete_agent)
    except Exception as exc:  # noqa: BLE001 - sin tope el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("budget_disabled detail=%s", exc)
    try:
        from clasificacion_langchain.coding import CodingService, CodingStore

        coding_store = CodingStore(sqlite_db_path())
        coding_store.fail_stale_running(older_than_seconds=1800)
        container.coding_service = CodingService(coding_store)
        if container.agent_service.tool_agent is not None:
            container.agent_service.tool_agent.coding = container.coding_service
    except Exception as exc:  # noqa: BLE001 - sin tareas de codigo el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("coding_disabled detail=%s", exc)
    try:
        container.library_service = build_library_service(container)
        if container.agent_service.tool_agent is not None:
            from clasificacion_langchain.library.agent_tools import LibraryAgentTools

            container.agent_service.tool_agent.library = LibraryAgentTools(container.library_service)
    except Exception as exc:  # noqa: BLE001 - sin biblioteca el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("library_disabled detail=%s", exc)
    try:
        from clasificacion_langchain.local_tools import LocalToolService, LocalToolStore

        local_store = LocalToolStore(sqlite_db_path())
        container.local_tool_service = LocalToolService(local_store)
        if container.agent_service.tool_agent is not None:
            container.agent_service.tool_agent.local = container.local_tool_service
        container.agent_service.agent_deleted_hooks = (*container.agent_service.agent_deleted_hooks,
                                                       lambda agent: local_store.delete_agent(agent.agent_id))
    except Exception as exc:  # noqa: BLE001 - sin herramientas locales el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("local_tools_disabled detail=%s", exc)
    try:
        container.routine_service = build_routine_service(container)
        _attach_owner_whatsapp(container)
    except Exception as exc:  # noqa: BLE001 - sin rutinas el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("routines_disabled detail=%s", exc)
    try:
        container.task_service = build_task_service(container)
    except Exception as exc:  # noqa: BLE001 - sin tareas largas el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("tasks_disabled detail=%s", exc)
    try:
        container.skill_service = build_skill_service(container)
    except Exception as exc:  # noqa: BLE001 - sin skills el chat sigue igual
        import logging

        logging.getLogger(__name__).warning("skills_disabled detail=%s", exc)
    try:
        container.version_service = build_version_service(container)
    except Exception as exc:  # noqa: BLE001 - sin historial los guardados siguen igual
        import logging

        logging.getLogger(__name__).warning("agent_versions_disabled detail=%s", exc)
    attach_background_jobs(container)
    return container


AGENT_VERSION_FIELDS = (
    "name", "objective", "tone", "description", "rag_backend", "generation_provider", "use_openai_generation",
    "openai_model", "clubhx_tenant_id", "clubhx_shop_domain", "clubhx_storefront_url",
)


def build_version_service(container: RuntimeContainer) -> Any:
    """Versiones de la configuracion: una seccion por cada parte editable que exista en este motor."""
    from dataclasses import asdict

    from clasificacion_langchain.agents.versions import AgentVersionService, AgentVersionStore

    service = AgentVersionService(AgentVersionStore(sqlite_db_path()))
    agents = container.agent_service
    agents.agent_deleted_hooks = (*agents.agent_deleted_hooks, lambda agent: service.store.delete_agent(agent.agent_id))

    def apply_agent(agent: Any, data: dict[str, Any], _user: str | None) -> None:
        values = {key: data[key] for key in AGENT_VERSION_FIELDS if key in data}
        for key in ("clubhx_tenant_id", "clubhx_shop_domain", "clubhx_storefront_url", "description"):
            if key in values and values[key] is None:
                values[key] = ""  # cadena vacia = borrar en update_agent
        agents.update_agent(agent, **values)

    service.register("agent", lambda agent: {key: getattr(agent, key, None) for key in AGENT_VERSION_FIELDS}, apply_agent)
    if container.memory_service is not None:
        memory = container.memory_service
        service.register("memory", lambda agent: memory.config_for(agent).public(),
                         lambda agent, data, user: memory.save_config(agent, data, user))
    tool_agent = getattr(agents, "tool_agent", None)
    if tool_agent is not None:
        toolkit = tool_agent.toolkit
        service.register("tools", toolkit.config, lambda agent, data, user: toolkit.save(agent, data, user or ""))
    if container.voice_service is not None:
        voice = container.voice_service
        service.register("voice", voice.config, lambda agent, data, user: voice.save_config(agent, data, user))
    if container.budget_service is not None:
        budget = container.budget_service
        service.register("budget", lambda agent: asdict(budget.store.get(agent)),
                         lambda agent, data, _user: budget.save(agent, data))
    return service


def build_billing(container: RuntimeContainer, ledger: Any) -> None:
    """Planes, suscripciones y limites por empresa (billing/). Sin esto el chat sigue sin limites de plan."""
    import logging

    try:
        from clasificacion_langchain.billing import BillingService, BillingStore, RateLimiter, TenantGuard, build_providers

        repository = container.agent_service.repository
        org_repository = getattr(container.tenancy_service, "organization_repository", None)

        def agents_of(company_id: str) -> int:
            return sum(1 for agent in repository.list_all_agents() if agent.company_id == company_id)

        billing = BillingService(
            BillingStore(sqlite_db_path()), build_providers(),
            usage_counter=lambda company_id, from_day: ledger.count(company_id=company_id, event_type="chat_turn", from_day=from_day),
            agent_counter=agents_of,
            org_lookup=(lambda company_id: org_repository.get_organization_by_company_id(company_id)) if org_repository is not None else None,
        )
        redis_client = None
        if os.getenv("REDIS_URL", "").strip():
            try:
                import redis

                redis_client = redis.Redis.from_url(os.getenv("REDIS_URL", "").strip())
                redis_client.ping()
            except Exception as exc:  # noqa: BLE001 - limites por proceso
                logging.getLogger(__name__).warning("rate_limit_redis_unavailable detail=%s", exc)
                redis_client = None
        container.billing_service = billing
        container.tenant_guard = TenantGuard(billing, RateLimiter(redis_client))
        container.agent_service.tenant_guard = container.tenant_guard
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("billing_disabled detail=%s", exc)


def attach_background_jobs(container: RuntimeContainer) -> None:
    """Registra los handlers en la cola y, en modo durable, arranca el worker embebido (BACKGROUND_WORKER_EMBEDDED)."""
    import logging

    from clasificacion_langchain.operations.background_jobs import embedded_background_worker_enabled

    jobs = container.background_jobs
    if jobs is None or not jobs.durable:
        return  # sin Redis cada servicio sigue con su pool local, igual que antes
    loader = container.agent_service.repository.get_agent
    if container.memory_service is not None:
        container.memory_service.use_background_jobs(jobs, loader)
    if container.skill_service is not None and not container.skill_service.run_inline:
        container.skill_service.use_background_jobs(jobs, loader)
    if container.trigger_runtime is not None:
        container.trigger_runtime.use_background_jobs(jobs)
    from clasificacion_langchain.channels.whatsapp_inbound import register_inbound_job

    register_inbound_job(container)  # mensajes entrantes de WhatsApp en la cola
    try:
        # Registra el handler de evaluaciones RAG tambien en el worker (en el motor el servicio se crea perezoso).
        from clasificacion_langchain.evaluation.rag_eval_service import get_rag_evaluation_service

        get_rag_evaluation_service(container)
    except Exception as exc:  # noqa: BLE001 - sin evaluaciones el resto sigue igual
        logging.getLogger(__name__).warning("rag_eval_jobs_disabled detail=%s", exc)
    if embedded_background_worker_enabled():
        jobs.start_embedded_worker()
    logging.getLogger(__name__).info("background_jobs_ready mode=%s kinds=%s", jobs.mode, ",".join(sorted(jobs.handlers)))


def build_library_service(container: RuntimeContainer) -> Any:
    """Biblioteca: el agente clasifica aportes con el LLM del tenant y los publica como documentos (reindexado asincrono)."""
    from clasificacion_langchain.library import LibraryService, LibraryStore

    agent_service = container.agent_service
    store = LibraryStore(sqlite_db_path())

    def llm_factory(agent: Any):
        # La bibliotecaria reescribe el aporte completo (hasta 30.000 caracteres): salida y espera mas largas que el chat.
        client = agent_service.tool_client_for(agent, agent.company_id, max_tokens=int(os.getenv("LIBRARY_LLM_MAX_TOKENS", "12000")),
                                               timeout=float(os.getenv("LIBRARY_LLM_TIMEOUT_SECONDS", "240")))
        if client is None:
            return None

        def complete(system: str, user: str) -> str:
            turn = client.complete(system, [{"role": "user", "content": user}], None)
            if turn.stop_reason == "max_tokens":
                raise RuntimeError("La respuesta del modelo quedo cortada (max_tokens)")
            return turn.text

        return complete

    def reindex(agent: Any) -> Any:
        builds = container.index_build_service
        return builds.start(agent) if builds is not None else agent_service.rebuild_index(agent)

    agent_service.agent_deleted_hooks = (*agent_service.agent_deleted_hooks, lambda agent: store.delete_agent(agent.agent_id))
    return LibraryService(store, agent_service, llm_factory=llm_factory, reindex=reindex)


def _attach_owner_whatsapp(container: RuntimeContainer) -> None:
    """Los avisos del agente tambien llegan al WhatsApp del dueno (channels/whatsapp_owner.py), dentro de su ventana de 24 h."""
    from clasificacion_langchain.channels.whatsapp_connections import get_service
    from clasificacion_langchain.channels.whatsapp_owner import OwnerNotifier

    service = get_service()
    if service is not None and container.routine_service is not None:
        container.routine_service.store.listeners.append(OwnerNotifier(service))


def build_routine_service(container: RuntimeContainer) -> Any:
    """Rutinas programadas (etapa 1 de autonomia): barrido en el ciclo de disparadores, corrida en la cola de trabajos."""
    from clasificacion_langchain.routines import RoutineAgentTools, RoutineService, RoutineStore

    agent_service = container.agent_service
    store = RoutineStore(sqlite_db_path())
    service = RoutineService(store, agent_service)
    if container.background_jobs is not None:
        service.use_jobs(container.background_jobs)
    if agent_service.tool_agent is not None:
        agent_service.tool_agent.routines = RoutineAgentTools(service)
        agent_service.tool_agent.on_pending = service.record_pending  # acciones solo-boton del chat: tambien a la bandeja
    if container.trigger_runtime is not None:
        container.trigger_runtime.extra_jobs.append(service.sweep)
    agent_service.agent_deleted_hooks = (*agent_service.agent_deleted_hooks, lambda agent: store.delete_agent(agent.agent_id))
    return service


def build_task_service(container: RuntimeContainer) -> Any:
    """Tareas largas (etapa 4 de autonomia): plan aprobado, ejecucion con topes en la cola, borrador por revisar."""
    from clasificacion_langchain.tasks import TaskAgentTools, TaskService, TaskStore

    agent_service = container.agent_service
    store = TaskStore(sqlite_db_path())
    service = TaskService(store, agent_service, routines=container.routine_service, library=container.library_service,
                          local=container.local_tool_service)
    if container.background_jobs is not None:
        service.use_jobs(container.background_jobs)
    if agent_service.tool_agent is not None:
        agent_service.tool_agent.tasks = TaskAgentTools(service)
    agent_service.agent_deleted_hooks = (*agent_service.agent_deleted_hooks, lambda agent: store.delete_agent(agent.agent_id))
    return service


def build_index_build_service(container: RuntimeContainer) -> Any:
    """Reindexado asincrono. Corre en todos los modos de la cola (durable, hilos o inline)."""
    from clasificacion_langchain.agents.index_builds import IndexBuildService, IndexBuildStore

    jobs = container.background_jobs
    store = IndexBuildStore(sqlite_db_path())
    # Sin cola durable nadie va a retomar lo que quedo activo en un proceso anterior.
    store.fail_abandoned(older_than=3600.0 if jobs.durable else 0.0)
    return IndexBuildService(store, container.agent_service, jobs)


def build_voice_service(container: RuntimeContainer) -> Any:
    """Fase 25: proveedores de voz (VOICE_STT / VOICE_TTS), configuracion por agente y rol por agente en el canal voice."""
    from clasificacion_langchain.agents.role_knowledge import set_role_resolver
    from clasificacion_langchain.channels.voice import VoiceService, VoiceSettingsStore
    from clasificacion_langchain.channels.voice.providers import warmup

    agent_service = container.agent_service
    service = VoiceService(agent_service, VoiceSettingsStore(sqlite_db_path()), api_key_for=agent_service._tenant_openai_api_key)
    set_role_resolver(service.role_for)
    warmup()  # carga el modelo chileno en segundo plano si VOICE_STT lo incluye
    return service


def build_skill_service(container: RuntimeContainer) -> Any:
    """Fase 24: registro de paquetes (backend/skills + SKILLS_DIRS), artefactos (SQLite + disco/S3) y LLM por tier."""
    from pathlib import Path

    from clasificacion_langchain.skills import LocalArtifactContentStore, S3ArtifactContentStore, SkillArtifactStore, SkillRegistry, SkillService

    agent_service = container.agent_service
    registry = SkillRegistry.from_env()
    s3_storage = getattr(getattr(agent_service, "document_storage", None), "s3_storage", None)
    if os.getenv("DOC_STORAGE_BACKEND", "local").strip().lower() == "s3" and s3_storage is not None:
        content: Any = S3ArtifactContentStore(s3_storage)
    else:
        content = LocalArtifactContentStore(os.getenv("SKILLS_ARTIFACTS_DIR", "").strip() or Path(sqlite_db_path()).parent / "skill_artifacts")
    artifacts = SkillArtifactStore(sqlite_db_path(), content)
    jobs = getattr(container, "background_jobs", None)
    if jobs is not None and jobs.durable:
        artifacts.fail_stale_pending(older_than_seconds=4 * 3600)  # la cola reintenta lo pendiente; solo cierra lo abandonado
    else:
        artifacts.fail_stale_pending(older_than_seconds=0)  # lo pendiente de un proceso anterior no se va a completar

    def client_factory(agent: Any, model: Any) -> list[Any]:
        return agent_service.skill_clients_for(agent, tier=model.tier, max_tokens=model.max_output_tokens, timeout=float(model.timeout_seconds))

    service = SkillService(registry, artifacts, client_factory, max_workers=int(os.getenv("SKILLS_MAX_CONCURRENCY", "2") or 2))
    tool_agent = getattr(agent_service, "tool_agent", None)
    if tool_agent is not None:
        tool_agent.skills = service
        tool_agent.toolkit.skill_keys = registry.keys
    return service


def init_whatsapp_connections(container: RuntimeContainer) -> Any:
    import os

    from clasificacion_langchain.channels.whatsapp_connections import WhatsAppConnectionService, WhatsAppConnectionStore, configure

    cipher = getattr(container.connection_service, "cipher", None)
    if cipher is None:
        from pathlib import Path

        from clasificacion_langchain.connectors.crypto import TokenCipher, load_master_key

        cipher = TokenCipher(load_master_key(Path(sqlite_db_path()).parent))
    service = WhatsAppConnectionService(WhatsAppConnectionStore(sqlite_db_path()), cipher=cipher)
    configure(service)
    agent_service = container.agent_service
    service.migrate_legacy(agent_service.repository.list_all_agents(), agent_service.get_whatsapp_channel_config, dict(os.environ))
    # Bandeja de salida con reintentos y acuses de Meta (channels/whatsapp_delivery.py).
    from clasificacion_langchain.channels.whatsapp_delivery import WhatsAppDelivery, WhatsAppOutboxStore, configure as configure_delivery

    delivery = WhatsAppDelivery(WhatsAppOutboxStore(sqlite_db_path()), service)
    configure_delivery(delivery)
    if container.trigger_runtime is not None:
        container.trigger_runtime.extra_jobs.append(delivery.retry_due)
    return service


def build_memory_service(container: RuntimeContainer) -> Any:
    """Fase 21: memoria por persona (SQLite) conectada al chat, a las herramientas y al scheduler."""
    import time as _time

    import httpx

    from clasificacion_langchain.analytics.llm_usage import record_embedding_result
    from clasificacion_langchain.memory import MemoryService
    from clasificacion_langchain.memory.store import MemoryStore

    agent_service = container.agent_service
    audit = container.chat_audit_service
    connection_service = container.connection_service
    broken: dict[str, float] = {}

    def llm_factory(agent: Any):
        client = agent_service.tool_client_for(agent, agent.company_id)
        if client is None:
            return None
        return lambda system, user: client.complete(system, [{"role": "user", "content": user}], None).text

    def embedder_factory(company_id: str):
        if os.getenv("MEMORY_EMBEDDINGS", "auto").strip().lower() in {"0", "off", "false"} or broken.get(company_id, 0) > _time.time():
            return None
        key = agent_service._tenant_openai_api_key(company_id) or ""
        if not key:
            return None
        model = os.getenv("MEMORY_EMBEDDING_MODEL", "text-embedding-3-small")

        def embed(texts: list[str]) -> list[list[float]]:
            try:
                kwargs: dict[str, Any] = {"timeout": 8.0}
                if agent_service.tool_llm_transport is not None:
                    kwargs["transport"] = agent_service.tool_llm_transport
                started_at = _time.perf_counter()
                with httpx.Client(**kwargs) as client:
                    response = client.post("https://api.openai.com/v1/embeddings", json={"model": model, "input": texts},
                                           headers={"Authorization": f"Bearer {key}"})
                response.raise_for_status()
                body = response.json()
                record_embedding_result(provider="openai", requested_model=model, result=body, started_at=started_at)
                data = sorted(body.get("data") or [], key=lambda item: int(item.get("index", 0)))
                vectors = [[float(value) for value in item.get("embedding") or []] for item in data]
                if len(vectors) != len(texts) or not all(vectors):
                    raise RuntimeError("respuesta de embeddings incompleta")
                return vectors
            except Exception:
                broken[company_id] = _time.time() + 600  # 10 min con similitud lexica
                raise

        return embed

    def transcript(company_id: str, agent_id: str, session_id: str) -> list[tuple[str, str]]:
        rows = audit.list_messages(company_id=company_id, agent_id=agent_id, session_id=session_id, channel=None) if audit is not None else []
        turns = []
        for row in rows:
            if row.role == "user":
                turns.append(("user", row.message_text))
            elif row.role in {"assistant", "human_agent"}:
                turns.append(("assistant", row.message_text))
        return turns

    def transcript_delete(company_id: str, agent_id: str, session_id: str) -> None:
        audit.delete_session(company_id=company_id, agent_id=agent_id, session_id=session_id)

    service = MemoryService(
        MemoryStore(sqlite_db_path()),
        cipher=getattr(connection_service, "cipher", None),
        llm_factory=llm_factory,
        embedder_factory=embedder_factory,
        transcript=transcript if audit is not None and audit.enabled() else None,
        transcript_delete=transcript_delete if audit is not None and audit.enabled() else None,
    )
    agent_service.memory_service = service
    if agent_service.tool_agent is not None:
        agent_service.tool_agent.memory = service
    trigger_runtime = container.trigger_runtime
    if trigger_runtime is not None:
        def memory_jobs() -> None:
            service.expire()
            registrations = trigger_runtime.store.list_registrations(provider="memory")
            if registrations:
                service.scan_due(registrations, trigger_runtime.dispatch)

        trigger_runtime.extra_jobs.append(memory_jobs)
    return service
