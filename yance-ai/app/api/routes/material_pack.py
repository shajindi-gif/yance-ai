"""Customer-reviewed B1 material drafts and project-scoped downloads."""

from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.api.routes.rd_statement import EDITABLE, REVIEWERS, WRITERS
from app.core.db import get_db
from app.models.models import Application, ApplicationArtifact, Order, Product, RDProject, UserRole
from app.services.applications import material_pack, rd_statement
from app.services.applications.artifacts import MATERIAL_PACK_KIND, render_docx
from app.services.enterprise.audit import record_audit
from app.services.enterprise.flags import effective_flags

router = APIRouter(prefix="/applications/{application_id}/material-pack", tags=["material-pack"])
WRITER = require_roles(*WRITERS)
REVIEWER = require_roles(*REVIEWERS)


class GenerateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID


class SignInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: Literal[True]
    checksum_sha256: material_pack.Hash


def _application(db, principal, application_id, *, write=False, allow_existing=False):
    if principal.auth_kind == "api_key":
        raise HTTPException(404, "申报材料工作稿包尚未开放")
    query = select(Application).where(
        Application.id == application_id, Application.tenant_id == principal.tenant_id,
    )
    application = db.scalar(query.with_for_update() if write else query)
    if application is None:
        raise HTTPException(404, "申报项目不存在")
    if not effective_flags(db, principal.tenant_id).get(material_pack.FLAG) and not (
        allow_existing and material_pack.has_entitlement(db, application, now=datetime.now(UTC))
    ):
        raise HTTPException(404, "申报材料工作稿包尚未开放")
    if write and application.status not in EDITABLE:
        raise HTTPException(409, "当前项目状态不可生成或复核材料")
    return application


def _require_entitlement(db, application, now):
    if not material_pack.has_entitlement(db, application, now=now):
        raise HTTPException(403, "缺少当前申报项目的有效材料包权益")


def _current_artifact(db, application, artifact_id, now):
    draft = material_pack.latest_artifact(db, application)
    if not draft or draft.id != artifact_id:
        raise HTTPException(404, "当前材料包版本不存在")
    if not material_pack.is_current(db, application, draft, now=now):
        raise HTTPException(409, "材料依据或版本已变化，请重新生成")
    if not material_pack.has_entitlement(db, application, now=now, fingerprint=draft.content_json["batch"]["manifest_sha256"]):
        raise HTTPException(403, "缺少当前批次的有效材料包权益")
    if draft.content_json["conflicts"] or draft.content_json["blockers"]:
        raise HTTPException(409, "请先处理缺证或数字冲突")
    return draft


def _out(draft, *, current):
    return {
        "id": str(draft.id), "version": draft.version, "checksum_sha256": draft.checksum_sha256,
        "content": draft.content_json, "current": current, "signed_at": draft.reviewed_at,
    }


@router.get("", response_model=material_pack.MaterialPackPreview)
def read_material_pack(
    application_id: UUID, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
):
    return material_pack.preview(db, _application(db, principal, application_id, allow_existing=True), now=datetime.now(UTC))


@router.get("/draft")
def read_draft(application_id: UUID, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    application = _application(db, principal, application_id, allow_existing=True)
    now = datetime.now(UTC)
    entitled = material_pack.has_entitlement(db, application, now=now)
    draft = material_pack.latest_artifact(db, application) if entitled else None
    projects = db.scalars(rd_statement.project_options(application).order_by(RDProject.name, RDProject.id).limit(200)).all() if entitled else []
    editable = application.status in EDITABLE and bool(effective_flags(db, principal.tenant_id).get(material_pack.FLAG))
    quote = None
    pending_order_id = None
    can_purchase = principal.role in {UserRole.owner, UserRole.admin}
    if not entitled and can_purchase:
        pending_order_id = db.scalar(select(Order.id).where(
            Order.tenant_id == application.tenant_id,
            Order.resource_id == application.id,
            Order.resource_type == material_pack.RESOURCE_TYPE,
            Order.product_code == material_pack.SKU,
            Order.status.in_(("created", "pending")),
        ).order_by(Order.created_at.desc(), Order.id).limit(1))
    if (not entitled and not pending_order_id and editable and can_purchase
            and material_pack.sales_enabled(db, principal.tenant_id)
            and material_pack.approved_checkout_hash(db, application, now=now)):
        product = db.scalar(select(Product).where(Product.code == material_pack.SKU, Product.active.is_(True)))
        if product:
            amount = product.promotional_price if product.promotional_price is not None else product.price
            if amount > 0:
                quote = {"amount": str(amount), "currency": "CNY", "company": application.company_id}

    return {
        "quote": quote, "pending_order_id": pending_order_id,
        "entitled": entitled, "can_generate": entitled and editable and principal.role in WRITERS,
        "can_sign": entitled and editable and principal.role in REVIEWERS,
        "projects": [{"id": str(project.id), "name": project.name} for project in projects],
        "artifact": _out(draft, current=material_pack.is_current(db, application, draft, now=now)) if draft else None,
    }


@router.post("")
def generate(application_id: UUID, data: GenerateInput, principal: Principal = Depends(WRITER), db: Session = Depends(get_db)):
    application = _application(db, principal, application_id, write=True)
    now = datetime.now(UTC)
    _require_entitlement(db, application, now)
    project = db.scalar(rd_statement.project_options(application).where(RDProject.id == data.project_id))
    if project is None:
        raise HTTPException(404, "该企业没有对应的研发项目")
    assembled = material_pack.assemble(db, application, project, now=now)
    if assembled is None:
        raise HTTPException(409, "当前申报批次缺少已核验的工作稿篇目")
    content, snapshot = assembled
    if not material_pack.has_entitlement(db, application, now=now, fingerprint=content["batch"]["manifest_sha256"]):
        raise HTTPException(403, "缺少当前批次的有效材料包权益")
    prior = material_pack.latest_artifact(db, application)
    if prior and prior.source_snapshot_json == snapshot and prior.content_json == content:
        return _out(prior, current=True)
    artifact = ApplicationArtifact(
        tenant_id=application.tenant_id, application_id=application.id, created_by=principal.user.id,
        artifact_type=MATERIAL_PACK_KIND, title=content["title"], version=prior.version + 1 if prior else 1,
        status="draft", generation_method=material_pack.METHOD, content_json=content, source_snapshot_json=snapshot,
        checksum_sha256=snapshot["checksum_sha256"],
    )
    db.add(artifact)
    db.commit()
    return _out(artifact, current=True)


@router.post("/{artifact_id}/sign")
def sign(
    application_id: UUID, artifact_id: UUID, data: SignInput,
    principal: Principal = Depends(REVIEWER), db: Session = Depends(get_db),
):
    application = _application(db, principal, application_id, write=True)
    now = datetime.now(UTC)
    _require_entitlement(db, application, now)
    artifact = _current_artifact(db, application, artifact_id, now)
    if artifact.checksum_sha256 != data.checksum_sha256:
        raise HTTPException(409, "当前工作稿版本已变化，请重新查看")
    if not artifact.reviewed_at:
        artifact.reviewed_at = now
        artifact.reviewed_by = principal.user.id
        artifact.status = "approved"
        record_audit(db, tenant_id=application.tenant_id, actor_user_id=principal.user.id,
                     action="material_pack.sign", resource_type="application_artifact", resource_id=str(artifact.id),
                     details={"version": artifact.version, "checksum_sha256": artifact.checksum_sha256})
        db.commit()
    return _out(artifact, current=True)


@router.get("/{artifact_id}/download")
def download(
    application_id: UUID, artifact_id: UUID, principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    application = _application(db, principal, application_id, allow_existing=True)
    now = datetime.now(UTC)
    _require_entitlement(db, application, now)
    artifact = _current_artifact(db, application, artifact_id, now)
    if artifact.status != "approved" or not artifact.reviewed_at or not artifact.reviewed_by:
        raise HTTPException(409, "工作稿尚未完成客户复核")
    facts = [{"title": f'{fact["metric"]} · {fact["period"]}', "description": f'{fact["value"]} {fact["unit"]}',
              "status": f'{fact["source"]} · {fact["quote"]}'} for fact in artifact.content_json["facts"]]
    evidence = [{**item, "article": (
        f'{item["source_title"]} · {item["source_url"]} · 字符 {item["quote_start"]}–{item["quote_end"]}'
    )} for item in artifact.content_json["evidence"]]
    content = {**artifact.content_json, "evidence": evidence,
               "requirements": [*artifact.content_json["requirements"], *facts],
               "revision_note": f"客户已复核 v{artifact.version}，原稿 SHA-256：{artifact.checksum_sha256}"}
    filename = quote(f"高企申报材料工作稿-v{artifact.version}.docx")
    return Response(render_docx(content), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}", "Cache-Control": "no-store"})
