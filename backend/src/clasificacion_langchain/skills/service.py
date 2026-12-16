"""SkillService: expone las skills habilitadas como herramientas del agente y las ejecuta.

Mismo contrato que MemoryService para el ToolAgent (`tool_defs` + `execute_tool`). Las skills
`html_artifact` responden de inmediato con un link y generan en segundo plano: un diagrama tarda
40-90 s y el gateway Spring corta a los 30 s (AI_ENGINE_READ_TIMEOUT). El link muestra "generando"
hasta que el artefacto queda listo.
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .artifacts import SkillArtifactStore
from .manifest import SkillManifest, SkillModel
from .checks import findings_score, run_checks, run_checks_detailed
from .outputs import SkillOutputError, finalize_html_artifact
from .prompting import build_system_prompt, build_user_prompt
from .registry import SkillRegistry

logger = logging.getLogger(__name__)

ARTIFACT_JOB_KIND = "skill_artifact"

# (agent, model) -> clientes candidatos en orden de preferencia (cada uno con .complete(system, messages, tools) -> LlmTurn).
# Puede devolver un cliente suelto o None (sin LLM). Ver AgentService.skill_clients_for.
SkillClientFactory = Callable[[Any, SkillModel], Any]
_MODEL_UNAVAILABLE = ("model_not_found", "does not have access to model", "not_found_error", "unsupported model")


_AUTH_FAILED = ("http 401", "authentication_error", "invalid x-api-key", "invalid_api_key", "incorrect api key")


def _model_unavailable(exc: Exception) -> bool:
    """Errores de cuenta (modelo no habilitado o clave invalida): se prueba el siguiente candidato y se registra."""
    text = str(exc).lower()
    if any(marker in text for marker in _AUTH_FAILED):
        return True
    return ("403" in text or "404" in text or "400" in text) and any(marker in text for marker in _MODEL_UNAVAILABLE)
PUBLIC_ARTIFACT_PATH = "/public/skill-artifacts"


def public_api_base_url() -> str:
    """Base publica del motor con el prefijo /api (los links salen hacia WhatsApp y el widget)."""
    for name in ("SKILLS_PUBLIC_BASE_URL", "AI_ENGINE_PUBLIC_BASE_URL", "PUBLIC_WIDGET_API_BASE_URL"):
        value = os.getenv(name, "").strip().rstrip("/")
        if value:
            return value if value.endswith("/api") else f"{value}/api"
    return "http://localhost:8080/api"


class SkillService:
    def __init__(self, registry: SkillRegistry, artifacts: SkillArtifactStore, client_factory: SkillClientFactory, *,
                 max_workers: int = 2, base_url: Callable[[], str] = public_api_base_url, run_inline: bool = False) -> None:
        self.registry = registry
        self.artifacts = artifacts
        self.client_factory = client_factory
        self.base_url = base_url
        self.run_inline = run_inline  # tests: ejecuta la generacion en el mismo hilo
        self._pool = ThreadPoolExecutor(max_workers=max(1, max_workers), thread_name_prefix="skill-run")
        # Cola de trabajo en segundo plano (operations/background_jobs.py); sin ella se usa el pool local.
        self.jobs: Any = None
        self._agent_loader: Callable[[str], Any] | None = None

    def use_background_jobs(self, jobs: Any, agent_loader: Callable[[str], Any]) -> None:
        self.jobs = jobs
        self._agent_loader = agent_loader
        jobs.register(ARTIFACT_JOB_KIND, self._run_artifact_payload)

    def _run_artifact_payload(self, payload: dict[str, Any]) -> None:
        artifact_id = payload["artifact_id"]
        record = self.artifacts.get(artifact_id)
        if record is None or record.status != "pending":
            return  # ya resuelto (job repetido o reintento tardio): no se regenera
        agent = self._agent_loader(payload["agent_id"]) if self._agent_loader else None
        if agent is None or agent.company_id != record.company_id:
            self.artifacts.fail(artifact_id, "El agente ya no existe")
            return
        manifest = self.registry.get(payload["skill_key"])
        if manifest is None:
            self.artifacts.fail(artifact_id, f"La skill {payload['skill_key']} ya no esta instalada")
            return
        self._generate(agent, manifest, dict(payload.get("args") or {}), artifact_id)

    # ------------------------------------------------------------ catalogo
    def _clients(self, agent: Any, model: SkillModel) -> list[Any]:
        result = self.client_factory(agent, model)
        if result is None:
            return []
        return list(result) if isinstance(result, (list, tuple)) else [result]

    def catalog(self) -> list[dict[str, Any]]:
        return [manifest.public() for manifest in self.registry.all()]

    def tool_defs(self, agent: Any, enabled: list[str]) -> list[dict[str, Any]]:
        defs = []
        for key in enabled:
            manifest = self.registry.get(key)
            if manifest is None:
                continue
            defs.append({
                "name": manifest.tool_name, "label": manifest.name, "description": manifest.tool_description,
                "side_effect": manifest.side_effect, "params": [dict(p) for p in manifest.params], "key": manifest.tool_key,
                "skill_key": manifest.key,
            })
        return defs

    def artifact_url(self, artifact_id: str) -> str:
        return f"{self.base_url()}{PUBLIC_ARTIFACT_PATH}/{artifact_id}"

    # ------------------------------------------------------------ ejecucion
    def execute_tool(self, agent: Any, skill_key: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        manifest = self.registry.get(skill_key)
        if manifest is None:
            return {"ok": False, "error": f"Skill '{skill_key}' no disponible"}
        if not self._clients(agent, manifest.model):
            return {"ok": False, "error": "El tenant no tiene un LLM configurado para ejecutar skills"}
        if manifest.output.kind == "text":
            return self._run_text(agent, manifest, args)
        return self._start_artifact(agent, manifest, args, session_id)

    def _call(self, clients: list[Any], manifest: SkillManifest, system: str, messages: list[dict[str, Any]],
              start: int = 0) -> tuple[str, int]:
        """Prueba los candidatos desde `start`; solo salta al siguiente si el modelo no esta habilitado en la cuenta."""
        for index in range(start, len(clients)):
            client = clients[index]
            try:
                return client.complete(system, messages, None).text, index
            except Exception as exc:  # noqa: BLE001
                if index + 1 < len(clients) and _model_unavailable(exc):
                    logger.warning("skill_model_unavailable skill=%s model=%s next=%s", manifest.key, getattr(client, "model", None),
                                   getattr(clients[index + 1], "model", None))
                    continue
                raise
        raise RuntimeError("Ningun modelo disponible para la skill")

    def _clients_or_fail(self, agent: Any, manifest: SkillManifest) -> list[Any]:
        clients = self._clients(agent, manifest.model)
        if not clients:
            raise RuntimeError("Sin LLM disponible")
        return clients

    def _run_text(self, agent: Any, manifest: SkillManifest, args: dict[str, Any]) -> dict[str, Any]:
        clients = self._clients_or_fail(agent, manifest)
        text, index = self._call(clients, manifest, build_system_prompt(manifest, args),
                                 [{"role": "user", "content": build_user_prompt(manifest, args)}])
        return {"ok": True, "output": {"skill": manifest.key, "text": text.strip(), "model": getattr(clients[index], "model", None)}}

    def _start_artifact(self, agent: Any, manifest: SkillManifest, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        title = str(args.get(manifest.output.title_param or "") or manifest.name).strip()[:120] or manifest.name
        record = self.artifacts.create_pending(
            company_id=agent.company_id, org_id=getattr(agent, "org_id", "") or "", agent_id=agent.agent_id, session_id=session_id,
            skill_key=manifest.key, skill_version=manifest.version, title=title, content_type="text/html; charset=utf-8",
        )
        if self.run_inline:
            self._generate(agent, manifest, dict(args), record.artifact_id)
        elif self.jobs is not None:
            self.jobs.submit(ARTIFACT_JOB_KIND, company_id=agent.company_id, agent_id=agent.agent_id, payload={
                "artifact_id": record.artifact_id, "agent_id": agent.agent_id, "skill_key": manifest.key, "args": dict(args),
            })
        else:
            self._pool.submit(self._generate, agent, manifest, dict(args), record.artifact_id)
        status = (self.artifacts.get(record.artifact_id) or record).status
        return {"ok": True, "output": {
            "skill": manifest.key,
            "artifact": {"artifact_id": record.artifact_id, "title": title, "status": status, "url": self.artifact_url(record.artifact_id),
                         "kind": manifest.output.kind},
        }}

    def _generate(self, agent: Any, manifest: SkillManifest, args: dict[str, Any], artifact_id: str) -> None:
        from clasificacion_langchain.usage.budget import agent_spend

        with agent_spend(agent, "skills"):  # la generacion en segundo plano cuenta en el tope del agente
            self._generate_artifact(agent, manifest, args, artifact_id)

    def _generate_artifact(self, agent: Any, manifest: SkillManifest, args: dict[str, Any], artifact_id: str) -> None:
        """Genera, verifica (output.checks) y repara hasta output.max_repairs veces; guarda el mejor intento."""
        started = time.perf_counter()
        try:
            clients = self._clients_or_fail(agent, manifest)
            system = build_system_prompt(manifest, args)
            messages: list[dict[str, Any]] = [{"role": "user", "content": build_user_prompt(manifest, args)}]
            best: tuple[bytes, list[str], int, int] | None = None  # (documento, hallazgos, intento, puntaje: menor es mejor)
            last_error = ""
            index = 0
            attempts = 0
            for attempt in range(1 + manifest.output.max_repairs):
                attempts = attempt + 1
                text, index = self._call(clients, manifest, system, messages, start=index)  # las reparaciones usan el mismo modelo
                try:
                    data = finalize_html_artifact(text, max_bytes=manifest.output.max_bytes)
                except SkillOutputError as exc:
                    findings, last_error = [str(exc)], str(exc)
                else:
                    document = data.decode("utf-8")
                    score = findings_score(run_checks_detailed(manifest.output.checks, document, args))
                    findings = run_checks(manifest.output.checks, document, args)
                    if best is None or score < best[3]:
                        best = (data, findings, attempt, score)
                if not findings:
                    break
                if attempt < manifest.output.max_repairs:
                    logger.info("skill_artifact_repair skill=%s artifact_id=%s attempt=%s findings=%s", manifest.key, artifact_id,
                                attempt + 1, len(findings))
                    messages = messages + [{"role": "assistant", "content": text[:60000]}, {"role": "user", "content": repair_prompt(findings)}]
            if best is None:
                raise SkillOutputError(last_error or "Sin documento valido")
            data, findings, chosen, score = best
            quality = {"checks": list(manifest.output.checks), "attempts": attempts, "chosen_attempt": chosen + 1,
                       "score": score, "findings": findings, "passed": not findings}
            model = getattr(clients[index], "model", None)
            self.artifacts.complete(artifact_id, data, model=model, quality=quality)
            logger.info("skill_artifact_ready skill=%s artifact_id=%s agent_id=%s bytes=%s attempts=%s findings=%s model=%s ms=%s",
                        manifest.key, artifact_id, agent.agent_id, len(data), attempts, len(findings), model,
                        int((time.perf_counter() - started) * 1000))
        except SkillOutputError as exc:
            self.artifacts.fail(artifact_id, str(exc))
            logger.warning("skill_artifact_invalid skill=%s artifact_id=%s detail=%s", manifest.key, artifact_id, exc)
        except Exception as exc:  # noqa: BLE001 - el fallo queda en el artefacto; el chat ya respondio
            self.artifacts.fail(artifact_id, f"{type(exc).__name__}: {exc}")
            logger.exception("skill_artifact_failed skill=%s artifact_id=%s", manifest.key, artifact_id)


def repair_prompt(findings: list[str]) -> str:
    listed = "\n".join(f"- {item}" for item in findings)
    return (
        "Un verificador automatico encontro estos defectos en el documento anterior:\n"
        f"{listed}\n\n"
        "Corrigelos reestructurando el layout si hace falta (cambia la direccion del flujo, reagrupa, codos ortogonales con "
        "puertos repartidos en el borde), sin quitar componentes ni relaciones del pedido. Responde solo con el documento "
        "HTML completo corregido, desde <!doctype html> hasta </html>."
    )
