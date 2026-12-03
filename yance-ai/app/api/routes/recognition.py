"""Review public evidence for a single company without changing its qualification status."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Company, UserRole
from app.models.recognition import (
    RecognitionAnnouncement,
    RecognitionConfirmation,
    RecognitionEntry,
)
from app.services.enterprise.audit import record_audit
from app.services.enterprise.flags import effective_flags
from app.services.recognition import matching

router = APIRouter(prefix="/companies/{company_id}/recognition-announcements", tags=["recognition"])
REVIEWERS = (UserRole.owner, UserRole.admin)
reviewer = require_roles(*REVIEWERS)


class SourceOut(BaseModel):
    year: int
    batch: int | None
    notice_number: str | None
    revision: int
    published_on: date
    observed_at: datetime
    institution: str
    source_url: str


class MatchOut(SourceOut):
    entry_id: UUID
    company_name: str
    phase: Literal["proposed", "formal"]
    district: str | None
    list_url: str
    locator: dict[str, int]
    list_sha256: str
    recognized_on: date | None
    identity: Literal["credit_code", "name_only"]
    customer_confirmed: bool


class BenchmarkOut(BaseModel):
    year: int
    district: str | None
    count: int | None
    sources: list[SourceOut]


class BoardOut(BaseModel):
    in_region: bool
    can_confirm: bool
    has_previous_review: bool
    matches: list[MatchOut]
    benchmark: BenchmarkOut


class ConfirmationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verified_same_company: Literal[True]


def _company(db, principal, company_id, *, lock=False):
    if not effective_flags(db, principal.tenant_id).get(matching.FLAG, False):
        raise HTTPException(404, "认定公示尚未开放")
    query = select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id)
    company = db.scalar(query.with_for_update() if lock else query)
    if company is None:
        raise HTTPException(404, "企业不存在")
    return company


@router.get("", response_model=BoardOut)
def read_board(company_id: UUID, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id)
    return matching.board(db, company, can_confirm=principal.role in REVIEWERS)


@router.post("/{entry_id}/confirm", response_model=BoardOut)
def confirm(company_id: UUID, entry_id: UUID, data: ConfirmationInput,
            principal: Principal = Depends(reviewer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    in_region, district = matching.company_region(db, company)
    key = db.scalar(select(RecognitionAnnouncement.batch_key).join(
        RecognitionEntry, RecognitionEntry.announcement_id == RecognitionAnnouncement.id,
    ).where(RecognitionEntry.id == entry_id))
    if not in_region or not key:
        raise HTTPException(404, "该名单条目不适用于当前企业")
    # Share the importer lock so a correction cannot race a review.
    db.execute(select(func.pg_advisory_xact_lock(int.from_bytes(bytes.fromhex(key[:16]), "big", signed=True))))
    matched = matching.matches(db, company, district, entry_id)
    if not matched:
        raise HTTPException(404, "该名单条目不适用于当前企业")
    entry, announcement, existing = matched[0]
    if announcement.phase != "formal":
        raise HTTPException(409, "仅可确认正式名单")
    if existing is None:
        db.add(RecognitionConfirmation(tenant_id=company.tenant_id, company_id=company.id, entry_id=entry.id,
                                       confirmed_by=principal.user.id,
                                       identity="credit_code" if entry.credit_code else "name_only"))
        record_audit(db, tenant_id=company.tenant_id, actor_user_id=principal.user.id,
                     action="recognition.confirm", resource_type="company", resource_id=str(company.id),
                     details={"entry_id": str(entry.id), "revision": announcement.revision})
    db.commit()
    return matching.board(db, company, can_confirm=True)
