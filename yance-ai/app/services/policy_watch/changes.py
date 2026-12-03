"""Policy change watch: tell a company when a policy behind its opportunity has a newer version.

Only versions whose stored text matches its recorded hash are compared, and the
comparison is a plain sentence diff of the two stored texts - nothing is
summarised or inferred. Alerts go to tenants with the `qualification_tracking`
flag (the paid tracking bundle); the diff endpoint is available to every tenant.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import Company, Opportunity, Policy, PolicyVersion
from app.services.billing.plan_features import tracking_company_scopes
from app.services.notifications.deadlines import add_notification
from app.services.qualifications.reminders import tracking_policy

LIVE_STATUSES = ("published", "collected")
INACTIVE_OPPORTUNITY = ("dismissed", "expired")
MAX_ITEMS = 20
WATCHED_FIELDS = (
    ("application_deadline", "申报截止"),
    ("effective_date", "生效日期"),
    ("expiry_date", "有效期至"),
)
_SENTENCE = re.compile(r"[^。；;！？!?\n]+[。；;！？!?]?")


def _sentences(text: str | None) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(text or "") if s.strip()]


def _day(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value.astimezone(ZoneInfo("Asia/Shanghai")) if value.tzinfo else value).date().isoformat()


def is_intact(version: PolicyVersion) -> bool:
    return hashlib.sha256((version.content or "").encode()).hexdigest() == version.content_sha256


def diff_versions(old: PolicyVersion, new: PolicyVersion) -> dict[str, Any]:
    before, after = _sentences(old.content), _sentences(new.content)
    added: list[str] = []
    removed: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=before, b=after, autojunk=False).get_opcodes():
        if tag in ("replace", "delete"):
            removed.extend(before[i1:i2])
        if tag in ("replace", "insert"):
            added.extend(after[j1:j2])
    fields = []
    for name, label in WATCHED_FIELDS:
        was, now = _day(getattr(old, name)), _day(getattr(new, name))
        if was != now:
            fields.append({"field": name, "label": label, "old": was, "new": now})
    return {
        "added": added[:MAX_ITEMS],
        "removed": removed[:MAX_ITEMS],
        "fields": fields,
        "truncated": len(added) > MAX_ITEMS or len(removed) > MAX_ITEMS,
    }


def latest_intact_version(db: Session, policy_id: UUID) -> PolicyVersion | None:
    versions = db.scalars(
        select(PolicyVersion)
        .where(PolicyVersion.policy_id == policy_id, PolicyVersion.status.in_(LIVE_STATUSES))
        .order_by(PolicyVersion.version.desc())
    )
    return next((v for v in versions if is_intact(v)), None)


def opportunity_change(db: Session, opportunity: Opportunity) -> dict[str, Any] | None:
    """Diff between the version the opportunity was matched on and the latest intact one.

    None when the opportunity has no traceable policy version or the policy is not
    visible to the opportunity's tenant.
    """
    if not opportunity.policy_id or not opportunity.policy_version_id:
        return None
    policy = db.get(Policy, opportunity.policy_id)
    if policy is None or policy.tenant_id not in (None, opportunity.tenant_id):
        return None
    tracked = db.get(PolicyVersion, opportunity.policy_version_id)
    if tracked is None or tracked.policy_id != policy.id:
        return None
    latest = latest_intact_version(db, policy.id)
    changed = latest is not None and latest.version > tracked.version and is_intact(tracked)
    return {
        "policy": policy,
        "tracked": tracked,
        "latest": latest if changed else tracked,
        "changed": changed,
        "diff": diff_versions(tracked, latest) if changed else None,
    }


def scan_policy_changes(db: Session, *, now: datetime | None = None) -> int:
    default_on, overrides = tracking_policy(db)
    scopes = tracking_company_scopes(db, now or datetime.now(UTC))
    if not default_on and not any(overrides.values()) and not scopes:
        return 0
    query = (
        select(Opportunity, Company)
        .join(Company, (Company.id == Opportunity.company_id) & (Company.tenant_id == Opportunity.tenant_id))
        .where(
            Opportunity.policy_version_id.is_not(None),
            Opportunity.status.notin_(INACTIVE_OPPORTUNITY),
        )
    )
    if not default_on:
        query = query.where(Opportunity.tenant_id.in_({t for t, on in overrides.items() if on} | {t for t, _ in scopes}))
    created = 0
    for opportunity, company in db.execute(query).all():
        if not overrides.get(opportunity.tenant_id, default_on) and (
            overrides.get(opportunity.tenant_id) is False or (opportunity.tenant_id, company.id) not in scopes
        ):
            continue
        change = opportunity_change(db, opportunity)
        if not change or not change["changed"]:
            continue
        diff, latest = change["diff"], change["latest"]
        lines = [f"{f['label']}：{f['old'] or '未写明'} → {f['new'] or '未写明'}" for f in diff["fields"]]
        lines.append(
            f"与匹配时的第 {change['tracked'].version} 版相比，新增 {len(diff['added'])} 句、删除 {len(diff['removed'])} 句"
            + ("（只列出前 20 句）" if diff["truncated"] else "")
            + "。请到机会详情查看对照，以发布部门原文为准。"
        )
        if add_notification(
            db,
            tenant_id=opportunity.tenant_id,
            kind="deadline",
            severity="warning" if diff["fields"] else "info",
            title=f"「{company.name}」关注的政策「{change['policy'].title}」更新到第 {latest.version} 版",
            body="\n".join(lines),
            dedup_key=f"policy_change:{opportunity.id}:{latest.id}",
            entity_type="opportunity",
            entity_id=str(opportunity.id),
        ):
            created += 1
    if created:
        db.commit()
    return created


def serialize_change(change: dict[str, Any] | None) -> dict[str, Any]:
    if change is None:
        return {"changed": False, "tracked_version": None, "latest_version": None, "diff": None}
    latest = change["latest"]
    return {
        "changed": change["changed"],
        "tracked_version": change["tracked"].version,
        "latest_version": latest.version,
        "latest_version_id": str(latest.id),
        "latest_published_on": _day(latest.publish_date),
        "source_url": latest.source_url or change["policy"].source_url,
        "diff": change["diff"],
        "checked_at": datetime.now(UTC).isoformat(),
    }
