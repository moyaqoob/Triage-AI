"""TriageAgent graph — durable human-in-the-loop incident orchestration.

Flow:
  gather_signals -> classify_severity -> diagnose -> plan_action
       |                                              |
       |                         high --> human_review_gate --> remediate -> END
       |                         low  ----------------------------^
"""

from __future__ import annotations

from typing import Any

import structlog
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, StateGraph
from langgraph.types import interrupt

from triage_ai.config import Settings, get_settings
from triage_ai.llm import sync_classify
from triage_ai.state import TriageState
from triage_ai import tools

log = structlog.get_logger(__name__)


def _log(state: TriageState, node: str, note: str) -> dict[str, Any]:
    entry = {"node": node, "note": note}
    return {"audit_log": state["audit_log"] + [entry]}


def _trace(state: TriageState, result: tools.ToolResult) -> list[dict[str, Any]]:
    return state["tool_trace"] + [
        {
            "tool": result.name,
            "ok": result.ok,
            "note": result.note,
            "data": result.data,
        }
    ]


def gather_signals(state: TriageState) -> dict[str, Any]:
    """Pull live-ish signals before classification (metrics + deps)."""
    metrics = tools.get_service_metrics(state["affected_service"])
    deps = tools.get_dependencies(state["affected_service"])
    trace = _trace(state, metrics)
    trace = trace + [
        {
            "tool": deps.name,
            "ok": deps.ok,
            "note": deps.note,
            "data": deps.data,
        }
    ]
    return {
        "tool_trace": trace,
        **_log(
            state,
            "gather_signals",
            f"{metrics.note}; {deps.note}",
        ),
    }


def classify_severity(state: TriageState, *, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    metrics_entry = next(
        (t for t in reversed(state["tool_trace"]) if t["tool"] == "get_service_metrics"),
        None,
    )
    metrics = (metrics_entry or {}).get("data", {}).get("metrics")
    result = sync_classify(
        settings,
        description=state["description"],
        affected_service=state["affected_service"],
        metrics=metrics,
    )
    return {
        "severity": result["severity"],
        "confidence": result["confidence"],
        "classification_rationale": result["rationale"],
        **_log(
            state,
            "classify_severity",
            f"{result['severity']} ({result['provider']}, conf={result['confidence']:.2f}): {result['rationale']}",
        ),
    }


def diagnose(state: TriageState) -> dict[str, Any]:
    """Walk dependency + deploy correlation — the SRE 'why' step."""
    svc = state["affected_service"]
    deps_tool = tools.get_dependencies(svc)
    deps = deps_tool.data["dependencies"]
    deploys = tools.get_recent_deploys([svc, *deps])
    suspect = None
    deploy_info = None
    for name, info in deploys.data["deploys"].items():
        suspect = name
        deploy_info = info
        break

    if suspect and deploy_info:
        cause = (
            f"{suspect} deployed {deploy_info['version']} at "
            f"{deploy_info['deployed_at']} (by {deploy_info['author']}), "
            f"upstream of {svc}"
        )
    else:
        cause = (
            f"no recent deploy correlated for {svc} deps={deps or []}; "
            "manual investigation required"
        )

    # Also capture metrics on suspect if any
    extra_trace = _trace(state, deps_tool)
    extra_trace = extra_trace + [
        {
            "tool": deploys.name,
            "ok": deploys.ok,
            "note": deploys.note,
            "data": deploys.data,
        }
    ]
    if suspect:
        m = tools.get_service_metrics(suspect)
        extra_trace = extra_trace + [
            {"tool": m.name, "ok": m.ok, "note": m.note, "data": m.data}
        ]

    return {
        "root_cause": cause,
        "suspect_service": suspect or "",
        "tool_trace": extra_trace,
        **_log(state, "diagnose", cause),
    }


def plan_action(state: TriageState) -> dict[str, Any]:
    """Propose remediation + compute blast radius before any mutate."""
    target = state["suspect_service"] or state["affected_service"]
    radius = tools.blast_radius(target)
    if state["suspect_service"]:
        action = f"rollback {target} to previous version"
    else:
        action = f"page on-call for {state['affected_service']}; no safe auto-rollback target"

    return {
        "proposed_action": action,
        "blast_radius": radius.data["upstream_impacted"],
        "tool_trace": _trace(state, radius),
        "status": "AWAITING_HUMAN" if state["severity"] == "high" else state["status"],
        **_log(
            state,
            "plan_action",
            f"propose '{action}'; blast_radius={radius.data['upstream_impacted']}",
        ),
    }


def human_review_gate(state: TriageState) -> dict[str, Any]:
    """Durable pause — checkpointer freezes state until Command(resume=...)."""
    decision = interrupt(
        {
            "question": "Approve proposed remediation?",
            "ticket_id": state["ticket_id"],
            "severity": state["severity"],
            "confidence": state["confidence"],
            "root_cause": state["root_cause"],
            "proposed_action": state["proposed_action"],
            "blast_radius": state["blast_radius"],
        }
    )
    return {
        "human_decision": str(decision),
        "status": "RUNNING",
        **_log(state, "human_review_gate", f"human said: {decision}"),
    }


def remediate(state: TriageState, *, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    high = state["severity"] == "high"
    approved = state.get("human_decision") == "approve"

    if high and not approved:
        resolution = "BLOCKED — human rejected or did not approve; no mutation"
        return {
            "resolution": resolution,
            "remediation": {"action": "none", "reason": "not_approved"},
            "status": "BLOCKED",
            **_log(state, "remediate", resolution),
        }

    if not state["suspect_service"]:
        resolution = (
            f"ESCALATED — {state['proposed_action']} "
            f"(root_cause: {state['root_cause']})"
        )
        return {
            "resolution": resolution,
            "remediation": {"action": "escalate", "reason": "no_suspect"},
            "status": "ESCALATED",
            **_log(state, "remediate", resolution),
        }

    result = tools.execute_rollback(
        state["suspect_service"],
        dry_run=settings.remediation_dry_run,
        reason=state["root_cause"],
    )
    mode = "dry-run" if settings.remediation_dry_run else "live"
    resolution = (
        f"RESOLVED ({mode}): {result.note} — {state['root_cause']}"
    )
    return {
        "resolution": resolution,
        "remediation": result.data,
        "tool_trace": _trace(state, result),
        "status": "RESOLVED",
        **_log(state, "remediate", resolution),
    }


def route_after_plan(state: TriageState) -> str:
    return "human_review_gate" if state["severity"] == "high" else "remediate"


def build_checkpointer(settings: Settings | None = None):
    settings = settings or get_settings()
    settings.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    # SqliteSaver.from_conn_string returns a context manager in recent versions;
    # open a persistent connection for the app lifetime.
    import sqlite3

    conn = sqlite3.connect(str(settings.checkpoint_path), check_same_thread=False)
    return SqliteSaver(conn)


def build_graph(
    settings: Settings | None = None,
    *,
    checkpointer=None,
    use_memory: bool = False,
):
    settings = settings or get_settings()

    def _classify(state: TriageState) -> dict[str, Any]:
        return classify_severity(state, settings=settings)

    def _remediate(state: TriageState) -> dict[str, Any]:
        return remediate(state, settings=settings)

    g = StateGraph(TriageState)
    g.add_node("gather_signals", gather_signals)
    g.add_node("classify_severity", _classify)
    g.add_node("diagnose", diagnose)
    g.add_node("plan_action", plan_action)
    g.add_node("human_review_gate", human_review_gate)
    g.add_node("remediate", _remediate)

    g.set_entry_point("gather_signals")
    g.add_edge("gather_signals", "classify_severity")
    g.add_edge("classify_severity", "diagnose")
    g.add_edge("diagnose", "plan_action")
    g.add_conditional_edges(
        "plan_action",
        route_after_plan,
        {
            "human_review_gate": "human_review_gate",
            "remediate": "remediate",
        },
    )
    g.add_edge("human_review_gate", "remediate")
    g.add_edge("remediate", END)

    if checkpointer is None:
        checkpointer = InMemorySaver() if use_memory else build_checkpointer(settings)

    compiled = g.compile(checkpointer=checkpointer)
    log.info(
        "graph_compiled",
        checkpointer=type(checkpointer).__name__,
        dry_run=settings.remediation_dry_run,
        llm_enabled=settings.llm_enabled,
    )
    return compiled
