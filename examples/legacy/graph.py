"""
TriageAgent — core state machine.

Why LangGraph and not a LangChain chain: step 4 below has to PAUSE
execution mid-run, wait for a real human decision, then RESUME from
exactly where it left off. A linear chain has no mechanism for that —
it runs start to finish in one call. LangGraph's `interrupt()` +
checkpointer gives you a durable pause point: the graph literally
stops executing and returns control to whoever is driving it, then
picks the run back up later with the human's input injected in.
That's the entire reason this is a graph and not a chain.
"""
from typing import TypedDict, Literal
from langgraph.graph import StateGraph, END
from langgraph.types import interrupt, Command
from langgraph.checkpoint.memory import InMemorySaver

# ---- fake service dependency graph (stand-in for a real service map) ----
# In the real version this would be a Postgres table populated from
# your deploy/CMDB system. Hardcoded here so the graph logic is what
# gets exercised, not data plumbing.
SERVICE_DEPS = {
    "checkout-api": ["payments-svc", "inventory-svc"],
    "payments-svc": ["stripe-gateway", "fraud-svc"],
    "inventory-svc": ["postgres-inventory"],
    "fraud-svc": ["ml-fraud-model"],
}
RECENT_DEPLOYS = {
    "payments-svc": "2026-08-12T06:40:00Z",  # deployed 3hrs before ticket
}


class TriageState(TypedDict):
    ticket_id: str
    description: str
    affected_service: str
    severity: Literal["low", "high", "unset"]
    root_cause: str
    human_decision: str
    resolution: str
    audit_log: list[dict]


def _log(state: TriageState, node: str, note: str) -> dict:
    entry = {"node": node, "note": note}
    return {"audit_log": state["audit_log"] + [entry]}


def classify_severity(state: TriageState) -> dict:
    """Cheap heuristic stand-in for an LLM call — swap for a real
    prompt later, the graph shape doesn't change."""
    desc = state["description"].lower()
    severity = "high" if any(k in desc for k in ("down", "500", "outage", "data loss")) else "low"
    return {"severity": severity, **_log(state, "classify_severity", f"-> {severity}")}


def trace_root_cause(state: TriageState) -> dict:
    """Walks the dependency graph one hop and checks for a recent
    deploy on any dependency — the actual 'diagnose' step SynOps
    describes as tracing the dependency chain."""
    svc = state["affected_service"]
    deps = SERVICE_DEPS.get(svc, [])
    suspect = next((d for d in deps if d in RECENT_DEPLOYS), None)
    if suspect:
        cause = f"{suspect} deployed at {RECENT_DEPLOYS[suspect]}, upstream of {svc}"
    else:
        cause = f"no recent deploy found in {deps or 'no known dependencies'}; needs manual dig"
    return {"root_cause": cause, **_log(state, "trace_root_cause", cause)}


def human_review_gate(state: TriageState) -> dict:
    """THE node. Execution pauses here for high-severity tickets.
    interrupt() suspends the graph and surfaces a payload to whatever
    is calling it (a CLI, an API endpoint, a Slack action). When the
    graph is resumed with Command(resume=...), execution continues
    from this exact point — the checkpointer is what makes that
    possible, it persisted the full state when we paused."""
    decision = interrupt({
        "question": "Approve auto-resolution?",
        "ticket_id": state["ticket_id"],
        "root_cause": state["root_cause"],
    })
    return {"human_decision": decision, **_log(state, "human_review_gate", f"human said: {decision}")}


def resolve(state: TriageState) -> dict:
    if state["severity"] == "high" and state.get("human_decision") != "approve":
        resolution = "BLOCKED — awaiting human approval, no action taken"
    else:
        resolution = f"Auto-resolved: rolled back suspect service per root cause — {state['root_cause']}"
    return {"resolution": resolution, **_log(state, "resolve", resolution)}


def route_after_classify(state: TriageState) -> str:
    return "human_review_gate" if state["severity"] == "high" else "resolve"


def build_graph():
    g = StateGraph(TriageState)
    g.add_node("classify_severity", classify_severity)
    g.add_node("trace_root_cause", trace_root_cause)
    g.add_node("human_review_gate", human_review_gate)
    g.add_node("resolve", resolve)

    g.set_entry_point("classify_severity")
    g.add_edge("classify_severity", "trace_root_cause")
    g.add_conditional_edges("trace_root_cause", route_after_classify, {
        "human_review_gate": "human_review_gate",
        "resolve": "resolve",
    })
    g.add_edge("human_review_gate", "resolve")
    g.add_edge("resolve", END)

    return g.compile(checkpointer=InMemorySaver())
