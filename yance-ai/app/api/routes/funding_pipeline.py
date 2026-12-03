"""Company funding records, proof-based state transitions and scoped discovery."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Company
from app.services.enterprise.flags import effective_flags
from app.services.funding import pipeline

router = APIRouter(prefix="/companies/{company_id}/funding-pipeline", tags=["funding-pipeline"])
writer = require_roles(*pipeline.WRITE)


class OpportunityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opportunity_id: UUID


class ApplicationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: UUID
    expected_updated_at: AwareDatetime


class StageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    stage: Literal["preparing", "submitted", "approved", "rejected", "received"]
    occurred_on: date
    reference: str = Field(min_length=2, max_length=240)
    amount: Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=2, allow_inf_nan=False)] | None = None
    document_id: UUID | None = None
    expected_updated_at: AwareDatetime


def _company(db, principal, company_id, *, lock=False):
    if not effective_flags(db, principal.tenant_id).get(pipeline.FLAG, False):
        raise HTTPException(404, "资金管线尚未开放")
    stmt = select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id)
    company = db.scalar(stmt.with_for_update() if lock else stmt.with_for_update(read=True))
    if not company:
        raise HTTPException(404, "企业不存在")
    return company


@router.get("")
def board(company_id: UUID, compact: bool = False,
          principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id)
    return pipeline.board(db, company, principal.role, compact=compact)


@router.post("/discover")
def discover(company_id: UUID, principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    result = pipeline.discover(db, company, pipeline.published_profile(db, company), principal.user.id)
    db.commit()
    return result


@router.post("/opportunities")
def add_opportunity(company_id: UUID, data: OpportunityInput,
                    principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    row = pipeline.create_from_opportunity(db, company, data.opportunity_id, principal.user.id)
    result = {"id": str(row.id)}
    db.commit()
    return result


@router.put("/{item_id}/application")
def bind_application(company_id: UUID, item_id: UUID, data: ApplicationInput,
                     principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    row = pipeline.get_item(db, company, item_id)
    if row.application_id != data.application_id and data.expected_updated_at != row.updated_at:
        raise HTTPException(409, "资金事项已更新，请刷新")
    pipeline.bind_application(db, company, row, data.application_id, principal.user.id)
    db.commit()
    return {"id": str(item_id)}


@router.post("/{item_id}/transitions")
def transition(company_id: UUID, item_id: UUID, data: StageInput,
               principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    row = pipeline.get_item(db, company, item_id)
    if data.expected_updated_at != row.updated_at:
        raise HTTPException(409, "资金事项已更新，请刷新后再记录阶段")
    if "\x00" in data.reference:
        raise HTTPException(422, "核对说明含无效字符")
    pipeline.transition(db, company, row, stage=data.stage, occurred_on=data.occurred_on,
                        reference=data.reference, amount=data.amount, document_id=data.document_id,
                        actor=principal.user.id, role=principal.role)
    result = {"id": str(item_id), "stage": row.stage}
    db.commit()
    return result
