"""Evidence-only preflight for the single approved high-tech pilot batch."""

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import (
    Application,
    Company,
    Opportunity,
    Policy,
    PolicyVersion,
    RequiredMaterial,
)
from app.models.policy_collection import PolicyApplicationWindow, PolicyAttachment

FLAG = "b1_high_tech_material_pack"
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Template = Literal["rd_statement"]


class BatchManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    window_id: UUID
    version_sha256: Hash
    official_url: HttpUrl
    province: str = Field(min_length=1)
    city: str = Field(min_length=1)
    attachment_sha256s: list[Hash]
    materials: dict[UUID, Template]


class BatchOut(BaseModel):
    window_id: UUID
    policy_version_id: UUID
    policy_sha256: str
    title: str
    source_url: str
    deadline: datetime


class MaterialOut(BaseModel):
    id: UUID
    name: str
    required: bool
    quote: str
    quote_start: int
    quote_end: int
    template: Template | None


class MaterialPackPreview(BaseModel):
    batch: BatchOut | None = None
    materials: list[MaterialOut] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)


def _manifest() -> BatchManifest | None:
    location = settings.b1_material_pack_manifest
    if not location:
        return None
    try:
        return BatchManifest.model_validate_json(Path(location).read_bytes())
    except (ValueError, OSError):
        return None


def _approved_batch(db: Session, application: Application, manifest: BatchManifest, now: datetime):
    row = db.execute(
        select(PolicyApplicationWindow, PolicyVersion, Policy)
        .join(PolicyVersion, PolicyVersion.id == PolicyApplicationWindow.policy_version_id)
        .join(Policy, Policy.id == PolicyApplicationWindow.policy_id)
        .join(Opportunity, Opportunity.policy_version_id == PolicyVersion.id)
        .join(Company, Company.id == Opportunity.company_id)
        .where(
            PolicyApplicationWindow.id == manifest.window_id,
            PolicyApplicationWindow.start_date <= now,
            PolicyApplicationWindow.end_date >= now,
            PolicyApplicationWindow.status == "open",
            PolicyVersion.policy_id == Policy.id,
            PolicyVersion.tenant_id.is_(None),
            PolicyVersion.status == "published",
            PolicyVersion.content_sha256 == manifest.version_sha256,
            Policy.tenant_id.is_(None),
            Policy.status == "published",
            Opportunity.id == application.opportunity_id,
            Opportunity.policy_id == Policy.id,
            Opportunity.tenant_id == application.tenant_id,
            Company.id == application.company_id,
            Company.tenant_id == application.tenant_id,
            Company.province == manifest.province,
            Company.city == manifest.city,
        )
    ).one_or_none()
    if row is None:
        return None
    window, version, policy = row
    newest = db.scalar(select(PolicyVersion.id).where(
        PolicyVersion.policy_id == policy.id,
        PolicyVersion.tenant_id.is_(None),
    ).order_by(PolicyVersion.version.desc()).limit(1))
    source_url = version.source_url or policy.source_url
    if (
        newest != version.id or not version.content or source_url != str(manifest.official_url)
        or hashlib.sha256(version.content.encode()).hexdigest() != manifest.version_sha256
        or (policy.effective_at is not None and policy.effective_at > now)
        or (policy.expires_at is not None and policy.expires_at < now)
        or (version.effective_date is not None and version.effective_date > now)
        or (version.expiry_date is not None and version.expiry_date < now)
    ):
        return None
    hashes = list(db.scalars(select(PolicyAttachment.content_sha256).where(PolicyAttachment.policy_id == policy.id)))
    if None in hashes or sorted(hashes) != sorted(manifest.attachment_sha256s):
        return None
    return window, version, policy, source_url


def preview(db: Session, application: Application, *, now: datetime) -> MaterialPackPreview:
    manifest = _manifest()
    if manifest is None:
        return MaterialPackPreview(blockers=["缺少已复核的高企申报批次目录"])
    outcome = _approved_batch(db, application, manifest, now)
    if outcome is None:
        return MaterialPackPreview(blockers=["申报批次、地域、原文或附件未通过核验"])
    window, version, policy, source_url = outcome
    records = db.scalars(select(RequiredMaterial).where(
        RequiredMaterial.policy_id == policy.id,
        RequiredMaterial.policy_version_id == version.id,
        RequiredMaterial.tenant_id.is_(None),
    ).order_by(RequiredMaterial.name, RequiredMaterial.id)).all()
    materials: list[MaterialOut] = []
    blockers: list[str] = []
    if not records:
        blockers.append("本批次暂无可核验的材料条目")
    if set(manifest.materials) - {item.id for item in records}:
        blockers.append("批次目录包含与当前原文版本不符的条目")
    for item in records:
        quote = item.source_quote or ""
        start = version.content.find(quote) if quote.strip() else -1
        if start < 0 or version.content.find(quote, start + 1) >= 0:
            blockers.append("存在无法唯一定位原文的材料条目")
            continue
        template = manifest.materials.get(item.id)
        if item.is_hard_gate and template is None:
            blockers.append("存在未映射的必需材料")
        materials.append(MaterialOut(
            id=item.id, name=item.name, required=item.is_hard_gate, quote=quote,
            quote_start=start, quote_end=start + len(quote), template=template,
        ))
    return MaterialPackPreview(
        batch=BatchOut(window_id=window.id, policy_version_id=version.id,
                       policy_sha256=version.content_sha256, title=version.title,
                       source_url=source_url, deadline=window.end_date),
        materials=materials, blockers=list(dict.fromkeys(blockers)),
    )
