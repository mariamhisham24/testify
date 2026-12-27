import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth.router import router as auth_router
from app.config import settings
from app.db.database import SessionLocal, init_db
from app.domains.router import router as domains_router
from app.rag.router import router as rag_router
from app.report.router import router as report_router
from app.retention import cleanup_old_artifacts
from app.scans.router import router as scans_router
from app.scans.service import fail_interrupted_scans

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.DATABASE_URL:
        init_db()
        # Scans run in-process: anything still queued/running at
        # startup was interrupted by the previous process dying
        # (restart/deploy/crash). Fail it and refund the credit
        # instead of leaving it "running" forever.
        if SessionLocal is not None:
            db = SessionLocal()
            try:
                fail_interrupted_scans(db)
            except Exception:
                db.rollback()
                logger.exception("startup sweep for interrupted scans failed")
            finally:
                db.close()
    # Retention sweep: old scan artifacts / orphaned live frames /
    # captured outbox mail. Never blocks boot.
    try:
        cleanup_old_artifacts(settings)
    except Exception:
        logger.exception("startup retention sweep failed")
    yield


app = FastAPI(
    title="Testify API",
    description="AI-Driven Adversarial QA, UX Clarity Audit & Traffic Resilience Platform",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth_router)
app.include_router(rag_router)
app.include_router(domains_router)
app.include_router(scans_router)
app.include_router(report_router)


@app.get("/health")
def health_check() -> dict[str, str]:
    """Basic health check endpoint."""
    return {"status": "ok", "service": "testify-backend"}
