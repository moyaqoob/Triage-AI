# TriageAgent — production incident triage

FastAPI + LangGraph agent that **gathers signals → classifies severity → diagnoses root cause → plans remediation → pauses for human approval on high severity → executes (dry-run by default)**.

This is the interview-grade evolution of the original 3-endpoint demo: durable checkpoints, tool traces, idempotency, auth, structured logs, and a service layer you can ship.

## Why this architecture

| Concern | Choice |
|--------|--------|
| Workflow that must **pause mid-run** | LangGraph `interrupt()` + SQLite checkpointer |
| HTTP API | FastAPI lifespan-wired service |
| Side effects | Tool functions (CMDB / deploys / metrics / rollback) |
| LLM outage | Heuristic classifier fallback — graph never hard-fails |
| High severity | Human gate with blast radius + proposed action |
| Mutations | `REMEDIATION_DRY_RUN=true` by default |

```
POST /v1/tickets
        │
        ▼
┌───────────────────┐
│  gather_signals   │  metrics + dependency map
└─────────┬─────────┘
          ▼
┌───────────────────┐
│ classify_severity │  LLM or heuristic
└─────────┬─────────┘
          ▼
┌───────────────────┐
│     diagnose      │  deploy correlation
└─────────┬─────────┘
          ▼
┌───────────────────┐
│    plan_action    │  propose rollback + blast radius
└─────────┬─────────┘
     high │ low
          ├──► human_review_gate (PAUSED) ──resume──┐
          └─────────────────────────────────────────┤
                                                    ▼
                                            ┌────────────┐
                                            │  remediate │
                                            └────────────┘
```

## Quick start

```bash
# from repo root
uv venv
uv sync --extra dev
cp .env.example .env

# run API
uv run uvicorn triage_ai.main:app --reload
```

- API docs: http://127.0.0.1:8000/docs  
- Health: http://127.0.0.1:8000/health  

### Try the HITL flow

```bash
# High severity → pauses
curl -s http://127.0.0.1:8000/v1/tickets \
  -H "Content-Type: application/json" \
  -H "X-Api-Key: dev-secret-change-me" \
  -d '{
    "description": "checkout-api is down, 500s on every request, customers cannot pay",
    "affected_service": "checkout-api",
    "idempotency_key": "demo-1"
  }'

# Approve (use ticket_id from response)
curl -s http://127.0.0.1:8000/v1/tickets/TICKET_ID/decision \
  -H "Content-Type: application/json" \
  -H "X-Api-Key: dev-secret-change-me" \
  -d '{"decision":"approve","actor":"oncall"}'
```

### Tests

```bash
uv run pytest -q
```

### Docker

```bash
docker compose up --build
```

## Project layout

```
triage_ai/
  main.py       # FastAPI app (auth, request IDs, routes)
  service.py    # ticket lifecycle + graph invoke/resume
  graph.py      # LangGraph state machine
  tools.py      # service map / deploys / metrics / rollback
  llm.py        # classifier + graceful fallback
  store.py      # SQLite ticket metadata
  config.py     # pydantic-settings
examples/legacy/  # original demo (graph.py / main.py / test.py)
```

## Production knobs (`.env`)

| Variable | Meaning |
|----------|---------|
| `API_KEY` | Required header `X-Api-Key` (optional in `APP_ENV=dev` if omitted) |
| `CHECKPOINT_PATH` | Durable LangGraph thread state |
| `TICKET_STORE_PATH` | Ticket index + idempotency keys |
| `LLM_ENABLED` + `OPENAI_API_KEY` | Real classifier; else heuristic |
| `REMEDIATION_DRY_RUN` | `true` = no live rollback |
| `WEBHOOK_URL` | Optional status callback on finalize |

## What to say in an interview

1. **Why LangGraph, not a chain** — human approval requires durable mid-run pause; chains can't resume from a checkpoint.  
2. **Service boundary** — FastAPI is thin; `TriageService` owns lifecycle; graph owns decisions.  
3. **Tools vs prompts** — diagnosis uses callable tools (replaceable with real CMDB/Prom APIs) so the agent is grounded.  
4. **Failure modes** — LLM down → heuristic; human rejects → `BLOCKED`; no suspect → `ESCALATED`; dry-run by default.  
5. **Ops** — request IDs, health, idempotency keys, SQLite checkpoints (swap to Postgres checkpointer for multi-instance).

Original minimal demo preserved under `examples/legacy/`.
