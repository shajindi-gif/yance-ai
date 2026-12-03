"""Private application outcome revisions and opt-in aggregate evaluation."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal
from app.core.db import get_db
from app.models.application_outcome import ApplicationOutcome as Outcome
from app.models.models import Application, Document
from app.services.applications import outcomes
from app.services.enterprise.agency_delegation import GRANT_MANAGERS, has_flag
from app.services.enterprise.audit import record_audit
from app.services.funding.pipeline import today
from app.services.qualifications.evidence import USABLE_DOCUMENT

router = APIRouter(tags=["application-outcomes"])
ROOT = "/applications/{application_id}/outcome"
ADMIN = "/admin/application-outcomes"


class OutcomeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_revision: int = Field(ge=0)
    policy_version_id: UUID | None
    result: Literal["pending", "approved", "not_approved"]
    decided_on: date | None = None
    amount: str | None = Field(default=None, pattern=r"^(0|[1-9][0-9]{0,13})(\.[0-9]{1,2})?$")
    note: str | None = Field(default=None, max_length=1500)
    change_reason: str | None = Field(default=None, max_length=300)
    proof_id: UUID | None = None

    @field_validator("note", "change_reason")
    @classmethod
    def readable(cls, value):
        if value is not None and "\x00" in value:
            raise ValueError("不得包含空字符")
        return value or None


class ConsentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    allowed: bool


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed_against_proof: Literal[True]


def session(response: Response, principal: Principal = Depends(get_principal)):
    response.headers["Cache-Control"] = "no-store"
    if principal.auth_kind != "jwt":
        raise HTTPException(403, "申报结果仅支持登录账号")
    return principal


def customer(principal: Principal = Depends(session)):
    if principal.role not in GRANT_MANAGERS:
        raise HTTPException(403, "仅企业负责人或管理员可管理申报结果")
    return principal


def platform(principal: Principal = Depends(session)):
    if not principal.user.is_platform_admin:
        raise HTTPException(403, "需要平台评测权限")
    return principal


def _application(db, principal, application_id, *, lock=False):
    query = select(Application).where(Application.id == application_id, Application.tenant_id == principal.tenant_id)
    application = db.scalar(query.with_for_update() if lock else query)
    if not application:
        raise HTTPException(404, "申报项目不存在或不可访问")
    return application


def _audit(db, principal, action, identifier, **details):
    record_audit(db, tenant_id=principal.tenant_id, actor_user_id=principal.user.id,
                 action=f"application_outcome.{action}", resource_type="application_outcome",
                 resource_id=str(identifier), details=details)


def _out(row, *, proof_available):
    return {
        "id": row.id, "revision": row.revision, "result": row.result, "decided_on": row.decided_on,
        "policy_version_id": row.policy_version_id, "amount": format(row.amount, ".2f") if row.amount is not None else None,
        "note": row.note, "change_reason": row.change_reason, "proof_id": row.proof_id,
        "proof_available": proof_available, "evaluation_allowed": bool(row.consented_at and not row.consent_withdrawn_at),
        "evaluation_reviewed": bool(proof_available and row.eval_reviewed_at and not row.consent_withdrawn_at),
    }


def _available(db, application, row):
    doc = outcomes.proof_for(db, application, row.proof_id)
    return bool(doc and doc.checksum_sha256 == row.proof_sha256)


@router.get(ROOT)
def read(application_id: UUID, principal: Principal = Depends(customer), db: Session = Depends(get_db)):
    application = _application(db, principal, application_id)
    enabled = has_flag(db, principal.tenant_id, outcomes.FLAG)
    current = outcomes.current(db, application)
    if not enabled and not current:
        raise HTTPException(404, "申报结果尚未开放")
    opportunity = outcomes.scoped_opportunity(db, application)
    docs = db.scalars(select(Document).where(
        Document.tenant_id == application.tenant_id, Document.company_id == application.company_id, *USABLE_DOCUMENT,
    ).order_by(Document.updated_at.desc(), Document.id).limit(100)).all() if enabled else []
    history = db.scalars(select(Outcome).where(
        Outcome.tenant_id == application.tenant_id, Outcome.application_id == application.id,
        Outcome.company_id == application.company_id,
    ).order_by(Outcome.revision.desc()).limit(20)).all()
    return {
        "can_record": enabled, "policy_version_id": opportunity.policy_version_id if opportunity else None,
        "current": _out(current, proof_available=_available(db, application, current)) if current else None,
        "history": [{"revision": row.revision, "result": row.result, "decided_on": row.decided_on,
                     "change_reason": row.change_reason} for row in history],
        "documents": [{"id": doc.id, "name": doc.filename} for doc in docs],
        "confirmed_received_amount": outcomes.receipt(db, application),
    }


@router.put(ROOT)
def save(application_id: UUID, data: OutcomeInput,
         principal: Principal = Depends(customer), db: Session = Depends(get_db)):
    if not has_flag(db, principal.tenant_id, outcomes.FLAG):
        raise HTTPException(404, "申报结果尚未开放")
    outcomes.lock_candidates(db)
    application = _application(db, principal, application_id, lock=True)
    opportunity = outcomes.scoped_opportunity(db, application)
    version = opportunity.policy_version_id if opportunity else None
    if application.opportunity_id and not opportunity:
        raise HTTPException(409, "申报机会已变化，请刷新核对")
    if version != data.policy_version_id:
        raise HTTPException(409, "申报政策版本已变化，请刷新核对")
    if data.result == "pending":
        if data.decided_on or data.amount is not None or data.proof_id:
            raise HTTPException(422, "待反馈状态不填写结果日期、金额或证明")
    elif not data.decided_on or data.decided_on > today():
        raise HTTPException(422, "结果日期必填且不能晚于今天")
    if data.amount is not None and data.result != "approved":
        raise HTTPException(422, "仅获批可登记获批金额")
    proof = outcomes.proof_for(db, application, data.proof_id)
    if data.proof_id and not proof:
        raise HTTPException(404, "本企业没有该项可用证明")
    prior = outcomes.current(db, application)
    fields = {"result": data.result, "decided_on": data.decided_on, "amount": Decimal(data.amount) if data.amount is not None else None,
              "note": data.note, "proof_id": data.proof_id, "proof_sha256": proof.checksum_sha256 if proof else None,
              "policy_version_id": version}
    if prior and data.expected_revision in (prior.revision, prior.revision - 1) and all(
        getattr(prior, key) == value for key, value in fields.items()
    ):
        return _out(prior, proof_available=bool(proof))
    previous_version = prior.revision if prior else 0
    if data.expected_revision != previous_version:
        raise HTTPException(409, "结果已有新版本，请刷新后更正")
    if prior and not data.change_reason:
        raise HTTPException(422, "请填写更正原因")
    row = Outcome(tenant_id=application.tenant_id, company_id=application.company_id, application_id=application.id,
                  revision=previous_version + 1, recorded_by=principal.user.id, change_reason=data.change_reason, **fields)
    db.add(row)
    db.flush()
    if prior and prior.consented_at and not prior.consent_withdrawn_at:
        outcomes.invalidate_candidates(db)
    _audit(db, principal, "corrected" if prior else "recorded", row.id, revision=row.revision)
    db.commit()
    return _out(row, proof_available=bool(proof))


@router.put(ROOT + "/evaluation-consent")
def evaluation_consent(application_id: UUID, data: ConsentInput,
                       principal: Principal = Depends(customer), db: Session = Depends(get_db)):
    outcomes.lock_candidates(db)
    application = _application(db, principal, application_id, lock=True)
    row = outcomes.current(db, application)
    if not row or row.revision != data.revision:
        raise HTTPException(409, "当前结果版本已变化")
    active = bool(row.consented_at and not row.consent_withdrawn_at)
    if data.allowed:
        if (not has_flag(db, principal.tenant_id, outcomes.FLAG) or row.result == "pending"
                or not row.policy_version_id or not _available(db, application, row)):
            raise HTTPException(409, "需有当前可核验的结果和证明才能授权评测")
        if not active:
            row.consented_at = datetime.now(UTC)
            row.consent_withdrawn_at, row.consented_by = None, principal.user.id
            row.eval_reviewed_at = row.eval_reviewed_by = row.eval_basis_sha256 = None
            _audit(db, principal, "evaluation_consented", row.id, revision=row.revision)
    elif active:
        row.consent_withdrawn_at = datetime.now(UTC)
        outcomes.invalidate_candidates(db)
        _audit(db, principal, "evaluation_withdrawn", row.id, revision=row.revision)
    db.commit()
    return _out(row, proof_available=_available(db, application, row))


@router.post(ADMIN + "/{outcome_id}/review")
def review(outcome_id: UUID, data: ReviewInput,
           principal: Principal = Depends(platform), db: Session = Depends(get_db)):
    outcomes.lock_candidates(db)
    record = db.execute(outcomes.evaluation_rows(db, outcome_id)).one_or_none()
    if not record or not outcomes.basis_digest(record):
        raise HTTPException(409, "结果未授权，或证明、公开政策版本与历史判断未通过确证")
    row = record[0]
    basis = outcomes.basis_digest(record)
    if row.eval_basis_sha256 != basis or not row.eval_reviewed_by:
        if row.eval_basis_sha256:
            outcomes.invalidate_candidates(db)
        row.eval_reviewed_at, row.eval_reviewed_by = datetime.now(UTC), principal.user.id
        row.eval_basis_sha256 = basis
        _audit(db, principal, "evaluation_reviewed", row.id, revision=row.revision)
        db.commit()
    return {"status": "reviewed"}


@router.post(ADMIN + "/rebuild")
def rebuild(principal: Principal = Depends(platform), db: Session = Depends(get_db)):
    outcomes.lock_candidates(db)
    result = outcomes.rebuild_candidate(db)
    _audit(db, principal, "candidate_rebuilt", "aggregate", status=result["status"], version=result["version"])
    db.commit()
    return result
