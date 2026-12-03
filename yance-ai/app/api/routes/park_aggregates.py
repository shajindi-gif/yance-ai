"""Separate customer consent and single-publication park aggregates."""

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal
from app.core.db import get_db
from app.models.models import Company, Document
from app.models.park_aggregate import ParkAggregateConsent as Consent
from app.models.park_aggregate import ParkAggregatePilot as Pilot
from app.models.park_policy import Park
from app.services.enterprise.agency_delegation import AGENCY_READERS, GRANT_MANAGERS, has_flag
from app.services.enterprise.audit import record_audit
from app.services.funding.pipeline import published_profile
from app.services.park_registry import aggregates
from app.services.qualifications.evidence import USABLE_DOCUMENT

router = APIRouter(prefix="/park-aggregates", tags=["park-aggregates"])


class BindingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operator_tenant_id: UUID


class VerificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: UUID
    confirmed_registration: Literal[True]


class ConsentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(ge=7, le=90)
    confirmed: Literal[True]


class ReleasedAggregate(BaseModel):
    park_id: str
    park_name: str
    status: Literal["awaiting_publication", "released", "suspended"]
    bands: dict[str, str | None] | None = None
    published_at: datetime | None = None


def session(response: Response, principal: Principal = Depends(get_principal)):
    response.headers["Cache-Control"] = "no-store"
    if principal.auth_kind != "jwt":
        raise HTTPException(403, "园区统计仅支持登录账号")
    return principal


def platform(principal: Principal = Depends(session)):
    if not principal.user.is_platform_admin:
        raise HTTPException(403, "需要平台运营权限")
    return principal


def manager(principal: Principal = Depends(session)):
    if principal.role not in GRANT_MANAGERS:
        raise HTTPException(403, "仅企业负责人或管理员可管理园区授权")
    return principal


def _audit(db, principal, action, park_id, **details):
    record_audit(db, tenant_id=principal.tenant_id, actor_user_id=principal.user.id,
                 action=f"park_aggregates.{action}", resource_type="park_aggregate", resource_id=park_id,
                 details=details)


def _pilot(db, park_id, *, read=False, operator=None):
    query = select(Pilot).where(Pilot.park_id == park_id)
    if operator is not None:
        query = query.where(Pilot.operator_tenant_id == operator)
    row = db.scalar(query.with_for_update(read=read))
    if not row:
        raise HTTPException(404, "园区试点不存在或不可访问")
    return row


def _approved_park(db, park_id):
    park = db.get(Park, park_id)
    if not aggregates.valid_park(park):
        raise HTTPException(409, "园区边界和来源尚未核验")
    return park


def _customer(db, principal, company_id, park_id=None):
    company = db.scalar(select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id))
    if not company:
        raise HTTPException(404, "企业不存在或不可访问")
    query = select(Consent).where(Consent.company_id == company.id, Consent.tenant_id == principal.tenant_id)
    if park_id is not None:
        query = query.where(Consent.park_id == park_id)
    return company, db.scalar(query)


def _consent_out(consent, park, now, *, can_grant=False):
    return {
        "park_id": park.park_id, "park_name": park.name, "expires_at": consent.expires_at,
        "revoked_at": consent.revoked_at, "can_grant": can_grant,
        "status": "revoked" if consent.revoked_at else
        ("active" if consent.expires_at and consent.expires_at > now else
         "expired" if consent.expires_at else "verified"),
    }


@router.get("/context")
def context(principal: Principal = Depends(session), db: Session = Depends(get_db)):
    customer, operator = aggregates.access_options(db, principal)
    parks = db.execute(select(Park.park_id, Park.name).join(Pilot, Pilot.park_id == Park.park_id).where(
        Pilot.operator_tenant_id == principal.tenant_id,
    )).all() if operator else []
    return {"can_manage": customer, "parks": [{"id": row.park_id, "name": row.name} for row in parks]}


@router.post("/admin/{park_id}/bind", status_code=201)
def bind(park_id: str, data: BindingInput, principal: Principal = Depends(platform), db: Session = Depends(get_db)):
    _approved_park(db, park_id)
    if not has_flag(db, data.operator_tenant_id, aggregates.OPERATOR_FLAG):
        raise HTTPException(409, "需先核验并开启园区运营账号")
    if db.scalar(select(Pilot.park_id).where(or_(
        Pilot.park_id == park_id, Pilot.operator_tenant_id == data.operator_tenant_id,
    )).limit(1)):
        raise HTTPException(409, "园区或运营账号已绑定")
    db.add(Pilot(park_id=park_id, operator_tenant_id=data.operator_tenant_id))
    _audit(db, principal, "bound", park_id)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "园区或运营账号已绑定") from exc
    return {"park_id": park_id}


@router.post("/admin/{park_id}/verify/{company_id}", status_code=201)
def verify(park_id: str, company_id: UUID, data: VerificationInput,
           principal: Principal = Depends(platform), db: Session = Depends(get_db)):
    pilot = _pilot(db, park_id)
    park = _approved_park(db, park_id)
    if pilot.published_at:
        raise HTTPException(409, "本期发布已固定，无法增补企业")
    company = db.get(Company, company_id)
    if not company or company.tenant_id == pilot.operator_tenant_id or not has_flag(
        db, company.tenant_id, aggregates.CLIENT_FLAG,
    ):
        raise HTTPException(404, "企业未开通园区试点")
    identity = aggregates.entity_key(company)
    if not identity or not aggregates.profile_matches(park, published_profile(db, company)):
        raise HTTPException(409, "需核验企业信用代码与已发布属地")
    doc = db.scalar(select(Document).where(
        Document.id == data.document_id, Document.company_id == company.id,
        Document.tenant_id == company.tenant_id, *USABLE_DOCUMENT,
    ))
    if not doc:
        raise HTTPException(404, "该企业无可用的归属证明")
    db.add(Consent(
        park_id=park_id, tenant_id=company.tenant_id, company_id=company.id, entity_key=identity,
        document_id=doc.id, document_sha256=doc.checksum_sha256, boundary_sha256=aggregates.boundary_hash(park),
        verified_by=principal.user.id,
    ))
    _audit(db, principal, "affiliation_verified", park_id, company_id=str(company.id))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "该企业或主体已参加一个园区试点") from exc
    return {"park_id": park_id, "status": "verified"}


@router.get("/customer/{company_id}")
def customer(company_id: UUID, principal: Principal = Depends(manager), db: Session = Depends(get_db)):
    company, row = _customer(db, principal, company_id)
    if not row:
        return {"consent": None}
    park = db.get(Park, row.park_id)
    pilot = db.get(Pilot, row.park_id)
    can_grant = (not pilot.published_at and not row.granted_at and aggregates.valid_park(park)
                 and has_flag(db, principal.tenant_id, aggregates.CLIENT_FLAG)
                 and has_flag(db, pilot.operator_tenant_id, aggregates.OPERATOR_FLAG)
                 and aggregates.verified_affiliation(db, park, company, row) is not None)
    return {"consent": _consent_out(row, park, datetime.now(UTC), can_grant=can_grant)}


@router.post("/customer/{company_id}/{park_id}/grant")
def grant(company_id: UUID, park_id: str, data: ConsentInput, principal: Principal = Depends(manager), db: Session = Depends(get_db)):
    pilot = _pilot(db, park_id)
    park = _approved_park(db, park_id)
    company, row = _customer(db, principal, company_id, park_id)
    if (not row or not has_flag(db, principal.tenant_id, aggregates.CLIENT_FLAG)
            or not has_flag(db, pilot.operator_tenant_id, aggregates.OPERATOR_FLAG)):
        raise HTTPException(404, "未找到可授权的归属记录")
    now = datetime.now(UTC)
    if pilot.published_at or row.revoked_at or (row.granted_at and row.expires_at <= now):
        raise HTTPException(409, "本期授权已固定、到期或撤回")
    if not aggregates.verified_affiliation(db, park, company, row):
        raise HTTPException(409, "归属凭证或已发布属地已变化")
    if row.granted_at is None:
        row.granted_at, row.granted_by = now, principal.user.id
        row.expires_at = now + timedelta(days=data.days)
        _audit(db, principal, "consented", park_id, company_id=str(company.id), scope=aggregates.SCOPE)
        db.commit()
    return _consent_out(row, park, now)


@router.post("/customer/{company_id}/{park_id}/revoke")
def revoke(company_id: UUID, park_id: str, principal: Principal = Depends(manager), db: Session = Depends(get_db)):
    _pilot(db, park_id)
    company, row = _customer(db, principal, company_id, park_id)
    if not row or not row.granted_at:
        raise HTTPException(404, "授权记录不存在")
    now = datetime.now(UTC)
    if not row.revoked_at:
        row.revoked_at = now
        _audit(db, principal, "revoked", park_id, company_id=str(company.id))
        db.commit()
    return _consent_out(row, db.get(Park, park_id), now)


@router.post("/admin/{park_id}/publish")
def publish(park_id: str, principal: Principal = Depends(platform), db: Session = Depends(get_db)):
    pilot = _pilot(db, park_id)
    park = _approved_park(db, park_id)
    if pilot.published_at or not has_flag(db, pilot.operator_tenant_id, aggregates.OPERATOR_FLAG):
        raise HTTPException(409, "园区未开通或本期已经发布")
    now = datetime.now(UTC)
    state = aggregates.cohort(db, park, now)
    if not state or state["total"] < 2 * aggregates.MIN_CELL or not any(state["bands"].values()):
        raise HTTPException(409, "样本无法安全展示")
    pilot.basis_sha256, pilot.publication_json = state["digest"], state["bands"]
    pilot.published_at = now
    _audit(db, principal, "published", park_id)
    db.commit()
    return {"park_id": park_id, "status": "released"}


@router.get("/operator/{park_id}", response_model=ReleasedAggregate)
def operator(park_id: str, principal: Principal = Depends(session), db: Session = Depends(get_db)):
    if principal.role not in AGENCY_READERS or not has_flag(db, principal.tenant_id, aggregates.OPERATOR_FLAG):
        raise HTTPException(404, "未开放园区看板")
    pilot = _pilot(db, park_id, read=True, operator=principal.tenant_id)
    park = db.get(Park, park_id)
    state = "awaiting_publication"
    bands = None
    if pilot.published_at:
        current = aggregates.cohort(db, park, datetime.now(UTC)) if aggregates.valid_park(park) else None
        if current and current["digest"] == pilot.basis_sha256:
            state, bands = "released", pilot.publication_json
        else:
            state = "suspended"
    _audit(db, principal, "read", park_id, status=state)
    db.commit()
    return {"park_id": park_id, "park_name": park.name, "status": state,
            "bands": bands, "published_at": pilot.published_at if state == "released" else None}
