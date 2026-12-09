import sys
import asyncio

if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import create_tables, verify_runtime_database_role
from app.logger import setup_logging, shutdown_logging          # ← IST rotating file logger
from app.routers import auth, leads, audits, campaigns, activity, replies, email_review, proposals, gsc, ai_search, email_verification, api_usage

# ── Logging must be configured FIRST, before anything writes a log line ───────
setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create DB tables on startup and verify least-privilege connection."""
    logger.info("=" * 60)
    logger.info("TEB Solutions LeadGen OS starting up (v4.1.0)")
    logger.info("=" * 60)
    await create_tables()
    await verify_runtime_database_role()
    logger.info("Database tables and least-privilege role verified.")

    from app.services.campaign_scheduler import get_campaign_scheduler
    scheduler = get_campaign_scheduler()
    await scheduler.start()

    # Reconcile orphaned in-flight records from any previous abrupt server termination
    try:
        interrupted_batches = 0
        try:
            interrupted_batches = await audits.recover_interrupted_batch_sessions()
        except Exception as exc:
            logger.warning("Batch-session recovery unavailable; apply v7_1_0_audit_batch_sessions.sql before using durable resume: %s", exc)
        from app.database import AsyncSessionLocal
        from app.models import Lead, Audit, LeadStatus, AuditStatus
        from sqlalchemy import update
        async with AsyncSessionLocal() as session:
            await session.execute(
                update(Lead).where(Lead.status == LeadStatus.auditing).values(status=LeadStatus.new)
            )
            # Reset both running (mid-crawl) and pending (queued but not started)
            # audits to failed on startup.  This prevents new_only mode from
            # skipping them (they have an audit row so they wouldn't be re-queued)
            # or re-queuing them as duplicates.  Users can re-trigger them manually
            # or via a new batch after the restart.
            await session.execute(
                update(Audit)
                .where(Audit.status.in_([AuditStatus.running, AuditStatus.pending]))
                .values(
                    status=AuditStatus.failed,
                    audit_lifecycle="FAILED",
                    error_message="Server restarted while audit was in-flight or queued."
                )
            )
            await session.commit()
        if interrupted_batches:
            logger.info("Marked %s interrupted audit batch session(s) resumable after restart.", interrupted_batches)
    except Exception as exc:
        logger.warning(f"Failed to reconcile orphaned auditing records on startup: {exc}")

    yield

    await scheduler.stop()
    logger.info("LeadGen OS shutting down.")
    shutdown_logging()


app = FastAPI(
    title="TEB Solutions LeadGen API",
    description=(
        "Lead Generation, Automated SEO Audit & Outreach SaaS — "
        "Internal Use Only"
    ),
    version="4.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL, "http://localhost:5174", "http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request / Response Logger Middleware ──────────────────────────────────────
_QUIET_POLL_EXACT_PATHS = frozenset({
    "/", "/health", "/favicon.ico",
    "/campaigns/", "/campaigns/sender-status", "/campaigns/segments",
    "/audits/stats", "/audits/batch-status",
    "/leads/discovery/jobs",
    "/email-verify/progress", "/email-verify/stats",
    "/activity/", "/activity/metrics",
    "/replies/stats", "/email-review/stats",
})


@app.middleware("http")
async def _log_requests(request: Request, call_next):
    """Log API requests while skipping fast 2xx polling noise so logs stay compact."""
    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - start) * 1000

    path = request.url.path
    is_quiet_poll = (
        request.method == "GET"
        and response.status_code < 400
        and elapsed_ms < 1500
        and (
            path in _QUIET_POLL_EXACT_PATHS
            or path.startswith("/leads/discovery/jobs/")
        )
    )
    if not is_quiet_poll:
        level = logging.WARNING if response.status_code >= 400 else logging.INFO
        logger.log(
            level,
            "HTTP %s %s -> %d  (%.0fms)",
            request.method,
            path,
            response.status_code,
            elapsed_ms,
        )

    return response


# ── Routers ───────────────────────────────────────────────────────────────────
app.include_router(auth.router)
app.include_router(leads.router)
app.include_router(audits.router)
app.include_router(campaigns.router)
app.include_router(activity.router)
app.include_router(replies.router)
app.include_router(email_review.router)
app.include_router(proposals.router)
app.include_router(gsc.router)
app.include_router(ai_search.router)
app.include_router(email_verification.router)
app.include_router(api_usage.router)


# ── Frontend client-side error sink ─────────────────────────────────────────
from datetime import datetime, timezone, timedelta
from pydantic import BaseModel
from typing import Optional

IST = timezone(timedelta(hours=5, minutes=30))
_fe_logger = logging.getLogger("frontend")


class FrontendLogEntry(BaseModel):
    level:   str            # "error" | "warn" | "info"
    message: str
    context: Optional[str] = None   # URL, component name, etc.


@app.post("/api/logs/frontend", tags=["logs"], summary="Frontend error sink")
@app.post("/logs/frontend", tags=["logs"], summary="Frontend error sink (proxied)")
async def receive_frontend_log(entry: FrontendLogEntry):
    """
    Accepts structured log entries from the React frontend and writes them
    into the same rotating IST log file as the backend.
    """
    ist_ts = datetime.now(tz=IST).strftime("%Y-%m-%d %H:%M:%S IST")
    level_map = {"error": logging.ERROR, "warn": logging.WARNING, "info": logging.INFO}
    lvl = level_map.get(entry.level.lower(), logging.INFO)

    ctx = f" [{entry.context}]" if entry.context else ""
    _fe_logger.log(lvl, "[BROWSER]%s %s", ctx, entry.message)
    return {"ok": True}


@app.get("/", tags=["health"])
async def root():
    return {
        "app": settings.APP_NAME,
        "status": "online",
        "docs": "/docs",
    }


@app.get("/health", tags=["health"])
async def health():
    return {"status": "ok"}
