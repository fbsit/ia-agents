"""Trazas de cada turno de compra en flow_executions (origin=commerce): el editor muestra la compra paso a paso."""

from __future__ import annotations

import time
import uuid
from typing import Any

from clasificacion_langchain.commerce.domain.workflow import WorkflowDefinition


class CommerceTrace:
    def __init__(self, workflow: WorkflowDefinition) -> None:
        self.workflow = workflow
        self.entries: list[dict[str, Any]] = []
        self.started = time.perf_counter()
        self.started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _node(self, stage_key: str | None) -> tuple[str, str]:
        stage = self.workflow.stages.get(stage_key or "") if stage_key else None
        if stage is None:
            return "commerce", "Motor de compra"
        return stage.node_id or f"n_{stage.key}", stage.label

    def add(self, *, stage_key: str | None, status: str, kind: str, input: Any = None, output: Any = None, error: str | None = None,
            duration_ms: int = 0, reason: str | None = None) -> None:
        node_id, name = self._node(stage_key)
        self.entries.append({"node_id": node_id, "name": name if kind == "stage" else f"{name} · {kind}", "type": "commerce.stage",
                             "status": status, "started_at": None, "duration_ms": duration_ms, "input": input, "output": output,
                             "error": error, "reason": reason, "attempts": 1 if kind != "stage" else 0, "kind": kind})

    def result(self, *, output: dict[str, Any], status: str = "completed") -> dict[str, Any]:
        failed = next((entry for entry in self.entries if entry["status"] == "error"), None)
        return {
            "execution_id": f"exec_{uuid.uuid4().hex[:20]}", "status": status, "started_at": self.started_at,
            "duration_ms": int((time.perf_counter() - self.started) * 1000), "order": [entry["node_id"] for entry in self.entries],
            "pending_node_ids": [], "trace": self.entries, "output": output,
            "error": f"{failed['name']}: {failed['error']}" if failed else None,
        }


def record_trace(execution_service: Any, *, agent: Any, flow_id: str | None, version: int, result: dict[str, Any], message: str,
                 session_id: str, mode: str = "commerce") -> None:
    if execution_service is None:
        return
    execution_service.record(
        company_id=agent.company_id, org_id=agent.org_id, flow_id=flow_id or f"commerce:{agent.agent_id}", version=version, mode=mode,
        result=result, input_payload={"message": message, "agent_id": agent.agent_id}, actor_user_id=f"agent:{agent.agent_id}",
        actor_email=None, stop_after_node_id=None, origin="commerce", conversation_id=session_id,
    )
