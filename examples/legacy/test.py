from graph import build_graph
from langgraph.types import Command

graph = build_graph()

print("=== LOW SEVERITY (should auto-resolve, no pause) ===")
config1 = {"configurable": {"thread_id": "t1"}}
r1 = graph.invoke({
    "ticket_id": "t1",
    "description": "checkout page button is slightly misaligned on mobile",
    "affected_service": "checkout-api",
    "severity": "unset", "root_cause": "", "human_decision": "",
    "resolution": "", "audit_log": [],
}, config=config1)
print("status:", "PAUSED" if "__interrupt__" in r1 else "RESOLVED")
print("resolution:", r1.get("resolution"))
for entry in r1["audit_log"]:
    print("  ", entry)

print("\n=== HIGH SEVERITY (should pause for human) ===")
config2 = {"configurable": {"thread_id": "t2"}}
r2 = graph.invoke({
    "ticket_id": "t2",
    "description": "checkout-api is down, 500s on every request, customers can't pay",
    "affected_service": "checkout-api",
    "severity": "unset", "root_cause": "", "human_decision": "",
    "resolution": "", "audit_log": [],
}, config=config2)
if "__interrupt__" in r2:
    print("status: PAUSED_FOR_HUMAN")
    print("interrupt payload:", r2["__interrupt__"][0].value)
else:
    print("!! expected a pause, got:", r2)

print("\n--- human approves, resuming the SAME run from checkpoint ---")
r2b = graph.invoke(Command(resume="approve"), config=config2)
print("status: RESOLVED")
print("resolution:", r2b["resolution"])
for entry in r2b["audit_log"]:
    print("  ", entry)
