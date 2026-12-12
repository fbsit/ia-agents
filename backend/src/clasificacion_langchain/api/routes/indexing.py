from __future__ import annotations

from fastapi import APIRouter, Depends

from clasificacion_langchain.api.schemas import AgentIndexBuildPayload, AgentIndexPayload, AgentIndexStatusPayload
from clasificacion_langchain.api.support.agent_views import (
    index_build_payload,
    index_status_payload,
    rebuild_index_payload,
    start_index_build_payload,
)

from ..dependencies import get_accessible_agent, get_principal, get_runtime
from ..runtime import RuntimeContainer


router = APIRouter(tags=["indexing"])


@router.post("/agents/{agent_id}/index/rebuild", response_model=AgentIndexPayload)
def rebuild_index(
    agent_id: str,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> AgentIndexPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return rebuild_index_payload(runtime, agent)


@router.get("/agents/{agent_id}/index/status", response_model=AgentIndexStatusPayload)
def get_index_status(
    agent_id: str,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> AgentIndexStatusPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return index_status_payload(runtime, agent)


@router.post("/agents/{agent_id}/index/builds", response_model=AgentIndexBuildPayload, status_code=202)
def start_index_build(
    agent_id: str,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> AgentIndexBuildPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return start_index_build_payload(runtime, agent)


@router.get("/agents/{agent_id}/index/builds/{build_id}", response_model=AgentIndexBuildPayload)
def get_index_build(
    agent_id: str,
    build_id: str,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> AgentIndexBuildPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return index_build_payload(runtime, agent, build_id)
