"""Free qualification self-check: every judged criterion is tied to a verbatim source span.

Statuses per criterion:
- met: the company's stated figure satisfies the source-verified threshold
- gap: the stated figure does not satisfy it
- missing_info: the profile lacks the figure needed to compare
- needs_review: cannot be decided from profile data (judgement or document review)
- source_unverified: the policy or the anchor phrase was not found verbatim; nothing is judged

The result is a self-check, never an eligibility decision.
"""

from __future__ import annotations

import hashlib
import math
import re
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.models.models import Policy, PolicyVersion
from app.services.policies.eligibility import exact_quote_span
from app.services.policies.visibility import visible_policy_clause
from app.services.qualifications.catalog import (
    Criterion,
    OfficialSource,
    Qualification,
    checkup_catalog,
)

DISCLAIMER = "这是根据企业自填信息做的初步自查，不是认定结论；以主管部门当年的申报通知和评审结果为准。"
HELD_MARKERS = ("已认定", "已入库", "有效期内", "已获", "已通过")
_SENTENCE_BREAKS = "。；;\n"
CHINA_TIME = ZoneInfo("Asia/Shanghai")


def _number(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def add_years(start: date, years: int) -> date:
    try:
        return start.replace(year=start.year + years)
    except ValueError:  # 29 February
        return start.replace(year=start.year + years, day=28)


def is_held(profile: dict[str, Any], qualification: Qualification) -> bool:
    status = str(profile.get(qualification.held_field) or "")
    if status.strip().startswith(("未", "无", "不", "尚未", "已失效", "已过期", "已撤销", "已取消")):
        return False
    return any(marker in status for marker in HELD_MARKERS)


def policy_day(value: datetime) -> date:
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(CHINA_TIME).date()


def official_policy(db: Session, *, title: str, source: OfficialSource, today: date):
    """Find a current, globally visible snapshot of the specifically configured publication."""
    if today < source.effective_on:
        return None, None, "policy_inactive"

    # Inspect the latest version, even when withdrawn, so an older published
    # snapshot cannot silently become current again.
    snapshot = aliased(PolicyVersion)
    latest = select(func.max(snapshot.version)).where(
        snapshot.policy_id == Policy.id, snapshot.tenant_id.is_(None),
    ).correlate(Policy).scalar_subquery()
    rows = db.execute(
        select(Policy, PolicyVersion)
        .join(PolicyVersion, (PolicyVersion.policy_id == Policy.id) & (PolicyVersion.version == latest))
        .where(
            Policy.tenant_id.is_(None),
            PolicyVersion.tenant_id.is_(None),
            Policy.title.contains(title, autoescape=True),
            or_(Policy.level == "national", Policy.level.is_(None)),
            or_(Policy.province.is_(None), Policy.province == ""),
            or_(Policy.city.is_(None), Policy.city == ""),
            or_(Policy.district.is_(None), Policy.district == ""),
            or_(PolicyVersion.source_url.in_(source.urls),
                PolicyVersion.source_url.is_(None) & Policy.source_url.in_(source.urls)),
        )
    ).all()
    candidates = []
    inactive = False
    for policy, version in rows:
        issuer = version.issuer or policy.issuing_authority or ""
        if re.sub(r"[、，,\s]+", "", issuer) != re.sub(r"[、，,\s]+", "", source.issuer):
            continue
        if version.region and version.region not in {"全国", "国家", "national"}:
            continue
        starts = (policy.effective_at, version.effective_date, version.publish_date)
        ends = (policy.expires_at, version.expiry_date)
        if (policy.status not in {"collected", "published"} or version.status not in {"collected", "published"}
                or any(value and policy_day(value) > today for value in starts)
                or any(value and policy_day(value) <= today for value in ends)):
            inactive = True
            continue
        if hashlib.sha256((version.content or "").encode()).hexdigest() != version.content_sha256:
            return None, None, "integrity_failed"
        candidates.append((policy, version))
    if len({version.content_sha256 for _, version in candidates}) > 1:
        return None, None, "source_conflict"
    if not candidates:
        return None, None, "policy_inactive" if inactive else "policy_not_found"
    policy, version = min(candidates, key=lambda pair: (pair[1].source_url or pair[0].source_url, str(pair[1].id)))
    return policy, version, "verified"


def _source_policy(db: Session, tenant_id: UUID, qualification: Qualification):
    """Latest version of the named policy visible to this tenant, published preferred."""
    title_match = or_(*(Policy.title.contains(title) for title in qualification.policy_titles))
    row = db.execute(
        select(Policy, PolicyVersion)
        .join(PolicyVersion, PolicyVersion.policy_id == Policy.id)
        .where(
            title_match,
            visible_policy_clause(tenant_id),
            PolicyVersion.tenant_id.is_not_distinct_from(Policy.tenant_id),
            Policy.status.in_(("published", "collected")),
            PolicyVersion.status.in_(("published", "collected")),
        )
        .order_by(
            case((Policy.status == "published", 0), else_=1),
            PolicyVersion.version.desc(),
        )
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else (None, None)


def _sentence_around(content: str, start: int, end: int) -> str:
    left = max((content.rfind(ch, 0, start) for ch in _SENTENCE_BREAKS), default=-1) + 1
    rights = [i for i in (content.find(ch, end) for ch in _SENTENCE_BREAKS) if i >= 0]
    right = min(rights) + 1 if rights else len(content)
    left = max(left, start - 160)
    right = min(right, end + 160)
    return content[left:right].strip()


def source_span(content: str | None, anchor: str, *, pdf_whitespace: bool = False) -> dict[str, Any] | None:
    if not content or not anchor:
        return None
    span = exact_quote_span(content, anchor)
    if span is None and pdf_whitespace:
        # PDF line wrapping may add whitespace. The returned anchor still
        # consists of the literal original slice, with its original offsets.
        offsets = [index for index, char in enumerate(content) if not char.isspace()]
        compact = "".join(content[index] for index in offsets)
        match = exact_quote_span(compact, "".join(anchor.split()))
        if match:
            span = offsets[match[0]], offsets[match[1] - 1] + 1
    if span is None:
        return None
    start, end = span
    return {
        "anchor": content[start:end],
        "char_start": start,
        "char_end": end,
        "quote": _sentence_around(content, start, end),
    }


def _fmt(value: float, unit: str) -> str:
    if unit == "元":
        return f"{value:,.2f}".rstrip("0").rstrip(".") + " 元"
    shown = f"{value:g}"
    return f"{shown}{unit}" if unit == "%" else f"{shown} {unit}".strip()


NO_SOURCE_TEXT = "政策库尚未收录这份认定办法的可用原文，本条不做判断"


def _judge(criterion: Criterion, profile: dict[str, Any], content: str | None, today: date, *, pdf_whitespace=False):
    """Returns (status, reason, source, facts)."""
    if criterion.kind == "rd_tiered":
        revenue = _number(profile.get("annual_revenue"))
        ratio = _number(profile.get(criterion.fact))
        facts = {"annual_revenue": revenue, criterion.fact: ratio}
        if revenue is None:
            return "missing_info", "缺少年营收，无法确定适用哪一档研发费用比例", None, facts
        ceiling, minimum, anchor = next(t for t in criterion.tiers if t[0] is None or revenue <= t[0])
        source = source_span(content, anchor, pdf_whitespace=pdf_whitespace)
        if source is None:
            reason = NO_SOURCE_TEXT if not content else "政策原文中未找到对应档位的比例要求，本条不做判断"
            return "source_unverified", reason, None, facts
        if ratio is None:
            return "missing_info", f"按年营收 {_fmt(revenue, '元')} 适用不低于 {minimum:g}% 的要求，但缺少研发费用占比", source, facts
        verdict = "met" if ratio >= minimum else "gap"
        reason = f"填报 {ratio:g}%，要求不低于 {minimum:g}%"
        if criterion.note:
            reason += f"；{criterion.note}"
        return verdict, reason, source, facts

    source = source_span(content, criterion.anchor, pdf_whitespace=pdf_whitespace)
    value = profile.get(criterion.fact) if criterion.fact else None
    facts = {criterion.fact: value} if criterion.fact else {}
    if source is None:
        reason = NO_SOURCE_TEXT if not content else "政策原文中未找到该条件的原文，本条不做判断"
        return "source_unverified", reason, None, facts
    if criterion.kind == "manual":
        return "needs_review", "需要结合企业材料人工判断，无法仅凭画像数据确认", source, facts
    if criterion.kind == "listed_items":
        items = value if isinstance(value, list) else []
        if not items:
            return "missing_info", "画像中未填写知识产权", source, facts
        return "needs_review", f"已填写 {len(items)} 项知识产权；{criterion.note}", source, facts
    if criterion.kind in {"min_years_since", "min_years_at_previous_year_end"}:
        founded = _date(value)
        if founded is None:
            return "missing_info", f"缺少「{criterion.name}」的起始日期", source, facts
        cutoff = date(today.year - 1, 12, 31) if criterion.kind == "min_years_at_previous_year_end" else today
        verdict = "met" if add_years(founded, int(criterion.threshold)) <= cutoff else "gap"
        return verdict, f"起始日期 {founded.isoformat()}，核对时点 {cutoff.isoformat()}", source, facts
    number = _number(value)
    if number is None:
        return "missing_info", f"缺少「{criterion.name}」的数据", source, facts
    threshold = float(criterion.threshold or 0)
    passed = number >= threshold if criterion.kind == "min" else number <= threshold
    relation = "不低于" if criterion.kind == "min" else "不超过"
    reason = f"填报 {_fmt(number, criterion.unit)}，要求{relation} {_fmt(threshold, criterion.unit)}"
    return ("met" if passed else "gap"), reason, source, facts


def _check(
    db: Session, tenant_id: UUID, profile: dict[str, Any], qualification: Qualification, today: date, *, expanded: bool,
):
    strict_source = qualification.source if expanded else None
    if qualification.ends_on and today >= qualification.ends_on:
        policy, version, source_status = None, None, "policy_superseded"
    elif strict_source:
        policy, version, source_status = official_policy(
            db, title=qualification.policy_titles[0], source=strict_source, today=today,
        )
        if version and not source_span(version.content, qualification.anchor, pdf_whitespace=True):
            policy, version, source_status = None, None, "policy_not_found"
    else:
        policy, version = _source_policy(db, tenant_id, qualification)
        source_status = "verified" if version else "policy_not_found"
    if version and hashlib.sha256((version.content or "").encode()).hexdigest() != version.content_sha256:
        # Stored text no longer matches its recorded hash: never quote or judge from it.
        source_status, policy, version = "integrity_failed", None, None
    content = version.content if version else None
    offset = 0
    if content and strict_source and qualification.section_end:
        start = source_span(content, qualification.anchor, pdf_whitespace=True)
        offset = start["char_start"]
        stop = source_span(content[start["char_end"]:], qualification.section_end, pdf_whitespace=True)
        if stop:
            content = content[offset:start["char_end"] + stop["char_start"]]
        else:
            source_status, policy, version, content = "policy_not_found", None, None, None
    criteria = []
    for criterion in qualification.criteria:
        status, reason, source, facts = _judge(
            criterion, profile, content, today, pdf_whitespace=strict_source is not None,
        )
        if source and offset:
            source["char_start"] += offset
            source["char_end"] += offset
        if source_status == "policy_superseded":
            status, reason, source = "source_unverified", "旧版规则已被替代，请查看主管部门当年通知", None
        criteria.append({
            "key": criterion.key, "name": criterion.name, "status": status,
            "reason": reason, "facts": facts, "source": source, "review_status": criterion.review_status,
        })
    counts: dict[str, int] = {}
    for item in criteria:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    held = is_held(profile, qualification)
    certified = _date(profile.get(qualification.certified_field)) if qualification.certified_field else None
    expires_on = add_years(certified, qualification.validity_years) if certified and qualification.validity_years else None
    return {
        "key": qualification.key,
        "name": qualification.name,
        "reference": qualification.reference,
        "source_status": source_status,
        "policy": {
            "id": str(policy.id), "version_id": str(version.id), "version": version.version,
            "title": version.title or policy.title, "source_url": version.source_url or policy.source_url,
        } if version else None,
        "held": held,
        "certified_at": certified.isoformat() if certified else None,
        "estimated_expiry": expires_on.isoformat() if expires_on else None,
        "criteria": criteria,
        "counts": counts,
        "review_status": qualification.review_status,
        "notes": list(qualification.notes),
    }


def run_checkup(
    db: Session, *, tenant_id: UUID, profile: dict[str, Any], today: date | None = None, expanded: bool = False,
) -> dict[str, Any]:
    today = today or datetime.now(CHINA_TIME).date()
    return {
        "disclaimer": DISCLAIMER,
        "generated_on": today.isoformat(),
        "qualifications": [_check(db, tenant_id, profile, q, today, expanded=expanded) for q in checkup_catalog(expanded=expanded, today=today)],
    }
