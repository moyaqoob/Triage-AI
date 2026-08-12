"""Application service — owns ticket lifecycle + graph invoke/resume."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import structlog
from langgraph.types import Command

from triage_ai.config import Settings
from triage_ai.state import empty_state
from triage_ai.store import TicketStore

log = structlog.get_logger(__name__)


def _ticket_id() -> str:
    return uuid.uuid4().hex[:12]


def _interrupt_payload(result: dict[str, Any]) -> dict[str, Any] | None:
    if "__interrupt__" not in result:
        return None
    interrupts = result["__interrupt__"]
    if not interrupts:
        return None
    value = interrupts[0].value
    return value if isinstance(value, dict) else {"value": value}


class TriageService:
    def __init__(self, graph, store: TicketStore, settings: Settings):
        self.graph = graph
        self.store = store
        self.settings = settings

    def create_ticket(
        self,
        *,
        description: str,
        affected_service: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if idempotency_key:
            existing = self.store.get_by_idempotency_key(idempotency_key)
            if existing:
                log.info("idempotent_hit", ticket_id=existing.ticket_id)
                return self.get_ticket(existing.ticket_id)

        ticket_id = _ticket_id()
        self.store.create(
            ticket_id=ticket_id,
            description=description,
            affected_service=affected_service,
            idempotency_key=idempotency_key,
            status="RUNNING",
        )

        config = {"configurable": {"thread_id": ticket_id}}
        initial = empty_state(
            ticket_id=ticket_id,
            description=description,
            affected_service=affected_service,
        )
        log.info("ticket_started", ticket_id=ticket_id, service=affected_service)
        result = self.graph.invoke(initial, config=config)
        return self._finalize(ticket_id, result)

    def resume(self, ticket_id: str, decision: str, actor: str) -> dict[str, Any]:
        record = self.store.get(ticket_id)
        if not record:
            raise KeyError(ticket_id)

        snapshot = self.graph.get_state({"configurable": {"thread_id": ticket_id}})
        if not snapshot.values:
            raise KeyError(ticket_id)
        if not snapshot.next:
            raise RuntimeError(f"ticket {ticket_id} is not awaiting a decision")

        config = {"configurable": {"thread_id": ticket_id}}
        log.info("ticket_resume", ticket_id=ticket_id, decision=decision, actor=actor)
        result = self.graph.invoke(Command(resume=decision), config=config)
        out = self._finalize(ticket_id, result)
        out["decided_by"] = actor
        return out

    def get_ticket(self, ticket_id: str) -> dict[str, Any]:
        record = self.store.get(ticket_id)
        if not record:
            raise KeyError(ticket_id)

        snapshot = self.graph.get_state({"configurable": {"thread_id": ticket_id}})
        values = dict(snapshot.values) if snapshot.values else {}
        status = values.get("status") or record.status

        interrupt = None
        if snapshot.tasks:
            for task in snapshot.tasks:
                if getattr(task, "interrupts", None):
                    interrupt = task.interrupts[0].value
                    status = "AWAITING_HUMAN"
                    break

        return {
            "ticket_id": ticket_id,
            "status": status,
            "resolution": values.get("resolution") or None,
            "interrupt": interrupt if isinstance(interrupt, dict) else None,
            "audit_log": values.get("audit_log", []),
            "tool_trace": values.get("tool_trace", []),
            "state": values or None,
            "next": list(snapshot.next) if snapshot.next else [],
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    def list_tickets(self, limit: int = 50) -> list[dict[str, Any]]:
        return [
            {
                "ticket_id": t.ticket_id,
                "status": t.status,
                "description": t.description,
                "affected_service": t.affected_service,
                "created_at": t.created_at,
                "updated_at": t.updated_at,
            }
            for t in self.store.list_tickets(limit=limit)
        ]

    def _finalize(self, ticket_id: str, result: dict[str, Any]) -> dict[str, Any]:
        payload = _interrupt_payload(result)
        if payload is not None:
            status = "AWAITING_HUMAN"
            resolution = None
        else:
            status = result.get("status") or "RESOLVED"
            resolution = result.get("resolution")

        summary = {
            "resolution": resolution,
            "severity": result.get("severity"),
            "root_cause": result.get("root_cause"),
            "proposed_action": result.get("proposed_action"),
            "remediation": result.get("remediation"),
            "interrupt": payload,
        }
        self.store.update(ticket_id, status=status, result=summary)
        self._maybe_webhook(ticket_id, status, summary)

        return {
            "ticket_id": ticket_id,
            "status": status,
            "resolution": resolution,
            "interrupt": payload,
            "audit_log": result.get("audit_log", []),
            "tool_trace": result.get("tool_trace", []),
            "state": {
                k: result[k]
                for k in (
                    "severity",
                    "confidence",
                    "classification_rationale",
                    "root_cause",
                    "suspect_service",
                    "proposed_action",
                    "blast_radius",
                    "human_decision",
                    "remediation",
                )
                if k in result
            },
            "next": ["human_review_gate"] if payload else [],
        }

    def _maybe_webhook(self, ticket_id: str, status: str, summary: dict[str, Any]) -> None:
        url = self.settings.webhook_url
        if not url:
            return
        try:
            with httpx.Client(timeout=5.0) as client:
                client.post(
                    url,
                    json={"ticket_id": ticket_id, "status": status, **summary},
                )
            log.info("webhook_delivered", ticket_id=ticket_id, status=status)
        except Exception as exc:
            log.warning("webhook_failed", ticket_id=ticket_id, error=str(exc))
