"""Domain verification endpoints. Auth + tenant-scoped throughout."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth.security import get_current_user
from app.db.database import get_db
from app.db.models import Domain, User
from app.domains import service

router = APIRouter(prefix="/api/domains", tags=["domains"])


class DomainCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    hostname: str = Field(min_length=3, max_length=255)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_domain(
    payload: DomainCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    domain = service.create_domain(db, current_user, payload.hostname)
    return service.serialize_domain(domain)


@router.get("")
def list_domains(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    rows = (
        db.query(Domain)
        .filter(Domain.user_id == current_user.id)
        .order_by(Domain.created_at.desc())
        .all()
    )
    return {"domains": [service.serialize_domain(domain) for domain in rows]}


@router.post("/{domain_id}/verify")
async def verify_domain(
    domain_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    domain = await service.verify_domain(db, current_user, domain_id)
    return {
        "ok": True,
        "id": domain.id,
        "hostname": domain.hostname,
        "method": domain.verification_method,
        "is_verified": domain.is_verified,
        "verified_at": domain.verified_at.isoformat() if domain.verified_at else None,
    }


class TestAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=512)
    login_url: str | None = Field(default=None, max_length=2048)


@router.put("/{domain_id}/test-account")
def save_test_account(
    domain_id: str,
    payload: TestAccountRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Save a throwaway test account (verified domains only).

    The response carries state only — the credentials are never
    returned after save, here or anywhere else.
    """
    domain = service.save_test_account(
        db,
        current_user,
        domain_id,
        username=payload.username,
        password=payload.password,
        login_url=payload.login_url,
    )
    return service.serialize_domain(domain)


@router.delete("/{domain_id}/test-account")
def remove_test_account(
    domain_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    domain = service.remove_test_account(db, current_user, domain_id)
    return service.serialize_domain(domain)
