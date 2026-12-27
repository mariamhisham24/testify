import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth.security import get_current_user
from app.db.database import get_db
from app.db.models import RagDocument, User
from app.rag.embeddings import embed_query, embed_texts
from app.rag.knowledge_seed import seed_standards_if_empty

router = APIRouter(prefix="/api/rag", tags=["rag"])

# Namespaces owned by the platform. Users may read them but never write to
# them; otherwise any account could poison the standards/fix knowledge base
# that every other customer's report cites.
PLATFORM_NAMESPACES = ("standards", "fixes")
MAX_UPLOAD_CHARS = 200_000


_HOSTNAME_RE = re.compile(
    r"^(localhost|[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
    r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+)$")


def normalize_prd_hostname(value: str | None) -> str | None:
    """One hostname a saved PRD belongs to, or None.

    Accepts ``example.com`` or ``https://example.com/...`` and
    keeps only the host. A PRD saved without a hostname is stored
    untied and is never used for any scan — documents must not be
    reused across websites. The per-scan path (prd_text in scan
    creation) needs no hostname from the client at all: the
    server ties it to the validated target.
    """
    if value is None:
        return None
    raw = value.strip().lower()
    if not raw:
        return None
    if "://" in raw:
        raw = urlsplit(raw).hostname or ""
    raw = raw.rstrip(".")
    if len(raw) > 253 or not _HOSTNAME_RE.match(raw):
        raise ValueError("hostname must be a domain like example.com")
    return raw


class RagUploadRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    source: str = Field(default="uploaded-prd", max_length=255)
    content: str = Field(min_length=10, max_length=MAX_UPLOAD_CHARS)
    # Users only ever write into their own PRD namespace.
    namespace: str = Field(default="prd", pattern="^prd$")
    # The one website this document belongs to. Without it the
    # document is stored but never applied to a scan.
    hostname: str | None = Field(default=None, max_length=253)

    @field_validator("hostname")
    @classmethod
    def _hostname_valid(cls, value: str | None) -> str | None:
        return normalize_prd_hostname(value)


class RagSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2_000)
    namespace: str | None = Field(default=None, pattern="^(prd|standards|fixes)$")
    top_k: int = Field(default=4, ge=1, le=12)
    # When given, the user's PRD chunks are limited to documents
    # saved for this hostname (platform knowledge unaffected).
    hostname: str | None = Field(default=None, max_length=253)

    @field_validator("hostname")
    @classmethod
    def _hostname_valid(cls, value: str | None) -> str | None:
        return normalize_prd_hostname(value)


@router.post("/seed")
def seed_rag(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    # Seeding platform knowledge is not a public operation. It stays behind
    # authentication until an admin role exists, and is idempotent.
    inserted = seed_standards_if_empty(db)
    return {"ok": True, "inserted": inserted}


@router.post("/upload")
def upload_document(
    payload: RagUploadRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    chunks = [c.strip() for c in payload.content.split("\n\n") if c.strip()]
    if not chunks:
        chunks = [payload.content.strip()]
    if len(chunks) > 500:
        raise HTTPException(status_code=413, detail="Document has too many sections; split it into smaller uploads")
    vectors = embed_texts(chunks)
    for idx, (chunk, vec) in enumerate(zip(chunks, vectors)):
        db.add(
            RagDocument(
                user_id=current_user.id,
                namespace="prd",
                hostname=payload.hostname,
                title=f"{payload.title} (part {idx + 1})" if len(chunks) > 1 else payload.title,
                source=payload.source,
                content=chunk,
                embedding=vec,
            )
        )
    db.commit()
    return {
        "ok": True,
        "chunks_indexed": len(chunks),
        "hostname": payload.hostname,
        # Honest state: untied documents are not applied to scans.
        "applied_to_scans": payload.hostname is not None,
    }


@router.post("/search")
def search_rag(
    payload: RagSearchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    q_vec = embed_query(payload.query)
    stmt = select(
        RagDocument.id,
        RagDocument.namespace,
        RagDocument.title,
        RagDocument.source,
        RagDocument.content,
        RagDocument.embedding.cosine_distance(q_vec).label("distance"),
    ).where(
        # Tenant isolation: a user sees platform knowledge (user_id IS NULL
        # in standards/fixes) plus only their own uploaded documents.
        # Another customer's PRD chunks must never be retrievable.
        or_(
            RagDocument.user_id == current_user.id,
            (RagDocument.user_id.is_(None)) & (RagDocument.namespace.in_(PLATFORM_NAMESPACES)),
        )
    )
    if payload.namespace:
        stmt = stmt.where(RagDocument.namespace == payload.namespace)
    if payload.hostname:
        stmt = stmt.where(or_(
            RagDocument.namespace.in_(PLATFORM_NAMESPACES),
            RagDocument.hostname == payload.hostname,
        ))
    stmt = stmt.order_by("distance").limit(payload.top_k)

    rows = db.execute(stmt).all()
    return {
        "results": [
            {
                "id": r.id,
                "namespace": r.namespace,
                "title": r.title,
                "source": r.source,
                "content": r.content,
                "score": round(1.0 - float(r.distance), 4),
            }
            for r in rows
        ]
    }
