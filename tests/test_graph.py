"""Graph-level tests — durable HITL + low-severity auto path."""

from triage_ai.config import Settings
from triage_ai.graph import build_graph
from triage_ai.state import empty_state
from langgraph.types import Command


def _settings(**overrides) -> Settings:
    base = dict(
        app_env="test",
        llm_enabled=False,
        remediation_dry_run=True,
        api_key="test",
    )
    base.update(overrides)
    return Settings(**base)


def test_low_severity_auto_resolves():
    graph = build_graph(_settings(), use_memory=True)
    config = {"configurable": {"thread_id": "low-1"}}
    result = graph.invoke(
        empty_state(
            ticket_id="low-1",
            description="checkout page button is slightly misaligned on mobile",
            affected_service="auth-api",  # healthy metrics — not elevated error_rate
        ),
        config=config,
    )
    assert "__interrupt__" not in result
    assert result["severity"] == "low"
    assert result["status"] in {"RESOLVED", "ESCALATED"}
    assert result["audit_log"]
    assert any(t["tool"] == "get_service_metrics" for t in result["tool_trace"])


def test_high_severity_pauses_then_resumes():
    graph = build_graph(_settings(), use_memory=True)
    config = {"configurable": {"thread_id": "high-1"}}
    paused = graph.invoke(
        empty_state(
            ticket_id="high-1",
            description="checkout-api is down, 500s on every request, customers can't pay",
            affected_service="checkout-api",
        ),
        config=config,
    )
    assert "__interrupt__" in paused
    payload = paused["__interrupt__"][0].value
    assert payload["proposed_action"]
    assert "blast_radius" in payload

    done = graph.invoke(Command(resume="approve"), config=config)
    assert done["human_decision"] == "approve"
    assert done["status"] == "RESOLVED"
    assert done["remediation"].get("action") == "DRY_RUN_ROLLBACK"


def test_high_severity_reject_blocks():
    graph = build_graph(_settings(), use_memory=True)
    config = {"configurable": {"thread_id": "high-2"}}
    graph.invoke(
        empty_state(
            ticket_id="high-2",
            description="payments outage — data loss risk on checkout",
            affected_service="checkout-api",
        ),
        config=config,
    )
    done = graph.invoke(Command(resume="reject"), config=config)
    assert done["status"] == "BLOCKED"
    assert "BLOCKED" in done["resolution"]
