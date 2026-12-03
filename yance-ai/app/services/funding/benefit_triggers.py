"""Reviewed, version-pinned qualification triggers for specific administrative regions."""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.models import Company, CompanyProfileVersion, Policy, PolicyVersion
from app.services.policies.eligibility import exact_quote_span
from app.services.qualifications.catalog import QUALIFICATIONS, UniqueKeyLoader
from app.services.qualifications.checkup import CHINA_TIME, _date, add_years, is_held, policy_day

ACTIVE = {"published", "collected"}


class Trigger(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    key: str = Field(pattern=r"^[a-z0-9_]{1,80}$")
    province: str = Field(min_length=1, max_length=80)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    district: str | None = Field(default=None, min_length=1, max_length=80)
    qualification_key: str
    policy_version_id: UUID
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_url: HttpUrl
    issuer: str = Field(min_length=1)
    anchor: str = Field(min_length=8, max_length=1000)
    starts_on: date
    ends_on: date
    review_status: Literal["draft", "expert_reviewed"] = "draft"
    reviewed_by: str | None = None
    reviewed_at: date | None = None

    @model_validator(mode="after")
    def valid_review(self):
        certified = {item.key for item in QUALIFICATIONS if item.validity_years and item.certified_field}
        if (self.district and not self.city) or self.qualification_key not in certified or self.ends_on < self.starts_on:
            raise ValueError("Invalid qualification, region or application window")
        host = self.source_url.host or ""
        if self.source_url.scheme != "https" or not (host == "gov.cn" or host.endswith(".gov.cn")):
            raise ValueError("Expected a Chinese government HTTPS publication")
        if self.review_status == "expert_reviewed" and not (self.reviewed_by and self.reviewed_at):
            raise ValueError("Expert reviewer and review date are required")
        return self


class TriggerFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    triggers: tuple[Trigger, ...]


def load_triggers(directory: Path) -> tuple[Trigger, ...]:
    loaded = []
    paths = sorted(directory.glob("*.yaml"))
    if not paths:
        raise ValueError(f"{directory}: missing funding trigger configuration")
    for path in paths:
        try:
            loaded.extend(TriggerFile.model_validate(yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)).triggers)
        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            raise ValueError(f"{path}: invalid funding trigger configuration") from exc
    if len({item.key for item in loaded}) != len(loaded):
        raise ValueError("Duplicate funding trigger key")
    return tuple(loaded)


TRIGGERS = load_triggers(Path(__file__).resolve().parents[3] / "config" / "benefit_triggers")


def match_trigger(db: Session, *, company: Company, profile: CompanyProfileVersion, rule: Trigger,
                  now: datetime) -> tuple[tuple | None, str]:
    today = now.astimezone(CHINA_TIME).date()
    if rule.review_status != "expert_reviewed" or rule.reviewed_at > today:
        return None, "unreviewed"
    if not rule.starts_on <= today <= rule.ends_on:
        return None, "window_inactive"
    values = profile.snapshot_json or {}
    for field in ("province", "city", "district"):
        expected = getattr(rule, field)
        if expected and values.get(field) != expected:
            return None, "region_unconfirmed"
        if expected and field in {"province", "city"} and getattr(company, field) != expected:
            return None, "region_unconfirmed"
    qualification = next(item for item in QUALIFICATIONS if item.key == rule.qualification_key)
    certified = _date(values.get(qualification.certified_field))
    if not (is_held(values, qualification) and certified and certified <= today < add_years(certified, qualification.validity_years)):
        return None, "qualification_unconfirmed"

    row = db.execute(select(Policy, PolicyVersion).join(PolicyVersion, Policy.id == PolicyVersion.policy_id).where(
        PolicyVersion.id == rule.policy_version_id, Policy.tenant_id.is_(None), PolicyVersion.tenant_id.is_(None),
    )).one_or_none()
    if not row:
        return None, "source_unavailable"
    policy, version = row
    if any((getattr(policy, field) or None) != getattr(rule, field) for field in ("province", "city", "district")):
        return None, "policy_region_mismatch"
    latest = db.scalar(select(PolicyVersion.id).where(
        PolicyVersion.policy_id == policy.id, PolicyVersion.tenant_id.is_(None),
    ).order_by(PolicyVersion.version.desc()).limit(1))
    starts = (policy.effective_at, version.effective_date, version.publish_date)
    ends = (policy.expires_at, version.expiry_date)
    if (policy.status not in ACTIVE or version.status not in ACTIVE or version.id != latest
            or any(value and policy_day(value) > today for value in starts)
            or any(value and policy_day(value) <= today for value in ends)):
        return None, "policy_inactive"
    if ((version.source_url or policy.source_url) != str(rule.source_url)
            or (version.issuer or policy.issuing_authority) != rule.issuer
            or version.content_sha256 != rule.content_sha256):
        return None, "source_conflict"
    rival = db.scalar(select(PolicyVersion.id).join(Policy, Policy.id == PolicyVersion.policy_id).where(
        Policy.id != policy.id, Policy.tenant_id.is_(None), PolicyVersion.tenant_id.is_(None),
        Policy.status.in_(ACTIVE), PolicyVersion.status.in_(ACTIVE), PolicyVersion.content_sha256 != version.content_sha256,
        or_(PolicyVersion.source_url == str(rule.source_url),
            PolicyVersion.source_url.is_(None) & (Policy.source_url == str(rule.source_url))),
    ).limit(1))
    if rival:
        return None, "source_conflict"
    if (policy.deadline and version.application_deadline
            and policy.deadline != version.application_deadline):
        return None, "window_conflict"
    deadline = version.application_deadline or policy.deadline
    if (not deadline or policy_day(deadline) != rule.ends_on or deadline <= now.astimezone(UTC)
            or (policy.start_date and (policy_day(policy.start_date) != rule.starts_on or policy.start_date > now))):
        return None, "window_unconfirmed"
    if not exact_quote_span(version.content or "", rule.anchor):
        return None, "anchor_missing"
    return (policy, version, deadline), "matched"
