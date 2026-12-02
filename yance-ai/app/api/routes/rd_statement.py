"""Customer-reviewed R&D statements within an existing application."""

from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Application, ApplicationArtifact, RDProject, UserRole
from app.services.applications import rd_statement as statement
from app.services.applications.artifacts import ExportFormat, content_checksum, render_artifact
from app.services.enterprise.audit import record_audit
from app.services.enterprise.flags import effective_flags

router = APIRouter(prefix="/applications/{application_id}/rd-statement", tags=["rd-statement"])
WRITERS = (UserRole.owner, UserRole.admin, UserRole.member)
REVIEWERS = (UserRole.owner, UserRole.admin)
EDITABLE = {"draft", "preparing", "review", "revision_requested"}
writer = require_roles(*WRITERS)
reviewer = require_roles(*REVIEWERS)


class GenerateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID


class SignInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: Literal[True]


def _application(db, principal, application_id, *, write=False):
    if not effective_flags(db, principal.tenant_id).get(statement.FLAG, False):
        raise HTTPException(404, "研发工作稿尚未开放")
    query = select(Application).where(Application.id == application_id, Application.tenant_id == principal.tenant_id)
    if write:
        query = query.with_for_update()
    row = db.scalar(query)
    if not row:
        raise HTTPException(404, "申报项目不存在")
    if write and row.status not in EDITABLE:
        raise HTTPException(409, "当前申报状态不可生成或复核工作稿")
    return row


def _project(db, application, project_id):
    return db.scalar(statement.project_options(application).where(RDProject.id == project_id))


def _is_current(db, application, artifact):
    basis = artifact.source_snapshot_json or {}
    project_id = basis.get("rd_project_id")
    if not project_id or basis.get("contract") != statement.METHOD:
        return False
    project = _project(db, application, UUID(project_id))
    if not project:
        return False
    _, actual = statement.compute(db, application, project)
    return (
        all(basis.get(key) == value for key, value in actual.items())
        and artifact.checksum_sha256 == basis["basis_sha256"] == content_checksum(artifact.content_json)
    )


def _out(artifact, *, current):
    return {
        "id": str(artifact.id), "version": artifact.version, "content": artifact.content_json,
        "signed_at": artifact.reviewed_at, "current": current,
        "deliverable": current and artifact.status == "approved" and bool(artifact.reviewed_at)
        and bool(artifact.reviewed_by) and not artifact.content_json["blockers"]
        and not artifact.content_json["conflicts"],
    }


def _current_version(db, application, artifact_id):
    artifact = statement.latest(db, application)
    if not artifact or artifact.id != artifact_id:
        raise HTTPException(404, "当前研发工作稿不存在")
    return artifact


@router.get("")
def read(application_id: UUID, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    application = _application(db, principal, application_id)
    artifact = statement.latest(db, application)
    projects = db.scalars(statement.project_options(application).order_by(RDProject.name, RDProject.id).limit(200)).all()
    return {
        "projects": [{"id": str(row.id), "name": row.name, "code": row.code} for row in projects],
        "can_generate": principal.role in WRITERS and application.status in EDITABLE,
        "can_sign": principal.role in REVIEWERS and application.status in EDITABLE,
        "artifact": _out(artifact, current=_is_current(db, application, artifact)) if artifact else None,
    }


@router.post("")
def generate(application_id: UUID, data: GenerateInput,
             principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    application = _application(db, principal, application_id, write=True)
    project = _project(db, application, data.project_id)
    if not project:
        raise HTTPException(404, "该企业没有对应的研发项目")
    content, basis = statement.compute(db, application, project)
    prior = statement.latest(db, application)
    if prior and prior.source_snapshot_json == basis and prior.checksum_sha256 == (
        basis["basis_sha256"]
    ) == content_checksum(prior.content_json):
        return _out(prior, current=True)
    artifact = ApplicationArtifact(
        tenant_id=application.tenant_id, application_id=application.id, created_by=principal.user.id,
        artifact_type=statement.KIND, title=content["title"], version=prior.version + 1 if prior else 1,
        status="draft", generation_method=statement.METHOD, content_json=content,
        source_snapshot_json=basis, checksum_sha256=basis["basis_sha256"],
    )
    db.add(artifact)
    db.commit()
    return _out(artifact, current=True)


@router.post("/{artifact_id}/sign")
def sign(application_id: UUID, artifact_id: UUID, data: SignInput,
         principal: Principal = Depends(reviewer), db: Session = Depends(get_db)):
    application = _application(db, principal, application_id, write=True)
    artifact = _current_version(db, application, artifact_id)
    if not _is_current(db, application, artifact):
        raise HTTPException(409, "依据已变化，请重新生成并复核")
    if artifact.content_json["conflicts"] or artifact.content_json["blockers"]:
        raise HTTPException(409, "仍有待补证项或一致性冲突")
    if artifact.status != "approved" or not artifact.reviewed_by:
        artifact.status = "approved"
        artifact.reviewed_at = datetime.now(UTC)
        artifact.reviewed_by = principal.user.id
        record_audit(db, tenant_id=principal.tenant_id, actor_user_id=principal.user.id,
                     action="rd_statement.sign", resource_type="application_artifact", resource_id=str(artifact.id),
                     details={"version": artifact.version, "basis_sha256": artifact.checksum_sha256})
        db.commit()
    return _out(artifact, current=True)


@router.get("/{artifact_id}/download")
def download(application_id: UUID, artifact_id: UUID, kind: Literal["draft", "deliverable"] = "draft",
             format: ExportFormat = "docx", principal: Principal = Depends(get_principal),
             db: Session = Depends(get_db)):
    application = _application(db, principal, application_id)
    artifact = _current_version(db, application, artifact_id)
    if kind == "deliverable" and not _out(
        artifact, current=_is_current(db, application, artifact)
    )["deliverable"]:
        raise HTTPException(409, "只有依据有效且客户已签署的版本可下载为可交付稿")
    if content_checksum(artifact.content_json) != artifact.checksum_sha256:
        raise HTTPException(409, "工作稿内容完整性校验失败")
    label = "可交付稿（客户已复核）" if kind == "deliverable" else "内部工作稿"
    export_content = {**artifact.content_json, "release_status": label, "title": f"{artifact.title} · {label}"}
    if kind == "deliverable":
        export_content["revision_note"] = (
            f"客户已于 {artifact.reviewed_at.isoformat()} 签署版本 {artifact.version}。"
            f"原稿 SHA-256：{artifact.checksum_sha256}"
        )
    body, media_type, ext = render_artifact(export_content, format)
    name = quote(f"{artifact.title}-v{artifact.version}-{label}.{ext}")
    return Response(body, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{name}", "Cache-Control": "no-store",
    })
