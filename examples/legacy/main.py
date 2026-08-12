"""
FastAPI wrapper around the TriageAgent graph.

Three endpoints map directly to the async, human-in-loop nature of
the graph:
  POST /tickets        -> start a run. May finish immediately (low
                           severity) or come back PAUSED (high severity).
  GET  /tickets/{id}    -> poll status / see the audit log so far.
  POST /tickets/{id}/decision -> resume a paused run with a human's
                           approve/reject, injected via Command(resume=...).

This is deliberately not a single blocking call — that async pause/
resume shape is the point of the whole demo.
"""
import uuid
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from langgraph.types import Command
from graph import build_graph

app = FastAPI(title="TriageAgent")
graph = build_graph()


class TicketIn(BaseModel):
    description: str
    affected_service: str


class DecisionIn(BaseModel):
    decision: str  # "approve" | "reject"


@app.post("/tickets")
def create_ticket(ticket: TicketIn):
    ticket_id = str(uuid.uuid4())[:8]
    config = {"configurable": {"thread_id": ticket_id}}
    initial_state = {
        "ticket_id": ticket_id,
        "description": ticket.description,
        "affected_service": ticket.affected_service,
        "severity": "unset",
        "root_cause": "",
        "human_decision": "",
        "resolution": "",
        "audit_log": [],
    }
    result = graph.invoke(initial_state, config=config)

    if "__interrupt__" in result:
        return {
            "ticket_id": ticket_id,
            "status": "PAUSED_FOR_HUMAN",
            "payload": result["__interrupt__"][0].value,
            "audit_log": result.get("audit_log", []),
        }
    return {
        "ticket_id": ticket_id,
        "status": "RESOLVED",
        "resolution": result["resolution"],
        "audit_log": result["audit_log"],
    }


@app.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: str):
    config = {"configurable": {"thread_id": ticket_id}}
    state = graph.get_state(config)
    if not state.values:
        raise HTTPException(404, "no such ticket")
    return {"ticket_id": ticket_id, "state": state.values, "next": state.next}


@app.post("/tickets/{ticket_id}/decision")
def decide(ticket_id: str, decision: DecisionIn):
    config = {"configurable": {"thread_id": ticket_id}}
    result = graph.invoke(Command(resume=decision.decision), config=config)
    return {
        "ticket_id": ticket_id,
        "status": "RESOLVED",
        "resolution": result["resolution"],
        "audit_log": result["audit_log"],
    }
