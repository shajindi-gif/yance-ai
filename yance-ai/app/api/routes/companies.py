from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Company, CompanyProfileVersion, Task, UserRole
from app.schemas.schemas import (
    CompanyCreate,
    CompanyOut,
    CompanyProfileData,
    CompanyProfileOut,
    CompanyProfileVersionOut,
)
from app.services.analytics.events import record_event
from app.services.billing.usage import QuotaExceeded, ensure_capacity
from app.services.company_profiles import (
    create_company_profile,
    get_or_create_company_profile,
    profile_completeness,
    publish_company_profile,
)
from app.services.enterprise.flags import effective_flags
from app.services.funding.pipeline import on_profile_published
from app.services.ip_register import register as ip_register
from app.services.qualifications import evidence
from app.services.qualifications.catalog import EXTENDED_FLAG
from app.services.qualifications.checkup import run_checkup

router = APIRouter(prefix="/companies", tags=["company"])


@router.get("", response_model=list[CompanyOut])
def list_companies(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> list[Company]:
    return list(db.scalars(select(Company).where(Company.tenant_id == principal.tenant_id)).all())


@router.post("", response_model=CompanyOut, status_code=201)
def create_company(
    payload: CompanyCreate,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> Company:
    try:
        ensure_capacity(db, tenant_id=principal.tenant_id, meter="companies")
    except QuotaExceeded as exc:
        raise HTTPException(status_code=429, detail=exc.detail()) from exc
    company = Company(tenant_id=principal.tenant_id, **payload.model_dump())
    db.add(company)
    db.flush()
    create_company_profile(db, company)
    record_event(
        db,
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        name="company_created",
        event_key=f"company_created:{company.id}",
        properties={"company_id": str(company.id)},
    )
    db.commit()
    db.refresh(company)
    return company


def _tenant_company(db: Session, company_id: UUID, tenant_id: UUID) -> Company:
    company = db.scalar(
        select(Company).where(Company.id == company_id, Company.tenant_id == tenant_id)
    )
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    return company


@router.get("/{company_id}", response_model=CompanyOut)
def get_company(
    company_id: UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> Company:
    return _tenant_company(db, company_id, principal.tenant_id)


@router.put("/{company_id}", response_model=CompanyOut)
def update_company(
    company_id: UUID,
    payload: CompanyCreate,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> Company:
    company = _tenant_company(db, company_id, principal.tenant_id)
    for key, value in payload.model_dump().items():
        setattr(company, key, value)
    db.commit()
    db.refresh(company)
    return company


@router.get("/{company_id}/profile", response_model=CompanyProfileOut)
def get_company_profile(
    company_id: UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    company = _tenant_company(db, company_id, principal.tenant_id)
    profile = get_or_create_company_profile(db, company)
    db.commit()
    db.refresh(profile)
    return profile


@router.get("/{company_id}/qualification-checkup")
def get_qualification_checkup(
    company_id: UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> dict:
    """Free self-check against verbatim policy text; never an eligibility decision."""
    flags = effective_flags(db, principal.tenant_id)
    if not flags.get("qualification_checkup", False):
        raise HTTPException(status_code=404, detail="Not found")
    company = _tenant_company(db, company_id, principal.tenant_id)
    profile = get_or_create_company_profile(db, company)
    db.commit()
    expanded = flags.get(EXTENDED_FLAG, False)
    result = run_checkup(db, tenant_id=principal.tenant_id, profile=profile.draft_json or {}, expanded=expanded)
    if flags.get(ip_register.FLAG, False):
        ip_register.apply_readiness(db, company, result)
    if expanded:
        result["can_create_evidence_tasks"] = principal.role in {UserRole.owner, UserRole.admin, UserRole.member}
        result["readiness_enabled"] = True
        for item in result["qualifications"]:
            counts = item["counts"]
            item["readiness"] = {
                "met": counts.get("met", 0),
                "assessable": counts.get("met", 0) + counts.get("gap", 0),
                "missing_info": counts.get("missing_info", 0),
                "needs_review": counts.get("needs_review", 0),
                "source_unverified": counts.get("source_unverified", 0),
            }
    if evidence.enabled(flags):
        result["evidence_library_enabled"] = True
        statuses = evidence.summaries(db, company)
        for qualification in result["qualifications"]:
            for criterion in qualification["criteria"]:
                criterion["evidence_status"] = statuses.get((qualification["key"], criterion["key"]), "missing")
    record_event(
        db,
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        name="qualification_checkup_viewed",
        properties={"company_id": str(company.id)},
    )
    db.commit()
    return {"company_id": str(company.id), "profile_status": profile.status, **result}


@router.get("/{company_id}/annual-roadmap")
def get_annual_roadmap(
    company_id: UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> dict:
    """Next 12 months of dates already on record for this company, each labelled with its source."""
    from app.services.qualifications.roadmap import build_roadmap

    flags = effective_flags(db, principal.tenant_id)
    if not flags.get("qualification_checkup", False):
        raise HTTPException(status_code=404, detail="Not found")
    company = _tenant_company(db, company_id, principal.tenant_id)
    profile = get_or_create_company_profile(db, company)
    db.commit()
    return {"company_id": str(company.id), **build_roadmap(
        db, company=company, profile=profile.draft_json or {}, expanded=flags.get(EXTENDED_FLAG, False),
    )}


class QualificationTaskRequest(BaseModel):
    qualification_key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    criterion_key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")


@router.post("/{company_id}/qualification-evidence-tasks")
def create_qualification_task(
    company_id: UUID,
    payload: QualificationTaskRequest,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> dict:
    flags = effective_flags(db, principal.tenant_id)
    if not flags.get("qualification_checkup") or not flags.get(EXTENDED_FLAG):
        raise HTTPException(404, "资质准备度尚未开放")
    # The lock serializes task creation for the same company.
    company = db.scalar(select(Company).where(
        Company.id == company_id, Company.tenant_id == principal.tenant_id,
    ).with_for_update())
    if company is None:
        raise HTTPException(404, "企业不存在")
    profile = get_or_create_company_profile(db, company)
    result = run_checkup(db, tenant_id=principal.tenant_id, profile=profile.draft_json or {}, expanded=True)
    if flags.get(ip_register.FLAG, False):
        ip_register.apply_readiness(db, company, result)
    qualification = next((item for item in result["qualifications"] if item["key"] == payload.qualification_key), None)
    criterion = next((item for item in qualification["criteria"] if item["key"] == payload.criterion_key), None) if qualification else None
    if not criterion:
        raise HTTPException(404, "资质条件不存在")
    if criterion["status"] not in {"gap", "missing_info"} or not criterion["source"]:
        raise HTTPException(409, "当前条件没有可转为补证任务的缺口")
    task = db.scalar(select(Task).where(
        Task.company_id == company.id, Task.tenant_id == principal.tenant_id,
        Task.task_type == "qualification_evidence", Task.status == "pending_evidence",
        Task.input_data["qualification_key"].as_string() == payload.qualification_key,
        Task.input_data["criterion_key"].as_string() == payload.criterion_key,
    ).order_by(Task.created_at).limit(1))
    if not task:
        task = Task(
            tenant_id=principal.tenant_id, user_id=principal.user.id, company_id=company.id,
            title=f"补充证明 · {qualification['name']} · {criterion['name']}",
            description=criterion["reason"], status="pending_evidence", task_type="qualification_evidence",
            current_stage="待企业补充证明", payment_status="not_required",
            input_data={
                "qualification_key": payload.qualification_key, "criterion_key": payload.criterion_key,
                "policy_version_id": qualification["policy"]["version_id"], "source": criterion["source"],
                "due_on": None,
            },
        )
        db.add(task)
        db.flush()
    response = {"task_id": str(task.id), "status": task.status}
    db.commit()
    return response


@router.put("/{company_id}/profile", response_model=CompanyProfileOut)
def update_company_profile(
    company_id: UUID,
    payload: CompanyProfileData,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
):
    company = _tenant_company(db, company_id, principal.tenant_id)
    profile = get_or_create_company_profile(db, company)
    draft = payload.model_dump(mode="json")
    profile.draft_json = draft
    profile.completeness_score = profile_completeness(draft)
    profile.status = "draft"
    company.industry = payload.industry
    company.province = payload.province
    company.city = payload.city
    db.commit()
    db.refresh(profile)
    return profile


@router.post(
    "/{company_id}/profile/publish", response_model=CompanyProfileVersionOut, status_code=201
)
def publish_profile(
    company_id: UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
):
    company = _tenant_company(db, company_id, principal.tenant_id)
    profile = get_or_create_company_profile(db, company)
    version = publish_company_profile(db, profile, created_by=principal.user.id)
    on_profile_published(db, company, version, principal.user.id)
    if version.completeness_score == 100:
        record_event(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user.id,
            name="company_profile_completed",
            event_key=f"company_profile_completed:{version.id}",
            properties={
                "company_id": str(company.id),
                "profile_version_id": str(version.id),
            },
        )
    db.commit()
    db.refresh(version)
    return version


@router.get("/{company_id}/profile/versions", response_model=list[CompanyProfileVersionOut])
def list_profile_versions(
    company_id: UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    _tenant_company(db, company_id, principal.tenant_id)
    return list(
        db.scalars(
            select(CompanyProfileVersion)
            .where(
                CompanyProfileVersion.company_id == company_id,
                CompanyProfileVersion.tenant_id == principal.tenant_id,
            )
            .order_by(CompanyProfileVersion.version.desc())
        ).all()
    )


@router.delete("/{company_id}", status_code=204)
def delete_company(
    company_id: UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin)),
    db: Session = Depends(get_db),
) -> None:
    company = db.scalar(
        select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id)
    )
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    db.delete(company)
    db.commit()
