"""Company-specific funding pipeline, separate from policy ceilings."""

import hashlib
import math
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import (
    Application,
    Company,
    CompanyProfile,
    CompanyProfileVersion,
    Document,
    FundingPipelineItem,
    Opportunity,
    Policy,
    PolicyVersion,
    UserRole,
)
from app.services.enterprise.audit import record_audit
from app.services.enterprise.flags import effective_flags
from app.services.funding import benefit_triggers
from app.services.funding.amounts import parse_support_amount
from app.services.policies.eligibility import exact_quote_span
from app.services.policies.visibility import visible_policy_clause
from app.services.qualifications.checkup import CHINA_TIME, policy_day
from app.services.qualifications.evidence import USABLE_DOCUMENT

FLAG = "funding_pipeline"
WRITE = (UserRole.owner, UserRole.admin, UserRole.member)
REVIEW = {UserRole.owner, UserRole.admin}
ITEM = FundingPipelineItem
STAGES = ("discovered", "preparing", "submitted", "approved", "rejected", "received")
NEXT_STAGE = {
    "discovered": ("preparing",), "preparing": ("submitted",), "submitted": ("approved", "rejected"),
    "approved": ("received", "approved"), "rejected": (), "received": ("received", "approved"),
}
FUNDING = {"approved", "received"}
MONEY_CLAUSE = re.compile(
    r"(?:(?:最高|不超过|上限为|最低|不低于|补贴|补助|奖励)\s*)?\d+(?:\.\d+)?\s*[亿万]元?"
    r"(?:\s*[-—~～至到]\s*\d+(?:\.\d+)?\s*[亿万]元?)?"
)


def today() -> date:
    return datetime.now(CHINA_TIME).date()


def money(value):
    return f"{value:.2f}" if value is not None else None


def policy_amount(policy: Policy, version: PolicyVersion) -> tuple:
    text = (policy.support_amount or "").strip()
    if not text or not exact_quote_span(version.content or "", text):
        return None, None, None
    if not MONEY_CLAUSE.fullmatch(text):
        return text, None, None
    parsed = parse_support_amount(text)

    def in_yuan(value):
        if value is not None and math.isfinite(value) and 0 <= value < 10**10:
            return (Decimal(str(value)) * 10000).quantize(Decimal("0.01"))
        return None

    low, high = in_yuan(parsed.amount_min), in_yuan(parsed.amount_max)
    return text, low if low is not None and low < 10**14 else None, high if high is not None and high < 10**14 else None


def item_query(company: Company):
    return select(ITEM).where(ITEM.company_id == company.id, ITEM.tenant_id == company.tenant_id)


def opportunity_query(company: Company):
    return select(Opportunity).where(
        Opportunity.tenant_id == company.tenant_id, Opportunity.company_id == company.id,
    )


def application_query(company: Company):
    return select(Application).where(
        Application.tenant_id == company.tenant_id, Application.company_id == company.id,
    )


def get_item(db: Session, company: Company, item_id: UUID):
    row = db.scalar(item_query(company).where(ITEM.id == item_id))
    if row is None:
        raise HTTPException(404, "资金事项不存在")
    return row


def audit(db: Session, row: FundingPipelineItem, actor: UUID, action: str, **details):
    record_audit(db, tenant_id=row.tenant_id, actor_user_id=actor, action=f"funding_pipeline.{action}",
                 resource_type="funding_pipeline_item", resource_id=str(row.id),
                 details={"company_id": str(row.company_id), **details})


def _policy_snapshot(db: Session, company: Company, opportunity: Opportunity):
    result = db.execute(select(Policy, PolicyVersion).join(PolicyVersion, Policy.id == PolicyVersion.policy_id).where(
        Policy.id == opportunity.policy_id, PolicyVersion.id == opportunity.policy_version_id,
        visible_policy_clause(company.tenant_id),
        PolicyVersion.tenant_id.is_not_distinct_from(Policy.tenant_id),
        Policy.status.in_(benefit_triggers.ACTIVE), PolicyVersion.status.in_(benefit_triggers.ACTIVE),
    )).one_or_none()
    if not result:
        raise HTTPException(409, "该机会缺少可用的固定政策版本")
    policy, version = result
    if hashlib.sha256((version.content or "").encode()).hexdigest() != version.content_sha256:
        raise HTTPException(409, "政策原文校验失败")
    return policy, version


def _register(db: Session, company: Company, policy: Policy, version: PolicyVersion, *, actor: UUID,
              opportunity_id=None, trigger=None, deadline=None):
    existing = db.scalar(item_query(company).where(ITEM.policy_version_id == version.id))
    if existing:
        if opportunity_id and not existing.opportunity_id:
            existing.opportunity_id = opportunity_id
            audit(db, existing, actor, "opportunity_linked")
        return existing, False
    text, low, high = policy_amount(policy, version)
    source_url = version.source_url or policy.source_url
    try:
        if not source_url or urlsplit(source_url).scheme not in {"https", "http"}:
            source_url = None
    except ValueError:
        source_url = None
    effective = version.effective_date or policy.effective_at
    expiry = version.expiry_date or policy.expires_at
    evidence = {"title": version.title, "url": source_url, "sha256": version.content_sha256,
                "version": version.version, "anchor": trigger.anchor if trigger else None,
                "effective_on": policy_day(effective).isoformat() if effective else None,
                "expires_on": policy_day(expiry).isoformat() if expiry else None}
    item = ITEM(
        tenant_id=company.tenant_id, company_id=company.id, policy_id=policy.id, policy_version_id=version.id,
        opportunity_id=opportunity_id, origin="qualification" if trigger else "opportunity", trigger_key=trigger.key if trigger else None,
        evidence_json=evidence, amount_text=text, amount_min=low, amount_max=high, deadline=deadline,
        stage="discovered", stage_dates={"discovered": today().isoformat()},
    )
    db.add(item)
    db.flush()
    audit(db, item, actor, "discovered", origin=item.origin)
    return item, True


def create_from_opportunity(db: Session, company: Company, opportunity_id: UUID, actor: UUID):
    opportunity = db.scalar(opportunity_query(company).where(Opportunity.id == opportunity_id))
    if not opportunity:
        raise HTTPException(404, "该企业没有对应的政策机会")
    policy, version = _policy_snapshot(db, company, opportunity)
    deadline = version.application_deadline or policy.deadline
    if version.application_deadline and policy.deadline and version.application_deadline != policy.deadline:
        deadline = None
    return _register(db, company, policy, version, actor=actor, opportunity_id=opportunity.id, deadline=deadline)[0]


def published_profile(db: Session, company: Company):
    return db.scalar(select(CompanyProfileVersion).join(
        CompanyProfile, (CompanyProfile.id == CompanyProfileVersion.profile_id)
        & (CompanyProfile.published_version == CompanyProfileVersion.version)
        & (CompanyProfile.tenant_id == CompanyProfileVersion.tenant_id)
        & (CompanyProfile.company_id == CompanyProfileVersion.company_id),
    ).where(CompanyProfileVersion.tenant_id == company.tenant_id, CompanyProfileVersion.company_id == company.id))


def discover(db: Session, company: Company, profile: CompanyProfileVersion | None, actor: UUID) -> dict:
    rules = benefit_triggers.TRIGGERS
    if not rules:
        return {"created": 0, "configured": False, "blocked": {}}
    if not profile:
        return {"created": 0, "configured": True, "blocked": {"profile_unpublished": len(rules)}}
    blocked: dict[str, int] = {}
    created = 0
    now = datetime.now(UTC)
    for rule in rules:
        match, reason = benefit_triggers.match_trigger(db, company=company, profile=profile, rule=rule, now=now)
        if match is None:
            blocked[reason] = blocked.get(reason, 0) + 1
            continue
        policy, version, deadline = match
        if hashlib.sha256((version.content or "").encode()).hexdigest() != version.content_sha256:
            blocked["integrity_failed"] = blocked.get("integrity_failed", 0) + 1
            continue
        _, added = _register(db, company, policy, version, actor=actor, trigger=rule, deadline=deadline)
        created += added
    return {"created": created, "configured": True, "blocked": blocked}


def on_profile_published(db: Session, company: Company, profile: CompanyProfileVersion, actor: UUID) -> None:
    if not benefit_triggers.TRIGGERS or not effective_flags(db, company.tenant_id).get(FLAG, False):
        return
    db.execute(select(Company.id).where(Company.id == company.id, Company.tenant_id == company.tenant_id).with_for_update())
    discover(db, company, profile, actor)


def bind_application(db: Session, company: Company, item: FundingPipelineItem, application_id: UUID, actor: UUID):
    if item.application_id == application_id:
        return
    if item.stage not in {"discovered", "preparing"}:
        raise HTTPException(409, "提交后不能更换关联申报")
    row = db.execute(application_query(company).add_columns(Opportunity).join(
        Opportunity, (Opportunity.id == Application.opportunity_id)
        & (Opportunity.tenant_id == Application.tenant_id) & (Opportunity.company_id == Application.company_id),
    ).where(Application.id == application_id, Opportunity.policy_id == item.policy_id,
            Opportunity.policy_version_id == item.policy_version_id)).one_or_none()
    if not row:
        raise HTTPException(404, "该申报不属于同一企业或政策版本")
    application, opportunity = row
    if db.scalar(item_query(company).where(ITEM.application_id == application.id, ITEM.id != item.id)):
        raise HTTPException(409, "该申报已关联资金事项")
    item.application_id = application.id
    item.opportunity_id = opportunity.id
    audit(db, item, actor, "application_linked", application_id=str(application.id))


def _proofs(db: Session, company: Company) -> dict:
    return {
        identifier: digest for identifier, digest in db.execute(select(Document.id, Document.checksum_sha256).where(
            Document.company_id == company.id, Document.tenant_id == company.tenant_id, *USABLE_DOCUMENT,
        ))
    }


def transition(db: Session, company: Company, item: FundingPipelineItem, *, stage: str, occurred_on: date,
               reference: str, amount: Decimal | None, document_id: UUID | None, actor: UUID, role: UserRole):
    if stage not in NEXT_STAGE[item.stage]:
        raise HTTPException(409, "该阶段变更不符合申报顺序")
    if (stage in FUNDING or stage == "rejected") and role not in REVIEW:
        raise HTTPException(403, "仅企业管理员可确认获批、未获批或到账")
    if stage == "submitted" and not item.application_id:
        raise HTTPException(409, "请先关联本企业申报")
    phase_before = item.stage
    prior_dates = {key: date.fromisoformat(value) for key, value in item.stage_dates.items() if key != "discovered"}
    correcting_approval = phase_before == "received" and stage == "approved"
    if (occurred_on > today()
            or any(value > occurred_on for key, value in prior_dates.items() if key != stage and not (
                correcting_approval and key == "received"
            ))
            or (correcting_approval and occurred_on > prior_dates["received"])):
        raise HTTPException(422, "登记日期必须符合申报阶段的顺序")
    proofs = _proofs(db, company) if stage in FUNDING or document_id else {}
    digest = proofs.get(document_id)
    if document_id and not digest:
        raise HTTPException(404, "本企业无可用对应凭证")
    if stage in FUNDING and not digest:
        raise HTTPException(422, "请先上传并关联对应凭证")
    if stage not in FUNDING and amount is not None:
        raise HTTPException(422, "仅获批与到账阶段可登记金额")
    if stage == "received" and (
        amount is None or (not amount and phase_before != "received")
        or item.approved_amount is None or amount > item.approved_amount
        or proofs.get(item.approved_document_id) != item.approved_digest
    ):
        raise HTTPException(409, "请核对有效的获批凭证与金额，到账累计额不得高于已获批额")
    if correcting_approval and (amount is None or amount < item.received_amount):
        raise HTTPException(409, "更正后的获批额不得低于已登记到账额")
    if digest and stage in FUNDING:
        column = ITEM.approved_digest if stage == "approved" else ITEM.received_digest
        if db.scalar(item_query(company).where(column == digest, ITEM.id != item.id).limit(1)):
            raise HTTPException(409, "该凭证已用于其他资金事项，请提供独立凭证")
    previous = {"stage": item.stage, "approved_amount": money(item.approved_amount), "received_amount": money(item.received_amount)}
    if not correcting_approval:
        item.stage = stage
    item.stage_dates = {**item.stage_dates, stage: occurred_on.isoformat()}
    if stage == "approved":
        item.approved_amount, item.approved_document_id, item.approved_digest = amount, document_id, digest
    if stage == "received":
        item.received_amount, item.received_document_id, item.received_digest = amount, document_id, digest
    audit(db, item, actor, "stage_recorded", previous=previous, stage=stage, occurred_on=occurred_on.isoformat(),
          confirmed_amount=money(amount), document_id=str(document_id) if document_id else None, reference=reference)


def board(db: Session, company: Company, role: UserRole, *, compact: bool = False) -> dict:
    items = db.scalars(item_query(company).order_by(ITEM.created_at.desc(), ITEM.id)).all()
    proofs = _proofs(db, company) if items else {}
    summaries = {stage: {"count": 0, "confirmed_amount": None} for stage in STAGES}
    approved = received = None
    options = []
    for item in items:
        summary = summaries[item.stage]
        summary["count"] += 1
        valid_approval = bool(item.approved_digest and proofs.get(item.approved_document_id) == item.approved_digest)
        valid_receipt = bool(item.received_digest and proofs.get(item.received_document_id) == item.received_digest)
        approved_amount = item.approved_amount if valid_approval else None
        received_amount = item.received_amount if valid_receipt and valid_approval else None
        if approved_amount is not None:
            approved = approved_amount if approved is None else approved + approved_amount
        if received_amount is not None:
            received = received_amount if received is None else received + received_amount
        value = approved_amount if item.stage == "approved" else received_amount if item.stage == "received" else None
        if value is not None:
            summary["confirmed_amount"] = (summary["confirmed_amount"] or Decimal(0)) + value
        if not compact:
            options.append({
                "id": str(item.id), "updated_at": item.updated_at, "stage": item.stage, "stage_dates": item.stage_dates,
                "opportunity_id": str(item.opportunity_id) if item.opportunity_id else None,
                "application_id": str(item.application_id) if item.application_id else None,
                "policy_version_id": str(item.policy_version_id),
                "source": item.evidence_json, "origin": item.origin,
                "deadline": item.deadline, "approved_amount": money(approved_amount), "received_amount": money(received_amount),
                "amount_text": item.amount_text, "amount_min": money(item.amount_min), "amount_max": money(item.amount_max),
                "approved_document_id": str(item.approved_document_id) if valid_approval else None,
                "received_document_id": str(item.received_document_id) if valid_receipt else None,
                "proof_unavailable": (item.approved_digest is not None and not valid_approval)
                or (item.received_digest is not None and not valid_receipt),
                "allowed_stages": [stage for stage in NEXT_STAGE[item.stage]
                                   if role in REVIEW or (stage not in FUNDING and stage != "rejected")] if role in WRITE else [],
            })
    for value in summaries.values():
        value["confirmed_amount"] = money(value["confirmed_amount"])
    response = {"company_id": str(company.id), "stages": summaries, "totals": {"approved": money(approved), "received": money(received)}}
    if compact:
        return response
    can_edit = role in WRITE
    response.update({"items": options, "can_edit": can_edit, "rules_configured": bool(benefit_triggers.TRIGGERS)})
    if not can_edit:
        return response
    response["opportunities"] = [
        {"id": str(row.id), "title": row.title} for row in db.scalars(opportunity_query(company).where(
            Opportunity.policy_id.is_not(None), Opportunity.policy_version_id.is_not(None),
        ).order_by(Opportunity.created_at.desc()).limit(100))
    ]
    response["applications"] = [
        {"id": str(row.id), "title": row.title, "policy_version_id": str(version)}
        for row, version in db.execute(application_query(company).add_columns(Opportunity.policy_version_id).join(
            Opportunity, (Opportunity.id == Application.opportunity_id)
            & (Opportunity.tenant_id == Application.tenant_id) & (Opportunity.company_id == Application.company_id),
        ).where(Opportunity.policy_version_id.is_not(None)).order_by(Application.created_at.desc()).limit(100))
    ]
    response["documents"] = [
        {"id": str(doc.id), "title": doc.filename} for doc in db.scalars(select(Document).where(
            Document.company_id == company.id, Document.tenant_id == company.tenant_id, *USABLE_DOCUMENT,
        ).order_by(Document.created_at.desc()).limit(100))
    ] if role in REVIEW else []
    return response
