from typing import Any, Literal, TypedDict


class TriageState(TypedDict):
    ticket_id: str
    description: str
    affected_service: str
    severity: Literal["low", "high", "unset"]
    confidence: float
    classification_rationale: str
    root_cause: str
    suspect_service: str
    proposed_action: str
    blast_radius: list[str]
    tool_trace: list[dict[str, Any]]
    human_decision: str
    resolution: str
    remediation: dict[str, Any]
    audit_log: list[dict[str, Any]]
    status: str


def empty_state(
    *,
    ticket_id: str,
    description: str,
    affected_service: str,
) -> TriageState:
    return {
        "ticket_id": ticket_id,
        "description": description,
        "affected_service": affected_service,
        "severity": "unset",
        "confidence": 0.0,
        "classification_rationale": "",
        "root_cause": "",
        "suspect_service": "",
        "proposed_action": "",
        "blast_radius": [],
        "tool_trace": [],
        "human_decision": "",
        "resolution": "",
        "remediation": {},
        "audit_log": [],
        "status": "RUNNING",
    }
