"""Evidence-pinned high-tech application material packages."""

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
    ApplicationArtifact,
    Company,
    Entitlement,
    Opportunity,
    Order,
    Policy,
    PolicyVersion,
    Product,
    RDProject,
    RequiredMaterial,
)
from app.models.policy_collection import PolicyApplicationWindow, PolicyAttachment
from app.services.applications.artifacts import MATERIAL_PACK_KIND, content_checksum
from app.services.applications.rd_statement import (
    confirmed_document_input,
    fact_conflicts,
    project_options,
)
from app.services.applications.workspace import (
    evidence_matrix,
    readiness,
    workspace_fingerprint,
    workspace_records,
)
from app.services.enterprise.flags import effective_flags

FLAG = "b1_high_tech_material_pack"
RESOURCE_TYPE = "b1_material_pack"
SKU = "APPLICATION_PLAN"
METHOD = "b1-deterministic-v1"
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
    manifest_sha256: str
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
                       policy_sha256=version.content_sha256,
                       manifest_sha256=content_checksum(manifest.model_dump(mode="json")), title=version.title,
                       source_url=source_url, deadline=window.end_date),
        materials=materials, blockers=list(dict.fromkeys(blockers)),
    )


def latest_artifact(db: Session, application: Application) -> ApplicationArtifact | None:
    return db.scalar(select(ApplicationArtifact).where(
        ApplicationArtifact.tenant_id == application.tenant_id,
        ApplicationArtifact.application_id == application.id,
        ApplicationArtifact.artifact_type == MATERIAL_PACK_KIND,
    ).order_by(ApplicationArtifact.version.desc()).limit(1))


def has_entitlement(db: Session, application: Application, *, now: datetime, fingerprint: str | None = None) -> bool:
    manifest = _manifest()
    if manifest is None:
        return False
    current_fingerprint = content_checksum(manifest.model_dump(mode="json"))
    if fingerprint is not None and fingerprint != current_fingerprint:
        return False
    return db.scalar(
        select(Entitlement.id)
        .join(Order, Order.id == Entitlement.order_id)
        .join(Product, Product.id == Entitlement.product_id)
        .where(
            Entitlement.tenant_id == application.tenant_id,
            Entitlement.resource_type == RESOURCE_TYPE,
            Entitlement.resource_id == application.id,
            Entitlement.status == "active",
            (Entitlement.starts_at.is_(None) | (Entitlement.starts_at <= now)),
            (Entitlement.expires_at.is_(None) | (Entitlement.expires_at > now)),
            Order.tenant_id == application.tenant_id,
            Order.resource_type == RESOURCE_TYPE,
            Order.resource_id == application.id,
            Order.status == "paid",
            Order.product_code == SKU,
            Order.material_pack_manifest_sha256 == current_fingerprint,
            Product.code == SKU,
        ).limit(1)
    ) is not None


def assemble(db: Session, application: Application, project: RDProject, *, now: datetime):
    source = preview(db, application, now=now)
    if source.batch is None or not any(item.template == "rd_statement" for item in source.materials):
        return None
    records = workspace_records(db, application)
    facts, document_issues = confirmed_document_input(db, application, records)
    blockers = [*source.blockers, *readiness(records)["blockers"], *document_issues]
    if not facts:
        blockers.append("请确认至少一项带材料原文的企业事实")
    matrix = evidence_matrix(records)
    content = {
        "schema_version": MATERIAL_PACK_KIND,
        "title": "高企申报材料工作稿包",
        "company_name": records["company"].name,
        "executive_summary": "按已核验批次整理材料清单和研发项目说明。请核对企业事实及引用原文。",
        "disclaimer": "工作稿由企业或其授权团队复核，企业负责材料的真实性，由企业自行申报。",
        "batch": source.batch.model_dump(mode="json"),
        "project": {"id": str(project.id), "name": project.name},
        "criteria": [
            {"name": row.get("fact_key"), "status": row.get("status"),
             "policy_evidence": row["policy_evidence"]} for row in matrix["rows"]
        ],
        "requirements": [
            {"title": item.name, "description": item.quote,
             "status": "必需材料" if item.required else "清单材料"} for item in source.materials
        ],
        "evidence": [
            {"source_title": item.name, "quote": item.quote, "source_url": source.batch.source_url,
             "quote_start": item.quote_start, "quote_end": item.quote_end, "verified": True}
            for item in source.materials
        ],
        "facts": facts,
        "conflicts": fact_conflicts(facts),
        "blockers": list(dict.fromkeys(blockers)),
    }
    return content, {
        "method": METHOD,
        "project_id": str(project.id),
        "workspace_fingerprint": workspace_fingerprint(records),
        "checksum_sha256": content_checksum(content),
    }


def is_current(db: Session, application: Application, artifact: ApplicationArtifact, *, now: datetime) -> bool:
    project_id = artifact.source_snapshot_json.get("project_id")
    if not project_id:
        return False
    project = db.scalar(project_options(application).where(RDProject.id == UUID(project_id)))
    if project is None:
        return False
    current = assemble(db, application, project, now=now)
    if current is None:
        return False
    _, snapshot = current
    return snapshot == artifact.source_snapshot_json and (
        artifact.checksum_sha256 == snapshot["checksum_sha256"] == content_checksum(artifact.content_json)
    )


def sales_enabled(db: Session, tenant_id: UUID) -> bool:
    return settings.b1_material_pack_sales_enabled and bool(effective_flags(db, tenant_id).get(FLAG))


def approved_checkout_hash(db: Session, application: Application, *, now: datetime) -> str | None:
    if application.status not in {"draft", "preparing", "review", "revision_requested"}:
        return None
    source = preview(db, application, now=now)
    if source.batch and not source.blockers and any(item.template for item in source.materials):
        return source.batch.manifest_sha256
    return None


def can_pay_order(db: Session, order: Order, *, now: datetime) -> bool:
    if order.product_code != SKU or not order.material_pack_manifest_sha256 or not sales_enabled(db, order.tenant_id):
        return False
    product = db.scalar(select(Product).where(Product.code == SKU, Product.active.is_(True)))
    if product is None:
        return False
    application = db.scalar(select(Application).where(
        Application.id == order.resource_id, Application.tenant_id == order.tenant_id,
    ))
    return application is not None and (
        approved_checkout_hash(db, application, now=now) == order.material_pack_manifest_sha256
    )
