"""B1 tenant-scoped material source preview."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal
from app.core.db import get_db
from app.models.models import Application
from app.services.applications import material_pack
from app.services.enterprise.flags import effective_flags

router = APIRouter(prefix="/applications/{application_id}/material-pack", tags=["material-pack"])


@router.get("", response_model=material_pack.MaterialPackPreview)
def read_material_pack(
    application_id: UUID, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
):
    if principal.auth_kind == "api_key" or not effective_flags(db, principal.tenant_id).get(material_pack.FLAG):
        raise HTTPException(404, "申报材料工作稿包尚未开放")
    application = db.scalar(select(Application).where(
        Application.id == application_id, Application.tenant_id == principal.tenant_id,
    ))
    if application is None:
        raise HTTPException(404, "申报项目不存在")
    return material_pack.preview(db, application, now=datetime.now(UTC))
