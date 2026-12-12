"""
Runtime de disparadores por evento (Gmail y Slack) para flujos publicados.

Diseno liviano y orientado a eventos (diferencia frente a n8n):

- Slack: push puro (Events API). El endpoint publico verifica la firma v0,
  deduplica por event_id y por (flujo, canal, ts), ignora mensajes de bots y
  despacha el flujo en segundo plano (Slack exige respuesta < 3 s).
- Gmail: sin polling de bandeja completa. Por cada conexion que tenga al
  menos un flujo publicado con trigger.gmail se hace UNA llamada barata por
  intervalo a users.history.list desde el historyId guardado; solo si hay
  mensajes nuevos se consultan sus ids/metadatos. La primera vez solo se
  guarda el historyId actual (sin backfill). Un historyId expirado (404) se
  reinicia. Si GOOGLE_PUBSUB_TOPIC esta configurado se activa users.watch y el
  push de Pub/Sub dispara la lectura inmediata (el polling queda de respaldo).
- Concurrencia acotada: un pool global y un maximo de ejecuciones simultaneas
  por tenant; el resto espera en una cola por tenant.
- Con cola durable (`use_background_jobs`, Redis) cada ejecucion disparada es un
  job `flow_trigger_run`: la corre el worker, sobrevive a un reinicio del motor y
  se reintenta si el proceso muere. La deteccion (polling/push) sigue en el motor.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import gmail_api
from .errors import ConnectorError
from .service import ConnectionService, _poll_seconds

logger = logging.getLogger(__name__)

FlowRunner = Callable[[dict[str, Any], dict[str, Any]], Any]
TRIGGER_JOB_KIND = "flow_trigger_run"

SLACK_IGNORED_SUBTYPES = {
    "bot_message", "message_changed", "message_deleted", "message_replied", "channel_join", "channel_leave",
    "channel_topic", "channel_purpose", "channel_name", "group_join", "group_leave", "ekm_access_denied",
}
SLACK_EVENT_KINDS = {"message", "app_mention", "direct_message"}
MAX_PENDING_PER_TENANT = 200
MAX_HISTORY_PAGES = 10
MAX_NEW_MESSAGES_PER_POLL = 50


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.replace("\n", ",").split(",") if item.strip()]
    return []


def _jsonable(value: Any) -> Any:
    """Los payloads de la cola son JSON: lo que no se pueda serializar (bytes, fechas) viaja como texto."""
    return json.loads(json.dumps(value, default=str))


class TriggerRuntime:
    def __init__(
        self,
        connections: ConnectionService,
        flow_runner: FlowRunner,
        *,
        max_workers: int | None = None,
        per_tenant: int | None = None,
        inline: bool = False,
    ) -> None:
        self.connections = connections
        self.store = connections.store
        self.flow_runner = flow_runner
        self.inline = inline
        self.per_tenant = per_tenant or _env_int("TRIGGER_TENANT_CONCURRENCY", 2, 1, 16)
        self._pool = None if inline else ThreadPoolExecutor(
            max_workers=max_workers or _env_int("TRIGGER_MAX_WORKERS", 4, 1, 32), thread_name_prefix="flow-trigger"
        )
        self._poll_pool = None if inline else ThreadPoolExecutor(max_workers=2, thread_name_prefix="gmail-poll")
        self._guard = threading.Lock()
        self._active: dict[str, int] = {}
        self._pending: dict[str, deque[tuple[dict[str, Any], dict[str, Any]]]] = {}
        self._poll_locks: dict[str, threading.Lock] = {}
        self._last_poll: dict[str, float] = {}
        self._task: asyncio.Task[Any] | None = None
        # Fase 21: trabajos extra del mismo ciclo (vencimiento de memorias y trigger.memory_due).
        self.extra_jobs: list[Callable[[], Any]] = []
        # Fase 22: repositorio del flujo de compra (se actualiza al publicar un flujo con commerce.stage).
        self.commerce_workflows: Any = None
        # Cola durable (operations/background_jobs.py); sin ella se usa el pool local.
        self.jobs: Any = None

    def use_background_jobs(self, jobs: Any) -> None:
        self.jobs = jobs
        jobs.register(TRIGGER_JOB_KIND, self._run_job_payload)

    def _run_job_payload(self, payload: dict[str, Any]) -> None:
        registration = payload.get("registration") or {}
        if not registration.get("flow_id") or not registration.get("company_id"):
            return
        self._run(registration, payload.get("event") or {})

    # ----------------------------------------------------------- dispatch
    def dispatch(self, registration: dict[str, Any], payload: dict[str, Any]) -> None:
        tenant = registration["company_id"]
        if self.inline:
            self._run(registration, payload)
            return
        if self.jobs is not None and getattr(self.jobs, "durable", False):
            try:
                self.jobs.submit(TRIGGER_JOB_KIND, company_id=tenant, agent_id=str(registration.get("agent_id") or ""),
                                 payload={"registration": _jsonable(registration), "event": _jsonable(payload)})
                return
            except Exception as exc:  # noqa: BLE001 - si no se puede encolar, se corre en el pool local
                logger.warning("trigger_enqueue_failed flow=%s detail=%s", registration.get("flow_id"), exc)
        with self._guard:
            if self._active.get(tenant, 0) >= self.per_tenant:
                queue = self._pending.setdefault(tenant, deque())
                if len(queue) >= MAX_PENDING_PER_TENANT:
                    logger.warning("trigger_queue_full tenant=%s flow=%s", tenant, registration["flow_id"])
                    return
                queue.append((registration, payload))
                return
            self._active[tenant] = self._active.get(tenant, 0) + 1
        assert self._pool is not None
        self._pool.submit(self._worker, tenant, registration, payload)

    def _worker(self, tenant: str, registration: dict[str, Any], payload: dict[str, Any]) -> None:
        current: tuple[dict[str, Any], dict[str, Any]] | None = (registration, payload)
        while current is not None:
            self._run(*current)
            with self._guard:
                queue = self._pending.get(tenant)
                if queue:
                    current = queue.popleft()
                else:
                    current = None
                    self._active[tenant] = max(0, self._active.get(tenant, 1) - 1)

    def _run(self, registration: dict[str, Any], payload: dict[str, Any]) -> None:
        error = None
        try:
            result = self.flow_runner(registration, payload)
            if isinstance(result, dict) and result.get("status") == "failed":
                error = str(result.get("error") or "Ejecucion fallida")
        except Exception as exc:  # noqa: BLE001 - un flujo roto no tumba el runtime
            error = f"{type(exc).__name__}: {exc}"
            logger.warning("trigger_flow_failed flow=%s detail=%s", registration.get("flow_id"), exc)
        self.store.mark_registration_run(registration["flow_id"], registration["node_id"], error)

    # ---------------------------------------------------------- registro
    def sync_flow(
        self,
        *,
        flow_id: str,
        company_id: str,
        org_id: str,
        user_id: str,
        version: int,
        graph: dict[str, Any] | None,
        skills: dict[str, Any] | None,
        active: bool,
        flow_name: str | None = None,
    ) -> dict[str, Any]:
        from clasificacion_langchain.flows.graph import EVENT_TRIGGER_TYPES, parse_graph

        warnings: list[str] = []
        rows: list[dict[str, Any]] = []
        registered: list[dict[str, Any]] = []
        previous = {reg["connection_id"] for reg in self.store.list_registrations(provider="gmail", company_id=company_id, flow_id=flow_id)}
        if active and graph is not None:
            parsed = parse_graph(graph)
            for node in parsed.nodes:
                if node.type == "trigger.memory_due":
                    # Fase 21: recordatorio de memorias (eventos/pendientes) del tenant; sin conexion propia.
                    rows.append({"node_id": node.id, "version": version, "provider": "memory", "connection_id": "", "config": node.config,
                                 "graph": graph, "skills": skills or {}, "published_by": user_id})
                    registered.append({"node_id": node.id, "name": node.name, "provider": "memory", "connection_id": None})
                    continue
                provider = EVENT_TRIGGER_TYPES.get(node.type)
                if provider is None:
                    continue
                connection_id = str(node.config.get("connection_id") or "").strip()
                if not connection_id:
                    warnings.append(f"El disparador '{node.name}' no tiene conexion seleccionada: no quedo activo")
                    continue
                try:
                    self.connections.require(connection_id, company_id=company_id, org_id=org_id, provider=provider)
                except ConnectorError as exc:
                    warnings.append(f"El disparador '{node.name}' no quedo activo: {exc}")
                    continue
                rows.append(
                    {
                        "node_id": node.id,
                        "version": version,
                        "provider": provider,
                        "connection_id": connection_id,
                        "config": node.config,
                        "graph": graph,
                        "skills": skills or {},
                        "published_by": user_id,
                    }
                )
                registered.append({"node_id": node.id, "name": node.name, "provider": provider, "connection_id": connection_id})
        self.store.replace_registrations(flow_id=flow_id, company_id=company_id, org_id=org_id, rows=rows)
        self._sync_commerce_workflow(flow_id=flow_id, company_id=company_id, org_id=org_id, version=version,
                                     graph=graph if active else None, flow_name=flow_name, warnings=warnings)
        tool = self._sync_tool_flow(
            flow_id=flow_id, company_id=company_id, org_id=org_id, user_id=user_id, version=version,
            graph=graph if active else None, skills=skills, warnings=warnings, flow_name=flow_name,
        )
        if tool is not None:
            registered.append(tool)

        # Gmail: linea base del historyId al activar (sin backfill de correos antiguos).
        for item in registered:
            if item["provider"] != "gmail" or item["connection_id"] in previous:
                continue
            others = [reg for reg in self.store.list_registrations(provider="gmail", connection_id=item["connection_id"]) if reg["flow_id"] != flow_id]
            if others:
                continue
            row = self.store.get_connection(item["connection_id"])
            if row is None:
                continue
            try:
                profile = self.connections.call(row, lambda client, token: gmail_api.get_profile(client, token))
                self.store.update_connection(row["connection_id"], gmail_history_id=str(profile.get("historyId") or "") or None)
            except ConnectorError as exc:
                self.store.update_connection(row["connection_id"], gmail_history_id=None)
                warnings.append(f"No se pudo fijar la linea base de Gmail ahora ({exc}); se fijara en la primera consulta")
        return {"flow_id": flow_id, "active": bool(rows) or bool(tool), "registered": registered, "warnings": warnings}

    def _sync_commerce_workflow(self, *, flow_id: str, company_id: str, org_id: str, version: int, graph: dict[str, Any] | None,
                                flow_name: str | None, warnings: list[str]) -> None:
        """Fase 22: un flujo con nodos commerce.stage es el "Flujo de compra": al publicarse se guarda (e invalida la cache)."""
        repo = self.commerce_workflows
        if repo is None:
            return
        from clasificacion_langchain.commerce.domain.workflow import is_commerce_graph, validate_workflow, workflow_from_graph

        if graph is not None and is_commerce_graph(graph):
            warnings.extend(validate_workflow(workflow_from_graph(graph, flow_id, version)))
            repo.save_published(flow_id=flow_id, company_id=company_id, org_id=org_id, version=version, graph=graph, flow_name=flow_name)
        else:
            repo.remove(flow_id=flow_id, company_id=company_id)

    # ------------------------------------------------------------- Slack
    def _sync_tool_flow(self, *, flow_id: str, company_id: str, org_id: str, user_id: str, version: int,
                        graph: dict[str, Any] | None, skills: dict[str, Any] | None, warnings: list[str],
                        flow_name: str | None = None) -> dict[str, Any] | None:
        """Fase 18: registra el flujo publicado como herramienta de agente (trigger.agent_tool)."""
        import re

        from clasificacion_langchain.flows.graph import parse_graph

        row = None
        tool_name = ""
        side_effect = "read"
        if graph is not None:
            nodes = [node for node in parse_graph(graph).nodes if node.type == "trigger.agent_tool"]
            if len(nodes) > 1:
                warnings.append("El flujo tiene mas de un disparador 'Herramienta del agente': solo se registra el primero")
            if nodes:
                node = nodes[0]
                config = node.config
                tool_name = str(config.get("tool_name") or "").strip()
                description = str(config.get("description") or "").strip()
                fields = [item for item in config.get("fields") or [] if isinstance(item, dict) and str(item.get("name") or "").strip()]
                side_effect = "write" if str(config.get("side_effect") or "read") == "write" else "read"
                if not re.fullmatch(r"[a-z][a-z0-9_]{2,48}", tool_name):
                    warnings.append(f"Herramienta '{node.name}': tool_name debe ser snake_case (3-49 caracteres, empieza con letra)")
                elif not description:
                    warnings.append(f"Herramienta '{node.name}': falta la descripcion para el agente")
                else:
                    clash = [item for item in self.store.list_tool_flows(company_id=company_id, org_id=org_id)
                             if item["tool_name"] == tool_name and item["flow_id"] != flow_id]
                    if clash:
                        warnings.append(f"Ya existe otra herramienta '{tool_name}' en este tenant (flujo {clash[0].get('flow_name') or clash[0]['flow_id']}): no se registro")
                    else:
                        row = {
                            "node_id": node.id, "version": version, "tool_name": tool_name, "description": description[:1000],
                            "fields": fields, "side_effect": side_effect, "graph": graph, "skills": skills or {},
                            "published_by": user_id, "flow_name": flow_name,
                            "action_tag": str(config.get("action") or "").strip() or None,
                        }
        self.store.replace_tool_flow(flow_id=flow_id, company_id=company_id, org_id=org_id, row=row)
        if row is None:
            return None
        return {"node_id": row["node_id"], "name": tool_name, "provider": "agent_tool", "connection_id": None, "side_effect": side_effect}

    def _scoped(self, rows: list[dict[str, Any]], tenant: tuple[str, str] | None) -> list[dict[str, Any]]:
        """Con app_key: solo conexiones del tenant autorizadas con su app. Sin app_key (URL global):
        solo conexiones autorizadas con la credencial global de la plataforma."""
        if tenant is not None:
            company_id, org_id = tenant
            return [row for row in rows if row["company_id"] == company_id and row["org_id"] == org_id and row.get("oauth_source") == "tenant"]
        return [row for row in rows if row.get("oauth_source") in (None, "", "env")]

    def handle_slack_event(self, payload: dict[str, Any], tenant: tuple[str, str] | None = None) -> dict[str, Any]:
        if payload.get("type") != "event_callback":
            return {"handled": False, "reason": f"tipo ignorado: {payload.get('type')}"}
        event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
        event_id = str(payload.get("event_id") or "")
        team_id = str(payload.get("team_id") or event.get("team") or "")
        if event_id and not self.store.claim_event(f"slack:evt:{event_id}"):
            return {"handled": False, "duplicate": True}
        if event.get("bot_id") or event.get("subtype") in SLACK_IGNORED_SUBTYPES or event.get("type") not in {"message", "app_mention"}:
            return {"handled": False, "reason": "evento de bot o subtipo ignorado"}

        from clasificacion_langchain.flows.connector_nodes import slack_event_fields

        fields = slack_event_fields(payload)
        dispatched: list[str] = []
        for connection in self._scoped(self.store.find_by_team(team_id), tenant):
            if fields["user"] and fields["user"] == connection.get("bot_user_id"):
                continue  # mensajes del propio bot
            for registration in self.store.list_registrations(provider="slack", connection_id=connection["connection_id"]):
                if not self._slack_matches(registration["config"], fields):
                    continue
                key = f"slack:{registration['flow_id']}:{registration['node_id']}:{fields['channel']}:{fields['ts']}"
                if not self.store.claim_event(key):
                    continue
                self.dispatch(registration, dict(fields))
                dispatched.append(registration["flow_id"])
        return {"handled": bool(dispatched), "flows": dispatched}

    @staticmethod
    def _slack_matches(config: dict[str, Any], fields: dict[str, Any]) -> bool:
        kinds = [item for item in _as_list(config.get("events")) if item in SLACK_EVENT_KINDS] or ["app_mention"]
        if fields["event_kind"] not in kinds:
            return False
        channels = _as_list(config.get("channels"))
        if channels and fields["channel_type"] != "im" and fields["channel"] not in channels:
            return False
        needle = str(config.get("text_contains") or "").strip().lower()
        if needle and needle not in fields["text"].lower():
            return False
        return bool(fields["text"].strip())

    # ------------------------------------------------------------- Gmail
    def _poll_lock(self, connection_id: str) -> threading.Lock:
        with self._guard:
            lock = self._poll_locks.get(connection_id)
            if lock is None:
                lock = threading.Lock()
                self._poll_locks[connection_id] = lock
            return lock

    def poll_gmail_connection(self, connection_id: str) -> int:
        """Una pasada incremental para una conexion. Devuelve cuantas ejecuciones despacho."""
        registrations = self.store.list_registrations(provider="gmail", connection_id=connection_id)
        if not registrations:
            return 0
        lock = self._poll_lock(connection_id)
        if not lock.acquire(blocking=False):
            return 0
        try:
            row = self.store.get_connection(connection_id)
            if row is None or row["status"] == "revoked":
                return 0
            self._last_poll[connection_id] = time.time()
            try:
                matches = self.connections.call(row, lambda client, token: self._collect(client, token, row, registrations))
            except ConnectorError as exc:
                for registration in registrations:
                    self.store.mark_registration_run(registration["flow_id"], registration["node_id"], f"Gmail: {exc}")
                logger.warning("gmail_poll_failed connection=%s detail=%s", connection_id, exc)
                return 0
            for registration, email in matches:
                self.dispatch(registration, email)
            return len(matches)
        finally:
            lock.release()

    def _collect(self, client: Any, token: str, row: dict[str, Any], registrations: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        connection_id = row["connection_id"]
        start = row.get("gmail_history_id")
        if not start:
            profile = gmail_api.get_profile(client, token)
            self.store.update_connection(connection_id, gmail_history_id=str(profile.get("historyId") or "") or None)
            return []
        added: dict[str, list[str]] = {}
        latest = str(start)
        page: str | None = None
        try:
            for _ in range(MAX_HISTORY_PAGES):
                response = gmail_api.history_list(client, token, start_history_id=str(start), page_token=page)
                for record in response.get("history") or []:
                    for item in record.get("messagesAdded") or []:
                        message = item.get("message") if isinstance(item, dict) else None
                        if isinstance(message, dict) and message.get("id") and message["id"] not in added:
                            added[message["id"]] = list(message.get("labelIds") or [])
                latest = str(response.get("historyId") or latest)
                page = response.get("nextPageToken")
                if not page:
                    break
        except ConnectorError as exc:
            if exc.status_code == 404:
                # historyId demasiado antiguo: se reinicia la linea base (sin backfill).
                profile = gmail_api.get_profile(client, token)
                self.store.update_connection(connection_id, gmail_history_id=str(profile.get("historyId") or "") or None)
                for registration in registrations:
                    self.store.mark_registration_run(
                        registration["flow_id"], registration["node_id"],
                        "El historial de Gmail expiro; se reinicio la linea base (correos intermedios no se procesaron)",
                    )
                return []
            raise
        self.store.update_connection(connection_id, gmail_history_id=latest)
        if not added:
            return []
        candidates = [
            message_id for message_id, labels in added.items()
            if "DRAFT" not in labels and not ("SENT" in labels and "INBOX" not in labels)
        ][-MAX_NEW_MESSAGES_PER_POLL:]
        cache: dict[str, dict[str, Any]] = {}
        matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for registration in registrations:
            config = registration["config"]
            wanted = [label.upper() if label.upper() in {"INBOX", "UNREAD", "IMPORTANT", "STARRED"} else label for label in _as_list(config.get("labels"))]
            ids = [message_id for message_id in candidates if all(label in added[message_id] for label in wanted)]
            query = str(config.get("query") or "").strip()
            if ids and query:
                found = {item["id"] for item in gmail_api.list_message_ids(client, token, query=query, max_results=gmail_api.MAX_SEARCH_RESULTS)}
                ids = [message_id for message_id in ids if message_id in found]
            for message_id in ids:
                key = f"gmail:{registration['flow_id']}:{registration['node_id']}:{message_id}"
                if not self.store.claim_event(key):
                    continue
                if message_id not in cache:
                    raw = gmail_api.get_message(client, token, message_id)
                    parsed = gmail_api.parse_message(raw, include_body=True, body_max_chars=int(config.get("body_max_chars") or 4000))
                    cache[message_id] = {
                        key_name: parsed.get(key_name)
                        for key_name in ("message_id", "thread_id", "from", "to", "subject", "snippet", "body_text", "date", "labels")
                    }
                matches.append((registration, dict(cache[message_id])))
        return matches

    def _push_creds(self, row: dict[str, Any]) -> dict[str, Any]:
        creds = self.connections.credentials("gmail", row["company_id"], row["org_id"])
        if row.get("oauth_source") == "tenant" and creds["source"] != "tenant":
            return {"pubsub_topic": "", "push_token": ""}
        return creds

    def ensure_watch(self, connection_id: str) -> None:
        row = self.store.get_connection(connection_id)
        if row is None or row["status"] == "revoked":
            return
        topic = self._push_creds(row)["pubsub_topic"]
        if not topic:
            return
        expiration = int(row.get("gmail_watch_expiration") or 0)
        if expiration - time.time() > 86400:
            return
        try:
            response = self.connections.call(row, lambda client, token: gmail_api.watch(client, token, topic))
        except ConnectorError as exc:
            logger.warning("gmail_watch_failed connection=%s detail=%s", connection_id, exc)
            return
        expires_ms = int(response.get("expiration") or 0)
        self.store.update_connection(connection_id, gmail_watch_expiration=expires_ms // 1000 if expires_ms else None)

    def poll_all(self) -> int:
        connection_ids = sorted({reg["connection_id"] for reg in self.store.list_registrations(provider="gmail")})
        fallback = _env_int("GMAIL_PUSH_FALLBACK_SECONDS", 600, 60, 86400)
        total = 0
        for connection_id in connection_ids:
            self.ensure_watch(connection_id)
            row = self.store.get_connection(connection_id) or {}
            watch_ok = bool(row) and int(row.get("gmail_watch_expiration") or 0) > time.time() and bool(self._push_creds(row)["push_token"])
            if watch_ok and time.time() - self._last_poll.get(connection_id, 0) < fallback:
                continue  # con push activo, el polling es solo respaldo
            total += self.poll_gmail_connection(connection_id)
        return total

    def handle_gmail_push(self, email: str, history_id: str | None, tenant: tuple[str, str] | None = None) -> list[str]:
        polled: list[str] = []
        for row in self._scoped(self.store.find_by_email(email), tenant):
            if not self.store.list_registrations(provider="gmail", connection_id=row["connection_id"]):
                continue
            polled.append(row["connection_id"])
            if self.inline or self._poll_pool is None:
                self.poll_gmail_connection(row["connection_id"])
            else:
                self._poll_pool.submit(self.poll_gmail_connection, row["connection_id"])
        return polled

    # --------------------------------------------------------- scheduler
    async def _loop(self) -> None:
        base = _poll_seconds()
        await asyncio.sleep(random.uniform(3, 10))
        while True:
            try:
                await asyncio.to_thread(self.poll_all)
            except Exception as exc:  # noqa: BLE001
                logger.warning("gmail_poll_cycle_failed detail=%s", exc)
            for job in list(self.extra_jobs):
                try:
                    await asyncio.to_thread(job)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("trigger_extra_job_failed detail=%s", exc)
            await asyncio.sleep(base * random.uniform(0.85, 1.15))

    def start(self) -> None:
        if self._task is None and os.getenv("CONNECTOR_TRIGGERS_ENABLED", "1").strip().lower() not in {"0", "false", "off"}:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        for pool in (self._pool, self._poll_pool):
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)


def build_flow_runner(runtime: Any) -> FlowRunner:
    """Ejecuta el grafo publicado de un registro y lo deja en flow_executions (origin=trigger)."""

    def run(registration: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        from clasificacion_langchain.flows import FlowEngine, RunOptions
        from clasificacion_langchain.flows.runtime import build_flow_services, normalize_skills

        services = build_flow_services(
            runtime,
            registration["company_id"],
            registration["org_id"],
            registration["published_by"],
            normalize_skills(registration.get("skills") or {}),
        )
        result = FlowEngine(services).run(registration["graph"], payload, RunOptions(entry_node_id=registration["node_id"]))
        store = getattr(runtime, "flow_execution_service", None)
        if store is not None:
            store.record(
                company_id=registration["company_id"],
                org_id=registration["org_id"],
                flow_id=registration["flow_id"],
                version=int(registration["version"]),
                mode="trigger",
                result=result,
                input_payload=payload,
                actor_user_id=registration["published_by"],
                actor_email=None,
                stop_after_node_id=None,
                origin=f"trigger:{registration['provider']}",
            )
        return result

    return run


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def build_tool_executor(runtime: Any) -> Callable[[Any, Any, dict[str, Any], str], dict[str, Any]]:
    """
    Fase 18: ejecuta una herramienta del agente (flujo publicado o accion de conector)
    con el motor de flujos, SIEMPRE en el tenant del agente, y la deja en
    flow_executions (origin=agent_tool + conversacion).
    """

    def execute(agent: Any, tool: Any, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        from clasificacion_langchain.flows import FlowEngine, RunOptions
        from clasificacion_langchain.flows.runtime import build_flow_services, normalize_skills

        if tool.kind == "flow":
            flow = tool.flow or {}
            if flow.get("company_id") != agent.company_id or flow.get("org_id") != agent.org_id:
                return {"ok": False, "error": "El flujo no pertenece al tenant del agente"}
            skills = normalize_skills(flow.get("skills") or {})
            graph = flow["graph"]
            options = RunOptions(entry_node_id=flow["node_id"])
            flow_id, version = flow["flow_id"], int(flow.get("version") or 0)
        else:
            skills = {}
            # Los argumentos entran como input de la ejecucion (no se re-renderizan como plantilla).
            config = {name: f"{{{{ $execution.input['{name}'] }}}}" for name in args}
            config.update(connection_id=tool.connection_id, timeout_ms=30000, retries=0)
            graph = {"nodes": [{"id": "tool", "type": tool.node_type, "name": tool.label, "config": config}], "edges": []}
            options = RunOptions()
            flow_id, version = f"agent-tool:{tool.node_type}", 0
        services = build_flow_services(runtime, agent.company_id, agent.org_id, f"agent:{agent.agent_id}", skills)
        result = FlowEngine(services).run(graph, args, options)
        store = getattr(runtime, "flow_execution_service", None)
        if store is not None:
            store.record(
                company_id=agent.company_id, org_id=agent.org_id, flow_id=flow_id, version=version, mode="agent_tool", result=result,
                input_payload=args, actor_user_id=f"agent:{agent.agent_id}", actor_email=None, stop_after_node_id=None,
                origin="agent_tool", conversation_id=session_id,
            )
        output = result.get("output")
        if tool.kind != "flow" and result.get("trace"):
            output = result["trace"][0].get("output")
        return {
            "ok": result.get("status") in {"completed", "handoff"},
            "output": output,
            "error": result.get("error"),
            "execution_id": result.get("execution_id"),
        }

    return execute
