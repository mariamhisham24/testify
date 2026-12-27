from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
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


class RagUploadRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    source: str = Field(default="uploaded-prd", max_length=255)
    content: str = Field(min_length=10, max_length=MAX_UPLOAD_CHARS)
    # Users only ever write into their own PRD namespace.
    namespace: str = Field(default="prd", pattern="^prd$")


class RagSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2_000)
    namespace: str | None = Field(default=None, pattern="^(prd|standards|fixes)$")
    top_k: int = Field(default=4, ge=1, le=12)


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
                title=f"{payload.title} (part {idx + 1})" if len(chunks) > 1 else payload.title,
                source=payload.source,
                content=chunk,
                embedding=vec,
            )
        )
    db.commit()
    return {"ok": True, "chunks_indexed": len(chunks)}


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
