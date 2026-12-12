"""
Fase 23: uso del tenant (libro billable_events). Solo conteos reales, sin precios.

- GET /internal/ai/usage?from=YYYY-MM-DD&to=YYYY-MM-DD   totales por tipo, por dia y por agente (por defecto: ultimos 30 dias)
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..dependencies import get_runtime
from .internal import internal_context

router = APIRouter(prefix="/internal/ai", tags=["usage"])
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@router.get("/usage")
def usage(request: Request, from_day: str | None = Query(default=None, alias="from"), to_day: str | None = Query(default=None, alias="to"),
          context=Depends(internal_context)) -> dict[str, Any]:
    from clasificacion_langchain.usage import get_ledger

    company_id, org_id, _, _ = context
    today = datetime.now(timezone.utc).date()
    to_value = to_day or today.isoformat()
    from_value = from_day or (today - timedelta(days=29)).isoformat()
    for value in (from_value, to_value):
        if not DAY.match(value):
            raise HTTPException(status_code=400, detail="Las fechas deben ser YYYY-MM-DD")
    if from_value > to_value:
        raise HTTPException(status_code=400, detail="'from' debe ser anterior o igual a 'to'")
    ledger = get_ledger()
    if ledger is None:
        raise HTTPException(status_code=503, detail="La medicion de uso no esta disponible")
    summary = ledger.summary(company_id=company_id, org_id=org_id, from_day=from_value, to_day=to_value)
    names = {agent.agent_id: agent.name for agent in get_runtime(request).agent_service.repository.list_agents({org_id}, company_id=company_id)}
    for row in summary["agents"]:
        row["agent_name"] = names.get(row["agent_id"]) or row["agent_id"]
    return summary
