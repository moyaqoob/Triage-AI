"""FastAPI application — production wiring around TriageService."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
import structlog
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from triage_ai import __version__
from triage_ai.config import Settings, get_settings
from triage_ai.graph import build_graph
from triage_ai.logging import configure_logging, get_logger
from triage_ai.schemas import (
    DecisionIn,
    HealthResponse,
    TicketCreate,
    TicketResponse,
    TicketSummary,
)
from triage_ai.service import TriageService
from triage_ai.store import TicketStore

log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = TicketStore(settings.ticket_store_path)
        graph = build_graph(settings)
        app.state.settings = settings
        app.state.store = store
        app.state.graph = graph
        app.state.service = TriageService(graph, store, settings)
        log.info(
            "app_started",
            env=settings.app_env,
            version=__version__,
            dry_run=settings.remediation_dry_run,
        )
        yield
        log.info("app_stopped")

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "Production incident triage agent. "
            "LangGraph orchestrates gather → classify → diagnose → plan → "
            "(human gate) → remediate with durable checkpoints."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if not settings.is_prod else [],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        response: Response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        return response

    def get_service(request: Request) -> TriageService:
        return request.app.state.service

    def require_api_key(
        x_api_key: str | None = Header(default=None),
    ) -> None:
        # In dev, allow missing key for easier local exploration of /docs
        if settings.app_env == "dev" and not x_api_key:
            return
        if x_api_key != settings.api_key:
            raise HTTPException(status_code=401, detail="invalid api key")

    @app.get("/health", response_model=HealthResponse, tags=["ops"])
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version=__version__,
            env=settings.app_env,
            llm_enabled=settings.llm_enabled,
            remediation_dry_run=settings.remediation_dry_run,
        )

    @app.post(
        "/v1/tickets",
        response_model=TicketResponse,
        tags=["tickets"],
        dependencies=[Depends(require_api_key)],
    )
    def create_ticket(
        body: TicketCreate,
        svc: TriageService = Depends(get_service),
    ) -> TicketResponse:
        out = svc.create_ticket(
            description=body.description,
            affected_service=body.affected_service,
            idempotency_key=body.idempotency_key,
        )
        return TicketResponse(**{k: out[k] for k in TicketResponse.model_fields if k in out})

    @app.get(
        "/v1/tickets",
        response_model=list[TicketSummary],
        tags=["tickets"],
        dependencies=[Depends(require_api_key)],
    )
    def list_tickets(
        svc: TriageService = Depends(get_service),
        limit: int = 50,
    ) -> list[TicketSummary]:
        return [TicketSummary(**row) for row in svc.list_tickets(limit=min(limit, 200))]

    @app.get(
        "/v1/tickets/{ticket_id}",
        response_model=TicketResponse,
        tags=["tickets"],
        dependencies=[Depends(require_api_key)],
    )
    def get_ticket(
        ticket_id: str,
        svc: TriageService = Depends(get_service),
    ) -> TicketResponse:
        try:
            out = svc.get_ticket(ticket_id)
        except KeyError:
            raise HTTPException(404, "ticket not found") from None
        return TicketResponse(**{k: out[k] for k in TicketResponse.model_fields if k in out})

    @app.post(
        "/v1/tickets/{ticket_id}/decision",
        response_model=TicketResponse,
        tags=["tickets"],
        dependencies=[Depends(require_api_key)],
    )
    def decide(
        ticket_id: str,
        body: DecisionIn,
        svc: TriageService = Depends(get_service),
    ) -> TicketResponse:
        try:
            out = svc.resume(ticket_id, body.decision, body.actor)
        except KeyError:
            raise HTTPException(404, "ticket not found") from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        return TicketResponse(**{k: out[k] for k in TicketResponse.model_fields if k in out})

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled_error", error=str(exc))
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    return app


app = create_app()
