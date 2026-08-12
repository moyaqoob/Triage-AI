"""Domain tools the agent can call — stand-ins for CMDB / deploy / metrics APIs.

In production these become HTTP clients with timeouts, retries, and auth.
The graph nodes stay the same; only the tool implementations swap.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# Seeded service map (would be Postgres / CMDB in prod)
SERVICE_DEPS: dict[str, list[str]] = {
    "checkout-api": ["payments-svc", "inventory-svc"],
    "payments-svc": ["stripe-gateway", "fraud-svc"],
    "inventory-svc": ["postgres-inventory"],
    "fraud-svc": ["ml-fraud-model"],
    "auth-api": ["session-store", "identity-svc"],
}

RECENT_DEPLOYS: dict[str, dict[str, str]] = {
    "payments-svc": {
        "deployed_at": "2026-08-12T06:40:00Z",
        "version": "v2.14.1",
        "author": "deploy-bot",
    },
    "fraud-svc": {
        "deployed_at": "2026-08-11T18:00:00Z",
        "version": "v1.9.0",
        "author": "ml-platform",
    },
}

# Synthetic error-rate snapshots (would be Prometheus / Datadog)
METRICS: dict[str, dict[str, float]] = {
    "checkout-api": {"error_rate": 0.42, "p99_ms": 2400.0, "rps": 120.0},
    "payments-svc": {"error_rate": 0.38, "p99_ms": 1800.0, "rps": 95.0},
    "inventory-svc": {"error_rate": 0.01, "p99_ms": 80.0, "rps": 200.0},
    "auth-api": {"error_rate": 0.02, "p99_ms": 120.0, "rps": 500.0},
}


@dataclass
class ToolResult:
    name: str
    ok: bool
    data: dict[str, Any]
    note: str


def get_dependencies(service: str) -> ToolResult:
    deps = SERVICE_DEPS.get(service, [])
    return ToolResult(
        name="get_dependencies",
        ok=True,
        data={"service": service, "dependencies": deps},
        note=f"found {len(deps)} direct dependencies for {service}",
    )


def get_recent_deploys(services: list[str], since_hours: int = 24) -> ToolResult:
    """Return deploys for the given services (seeded data ignores since_hours)."""
    hits = {s: RECENT_DEPLOYS[s] for s in services if s in RECENT_DEPLOYS}
    return ToolResult(
        name="get_recent_deploys",
        ok=True,
        data={"since_hours": since_hours, "deploys": hits},
        note=f"found {len(hits)} recent deploys among {services}",
    )


def get_service_metrics(service: str) -> ToolResult:
    metrics = METRICS.get(
        service,
        {"error_rate": 0.0, "p99_ms": 50.0, "rps": 10.0},
    )
    return ToolResult(
        name="get_service_metrics",
        ok=True,
        data={"service": service, "metrics": metrics},
        note=f"error_rate={metrics['error_rate']:.0%} p99={metrics['p99_ms']}ms",
    )


def blast_radius(service: str) -> ToolResult:
    """BFS upstream dependents that would be impacted by a rollback of `service`."""
    reverse: dict[str, list[str]] = {}
    for parent, kids in SERVICE_DEPS.items():
        for kid in kids:
            reverse.setdefault(kid, []).append(parent)

    impacted: set[str] = set()
    queue = [service]
    while queue:
        cur = queue.pop()
        for parent in reverse.get(cur, []):
            if parent not in impacted:
                impacted.add(parent)
                queue.append(parent)

    return ToolResult(
        name="blast_radius",
        ok=True,
        data={"service": service, "upstream_impacted": sorted(impacted)},
        note=f"rollback of {service} impacts {len(impacted)} upstream services",
    )


def execute_rollback(
    service: str,
    *,
    dry_run: bool,
    reason: str,
) -> ToolResult:
    action = "DRY_RUN_ROLLBACK" if dry_run else "ROLLBACK"
    now = datetime.now(timezone.utc).isoformat()
    log.info("remediation", action=action, service=service, reason=reason)
    return ToolResult(
        name="execute_rollback",
        ok=True,
        data={
            "action": action,
            "service": service,
            "reason": reason,
            "executed_at": now,
            "dry_run": dry_run,
        },
        note=f"{action} queued for {service}",
    )
