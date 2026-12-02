"""Scoped access to the evidence linked to one qualification criterion."""

from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Company
from app.services.enterprise.flags import effective_flags
from app.services.qualifications import evidence

router = APIRouter(prefix="/companies", tags=["qualification-evidence"])


class EvidenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["document", "company_fact"]
    reference_id: UUID
    candidate_id: UUID | None = None
    valid_until: date | None = None
    renew: bool = False


class EvidenceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["confirmed", "rejected", "revoked"]


def _company(db: Session, principal: Principal, company_id: UUID, *, lock=False) -> Company:
    if not evidence.enabled(effective_flags(db, principal.tenant_id)):
        raise HTTPException(404, "企业资质证据库尚未开放")
    query = select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id)
    if lock:
        query = query.with_for_update()
    company = db.scalar(query)
    if not company:
        raise HTTPException(404, "企业不存在")
    return company


@router.get("/{company_id}/qualification-evidence/{qualification_key}/{criterion_key}")
def list_criterion_evidence(
    company_id: UUID, qualification_key: str, criterion_key: str,
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db),
):
    company = _company(db, principal, company_id)
    criterion = evidence.find_criterion(qualification_key, criterion_key)
    can_review = principal.role in evidence.WRITE_ROLES
    return {
        "links": evidence.list_evidence(db, company, qualification_key, criterion_key),
        "options": evidence.options(db, company, criterion) if can_review else [],
        "can_review": can_review,
    }


@router.post("/{company_id}/qualification-evidence/{qualification_key}/{criterion_key}")
def propose_criterion_evidence(
    company_id: UUID, qualification_key: str, criterion_key: str, payload: EvidenceCreate,
    principal: Principal = Depends(require_roles(*evidence.WRITE_ROLES)), db: Session = Depends(get_db),
):
    company = _company(db, principal, company_id, lock=True)
    criterion = evidence.find_criterion(qualification_key, criterion_key)
    result = evidence.add_link(
        db, company=company, qualification_key=qualification_key, criterion=criterion, kind=payload.kind,
        reference_id=payload.reference_id, candidate_id=payload.candidate_id, valid_until=payload.valid_until,
        renew=payload.renew, actor=principal.user.id,
    )
    db.commit()
    return result


@router.patch("/{company_id}/qualification-evidence/{link_id}")
def review_criterion_evidence(
    company_id: UUID, link_id: UUID, payload: EvidenceReview,
    principal: Principal = Depends(require_roles(*evidence.WRITE_ROLES)), db: Session = Depends(get_db),
):
    company = _company(db, principal, company_id, lock=True)
    result = evidence.review_link(db, company=company, link_id=link_id, status=payload.status, actor=principal.user.id)
    db.commit()
    return result
