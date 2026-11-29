"""One-year calendar for a company, built only from dates already on record.

Sources, labelled on every item:
- internal: application due dates and milestones the tenant entered
- official: deadlines stored on policies matched to the company
- estimated: qualification expiry = certification date + validity years
- suggested: a fixed lead time before an estimated expiry, clearly marked as advice

No "usual application season" dates are invented.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import Application, Company, Milestone, Opportunity, Policy
from app.services.policies.visibility import visible_policy_clause
from app.services.qualifications.catalog import QUALIFICATIONS
from app.services.qualifications.checkup import _date, add_years

HORIZON_DAYS = 365
RENEWAL_LEAD_DAYS = 180
CLOSED_APPLICATION = ("submitted", "completed", "cancelled")
INACTIVE_OPPORTUNITY = ("dismissed", "expired")
_KIND_ORDER = {"application_due": 0, "milestone": 1, "policy_deadline": 2, "renewal_prep": 3, "qualification_expiry": 4}


def _day(value: datetime) -> date:
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).date()


def build_roadmap(db: Session, *, company: Company, profile: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    today = today or datetime.now(UTC).date()
    end = today + timedelta(days=HORIZON_DAYS)
    start_dt = datetime.combine(today, time.min, tzinfo=UTC)
    end_dt = datetime.combine(end, time.max, tzinfo=UTC)
    items: list[dict[str, Any]] = []

    def add(on: date, kind: str, source: str, title: str, detail: str, entity_type=None, entity_id=None):
        if today <= on <= end:
            items.append({"date": on.isoformat(), "kind": kind, "source": source, "title": title, "detail": detail,
                          "entity_type": entity_type, "entity_id": str(entity_id) if entity_id else None})

    applications = db.scalars(
        select(Application).where(
            Application.tenant_id == company.tenant_id,
            Application.company_id == company.id,
            Application.status.notin_(CLOSED_APPLICATION),
        )
    ).all()
    for application in applications:
        if application.due_at and start_dt <= application.due_at <= end_dt:
            add(_day(application.due_at), "application_due", "internal", f"申报「{application.title}」截止",
                "本企业在申报任务里填写的截止时间。", "application", application.id)
    if applications:
        milestones = db.scalars(
            select(Milestone).where(
                Milestone.tenant_id == company.tenant_id,
                Milestone.application_id.in_([a.id for a in applications]),
                Milestone.status != "done",
                Milestone.due_at.is_not(None),
                Milestone.due_at.between(start_dt, end_dt),
            )
        ).all()
        for milestone in milestones:
            add(_day(milestone.due_at), "milestone", "internal", f"里程碑「{milestone.title}」",
                "申报任务中的计划完成时间。", "milestone", milestone.id)

    rows = db.execute(
        select(Opportunity, Policy)
        .join(Policy, Policy.id == Opportunity.policy_id)
        .where(
            Opportunity.tenant_id == company.tenant_id,
            Opportunity.company_id == company.id,
            Opportunity.status.notin_(INACTIVE_OPPORTUNITY),
            visible_policy_clause(company.tenant_id),
            Policy.deadline.is_not(None),
            Policy.deadline.between(start_dt, end_dt),
        )
        .order_by(Opportunity.created_at.desc())
    ).all()
    seen: set = set()
    for opportunity, policy in rows:
        if policy.id in seen:
            continue
        seen.add(policy.id)
        add(_day(policy.deadline), "policy_deadline", "official", f"「{policy.title}」申报截止",
            "政策库中记录的官方截止日期，以发布部门通知为准。", "opportunity", opportunity.id)

    for qualification in QUALIFICATIONS:
        if not qualification.certified_field or not qualification.validity_years:
            continue
        certified = _date(profile.get(qualification.certified_field))
        if certified is None:
            continue
        expiry = add_years(certified, qualification.validity_years)
        add(expiry - timedelta(days=RENEWAL_LEAD_DAYS), "renewal_prep", "suggested",
            f"建议开始准备{qualification.name}重新认定",
            f"距预计到期约 {RENEWAL_LEAD_DAYS} 天。这是建议的准备时间，不是官方申报窗口；请关注当年申报通知。")
        add(expiry, "qualification_expiry", "estimated", f"{qualification.name}资格预计到期",
            f"按认定日期 {certified.isoformat()} 加 {qualification.validity_years} 年估算，以证书载明的有效期为准。")

    items.sort(key=lambda item: (item["date"], _KIND_ORDER[item["kind"]]))
    return {"generated_on": today.isoformat(), "horizon_end": end.isoformat(), "items": items}
