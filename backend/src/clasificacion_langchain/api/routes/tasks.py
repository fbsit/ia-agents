"""
Tareas largas en segundo plano (rutas internas; las proxea Spring).

- GET  /agents/{id}/tasks                        tareas recientes, limites y si las propuestas estan pausadas
- POST /agents/{id}/tasks                        {request, title?, budget_usd?, max_steps?}: encarga y pide el plan
- GET  /agents/{id}/tasks/{task_id}
- POST /agents/{id}/tasks/{task_id}/approve      {budget_usd?, max_steps?}: aprueba el plan y la pone en cola
- POST /agents/{id}/tasks/{task_id}/reject       rechaza el plan
- POST /agents/{id}/tasks/{task_id}/cancel       cancela antes de que empiece a ejecutarse

Runner de Jarvis en el PC (Claude Code con la cuenta del dueno; consultas salientes, nada entra al PC):
- POST /agents/{id}/tasks/local/claim                    {runner_id}: toma un plan o una ejecucion; instrucciones + token MCP
- POST /agents/{id}/tasks/{task_id}/local/plan           {runner_id, plan, cost_usd?}
- POST /agents/{id}/tasks/{task_id}/local/result         {runner_id, ok, result, cost_usd?, detail?}: Jarvis lo valida

Publica (token de la tarea en Authorization: Bearer tsk_mcp_...):
- POST /public/tasks/mcp                                 herramientas de Jarvis para Claude Code (JSON-RPC)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from clasificacion_langchain.tasks import TaskError, TaskMcpServer, TaskNotFound

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["tasks"])
public_router = APIRouter(prefix="/public/tasks", tags=["tasks"])


class TaskPayload(BaseModel):
    request: str = Field(max_length=4000)
    title: str | None = Field(default=None, max_length=100)
    budget_usd: float | None = None
    max_steps: int | None = None


class ApprovePayload(BaseModel):
    budget_usd: float | None = None
    max_steps: int | None = None


class ClaimPayload(BaseModel):
    runner_id: str = Field(max_length=80)


class LocalPlanPayload(BaseModel):
    runner_id: str = Field(max_length=80)
    plan: str = Field(default="", max_length=20_000)
    cost_usd: float | None = None


class LocalResultPayload(BaseModel):
    runner_id: str = Field(max_length=80)
    ok: bool = True
    result: str = Field(default="", max_length=100_000)
    cost_usd: float | None = None
    detail: str | None = Field(default=None, max_length=2000)


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any, str]:
    company_id, org_id, user_id, _ = context
    service = getattr(get_runtime(request), "task_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Las tareas no estan disponibles en este motor")
    return service, _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id), user_id


def _guard(fn: Any) -> Any:
    try:
        return fn()
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/tasks")
def tasks_overview(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return service.overview(agent)


@router.post("/agents/{agent_id}/tasks")
def task_create(agent_id: str, payload: TaskPayload, request: Request,
                context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.create(agent, payload.model_dump(), created_by=user_id))


# Antes de /tasks/{task_id}/{decision}: "local/claim" no es una decision sobre una tarea llamada "local".
@router.post("/agents/{agent_id}/tasks/local/claim")
def task_local_claim(agent_id: str, payload: ClaimPayload, request: Request,
                     context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return {"task": _guard(lambda: service.claim_local(agent, payload.runner_id))}


@router.post("/agents/{agent_id}/tasks/{task_id}/local/plan")
def task_local_plan(agent_id: str, task_id: str, payload: LocalPlanPayload, request: Request,
                    context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.local_plan(agent, task_id, payload.runner_id, payload.plan, payload.cost_usd))


@router.post("/agents/{agent_id}/tasks/{task_id}/local/result")
def task_local_result(agent_id: str, task_id: str, payload: LocalResultPayload, request: Request,
                      context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.local_result(agent, task_id, payload.runner_id, ok=payload.ok, result=payload.result,
                                               cost_usd=payload.cost_usd, detail=payload.detail))


@router.get("/agents/{agent_id}/tasks/{task_id}")
def task_get(agent_id: str, task_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.get(agent, task_id))


@router.post("/agents/{agent_id}/tasks/{task_id}/approve")
def task_approve(agent_id: str, task_id: str, request: Request, payload: ApprovePayload | None = None,
                 context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    body = payload or ApprovePayload()
    return _guard(lambda: service.approve(agent, task_id, decided_by=user_id, budget_usd=body.budget_usd, max_steps=body.max_steps))


@router.post("/agents/{agent_id}/tasks/{task_id}/{decision}")
def task_decide(agent_id: str, task_id: str, decision: str, request: Request,
                context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    if decision not in {"reject", "cancel"}:
        raise HTTPException(status_code=404, detail="Decision desconocida")
    service, agent, user_id = _ctx(request, context, agent_id)
    if decision == "reject":
        return _guard(lambda: service.reject(agent, task_id, decided_by=user_id))
    return _guard(lambda: service.cancel(agent, task_id, decided_by=user_id))


# ------------------------------------------------------------------ MCP de la tarea (Claude Code en el PC)
def _bearer(request: Request) -> str:
    header = request.headers.get("Authorization") or ""
    return header[7:].strip() if header.lower().startswith("bearer ") else ""


@public_router.post("/mcp")
async def task_mcp(request: Request) -> Response:
    service = getattr(get_runtime(request), "task_service", None)
    if service is None:
        return JSONResponse({"detail": "Las tareas no estan disponibles"}, status_code=503)
    task = service.local_task_for_token(_bearer(request))
    if task is None:
        return JSONResponse({"detail": "Token de tarea invalido, vencido o la tarea ya termino"}, status_code=401)
    try:
        message = await request.json()
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON invalido"}}, status_code=400)
    from starlette.concurrency import run_in_threadpool

    response = await run_in_threadpool(TaskMcpServer(service).handle, message, task)
    if response is None:
        return Response(status_code=202)
    return JSONResponse(response)


@public_router.get("/mcp")
def task_mcp_stream() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})


@public_router.delete("/mcp")
def task_mcp_close() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
