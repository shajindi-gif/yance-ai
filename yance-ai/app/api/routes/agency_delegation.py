"""Explicit customer-controlled agency grants; never switches login tenants."""

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal
from app.core.db import get_db
from app.models.agency import AgencyDelegation as Grant
from app.models.models import Company, Tenant
from app.services.enterprise import agency_delegation as delegation
from app.services.enterprise.audit import record_audit

router = APIRouter(prefix="/agency-delegations", tags=["agency-delegations"])


class GrantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agency_id: UUID
    recipient_name: str = Field(min_length=1, max_length=160)
    expires_at: AwareDatetime
    confirmed: Literal[True]



class AccessOut(BaseModel):
    can_grant: bool
    can_receive: bool
    can_manage: bool
    recipient_id: UUID | None


class RecipientOut(BaseModel):
    id: UUID
    name: str
    scope: Literal["readiness_project_summary"]


class GrantOut(BaseModel):
    id: UUID
    company_id: UUID
    company_name: str
    counterparty_name: str
    scope: Literal["readiness_project_summary"]
    status: Literal["active", "expired", "revoked", "paused"]
    expires_at: datetime
    revoked_at: datetime | None


class GrantPage(BaseModel):
    items: list[GrantOut]
    next_cursor: UUID | None


class SummaryOut(BaseModel):
    profile_published: bool
    profile_completeness: int | None
    project_total: int
    project_in_review: int
    project_submitted: int
    pending_requirements: int


class DetailsOut(GrantOut):
    summary: SummaryOut


class RevokeOut(BaseModel):
    id: UUID
    status: Literal["revoked"]
    revoked_at: datetime


def session(response: Response, principal: Principal = Depends(get_principal)):
    response.headers["Cache-Control"] = "no-store"
    if principal.auth_kind != "jwt":
        raise HTTPException(403, "机构授权需要登录账号")
    return principal


def manager(principal: Principal = Depends(session)):
    if principal.role not in delegation.GRANT_MANAGERS:
        raise HTTPException(403, "当前角色无法管理机构授权")
    return principal


def _reader(db, principal):
    if principal.role not in delegation.AGENCY_READERS or not delegation.has_flag(db, principal.tenant_id, delegation.RECEIVER_FLAG):
        raise HTTPException(404, "未开放机构委托访问")


def _customer_company(db, principal, company_id, *, write=False):
    query = select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id)
    company = db.scalar(query.with_for_update() if write else query)
    if not company:
        raise HTTPException(404, "企业不存在或无权访问")
    return company


def _recipient(db, principal, agency_id):
    if agency_id == principal.tenant_id or not delegation.has_flag(db, principal.tenant_id, delegation.CLIENT_FLAG):
        raise HTTPException(404, "接收机构不可用")
    agency = db.scalar(select(Tenant).where(
        Tenant.id == agency_id, Tenant.is_active.is_(True), Tenant.is_demo.is_(False),
        delegation.flag_enabled(Tenant.id, delegation.RECEIVER_FLAG),
    ))
    if not agency:
        raise HTTPException(404, "接收机构不可用，请核对授权编号")
    return agency


def _record(row, company, peer, *, status="active"):
    return {
        "id": row.id, "company_id": company.id, "company_name": company.name,
        "counterparty_name": peer.name, "scope": delegation.SCOPE, "status": status,
        "expires_at": row.expires_at, "revoked_at": row.revoked_at,
    }


def _page(query, cursor):
    if cursor:
        query = query.where(Grant.id > cursor)
    return query.order_by(Grant.id).limit(delegation.PAGE_SIZE + 1)


@router.get("/context", response_model=AccessOut)
def context(principal: Principal = Depends(session), db: Session = Depends(get_db)):
    return delegation.access_options(db, principal)

@router.get("/recipient/{agency_id}", response_model=RecipientOut)
def recipient(agency_id: UUID, principal: Principal = Depends(manager), db: Session = Depends(get_db)):
    agency = _recipient(db, principal, agency_id)
    return {"id": agency.id, "name": agency.name, "scope": delegation.SCOPE}


@router.get("/outgoing/{company_id}", response_model=GrantPage)
def outgoing(company_id: UUID, cursor: UUID | None = None,
             principal: Principal = Depends(manager), db: Session = Depends(get_db)):
    company = _customer_company(db, principal, company_id)
    now = datetime.now(UTC)
    client_enabled = delegation.has_flag(db, principal.tenant_id, delegation.CLIENT_FLAG)
    query = select(Grant, Tenant, delegation.flag_enabled(Tenant.id, delegation.RECEIVER_FLAG)).join(
        Tenant, Tenant.id == Grant.agency_tenant_id,
    ).where(Grant.company_id == company.id, Grant.tenant_id == principal.tenant_id)
    rows = db.execute(_page(query, cursor)).all()
    items = []
    for row, peer, enabled in rows[:delegation.PAGE_SIZE]:
        if row.revoked_at:
            status = "revoked"
        elif row.expires_at <= now:
            status = "expired"
        elif not (enabled and peer.is_active and not peer.is_demo and client_enabled):
            status = "paused"
        else:
            status = "active"
        items.append(_record(row, company, peer, status=status))
    return {"items": items, "next_cursor": items[-1]["id"] if len(rows) > delegation.PAGE_SIZE else None}


@router.post("/outgoing/{company_id}", response_model=GrantOut, status_code=201)
def grant(company_id: UUID, data: GrantInput, principal: Principal = Depends(manager), db: Session = Depends(get_db)):
    company = _customer_company(db, principal, company_id, write=True)
    agency = _recipient(db, principal, data.agency_id)
    now = datetime.now(UTC)
    if not now < data.expires_at <= now + timedelta(days=90):
        raise HTTPException(422, "授权期限须在未来 90 天以内")
    if data.recipient_name != agency.name:
        raise HTTPException(409, "机构名称已变化，请重新核对接收方")
    duplicate = db.scalar(select(Grant.id).where(
        Grant.tenant_id == principal.tenant_id, Grant.company_id == company.id,
        Grant.agency_tenant_id == agency.id, Grant.revoked_at.is_(None), Grant.expires_at > now,
    ).limit(1))
    if duplicate:
        raise HTTPException(409, "该机构已有有效授权，请刷新授权列表")
    row = Grant(tenant_id=principal.tenant_id, company_id=company.id,
                agency_tenant_id=agency.id, granted_by=principal.user.id, expires_at=data.expires_at)
    db.add(row)
    db.flush()
    delegation.audit_both(db, row, principal, "granted")
    db.commit()
    return _record(row, company, agency)


@router.post("/outgoing/{company_id}/{grant_id}/revoke", response_model=RevokeOut)
def revoke(company_id: UUID, grant_id: UUID,
           principal: Principal = Depends(manager), db: Session = Depends(get_db)):
    company = _customer_company(db, principal, company_id, write=True)
    row = db.scalar(select(Grant).where(
        Grant.id == grant_id, Grant.tenant_id == principal.tenant_id, Grant.company_id == company.id,
    ).with_for_update())
    if not row:
        raise HTTPException(404, "授权记录不存在")
    if not row.revoked_at:
        row.revoked_at = datetime.now(UTC)
        row.revoked_by = principal.user.id
        delegation.audit_both(db, row, principal, "revoked")
        db.commit()
    return {"id": row.id, "status": "revoked", "revoked_at": row.revoked_at}


@router.get("/incoming", response_model=GrantPage)
def incoming(cursor: UUID | None = None, principal: Principal = Depends(session), db: Session = Depends(get_db)):
    _reader(db, principal)
    rows = db.execute(_page(
        delegation.incoming_rows(principal.tenant_id, datetime.now(UTC)), cursor,
    ).with_for_update(of=Grant, read=True)).all()
    shown = [entry for entry in rows[:delegation.PAGE_SIZE] if entry[0].expires_at > datetime.now(UTC)]
    groups = {principal.tenant_id: [str(row.id) for row, _, _ in shown]}
    for row, _, _ in shown:
        groups.setdefault(row.tenant_id, []).append(str(row.id))
    for tenant, ids in sorted(groups.items()):
        record_audit(
            db, tenant_id=tenant, actor_user_id=principal.user.id if tenant == principal.tenant_id else None,
            action="agency_delegation.listed", resource_type="agency_delegation",
            details={"agency_tenant_id": str(principal.tenant_id), "grant_ids": ids},
        )
    db.commit()
    return {"items": [_record(row, company, peer) for row, company, peer in shown],
            "next_cursor": rows[delegation.PAGE_SIZE - 1][0].id if len(rows) > delegation.PAGE_SIZE else None}


@router.get("/incoming/{grant_id}", response_model=DetailsOut)
def summary(grant_id: UUID, principal: Principal = Depends(session), db: Session = Depends(get_db)):
    _reader(db, principal)
    found = db.execute(delegation.incoming_rows(principal.tenant_id, datetime.now(UTC)).where(
        Grant.id == grant_id,
    ).with_for_update(of=Grant, read=True)).one_or_none()
    if not found or found[0].expires_at <= datetime.now(UTC):
        raise HTTPException(404, "授权不存在、已撤销或已到期")
    row, company, customer = found
    result = {**_record(row, company, customer), "summary": delegation.readiness_summary(db, company)}
    delegation.audit_both(db, row, principal, "read")
    db.commit()
    return result
