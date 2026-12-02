"""Company-scoped intellectual property register and workbook endpoints."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import AwareDatetime
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Company
from app.services.enterprise.audit import record_audit
from app.services.enterprise.flags import effective_flags
from app.services.ip_register import register, workbook

router = APIRouter(prefix="/companies/{company_id}/ip-assets", tags=["ip-register"])


class AssetUpdate(register.AssetData):
    expected_updated_at: AwareDatetime


def _company(company_id: UUID, principal: Principal, db: Session, *, lock=False) -> Company:
    if not effective_flags(db, principal.tenant_id).get(register.FLAG, False):
        raise HTTPException(404, "知识产权台账尚未开放")
    query = select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id)
    company = db.scalar(query.with_for_update() if lock else query)
    if company is None:
        raise HTTPException(404, "企业不存在")
    return company


def _xlsx(rows: list[dict], filename: str) -> Response:
    return Response(
        workbook.build_workbook(rows),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.get("")
def list_ip_assets(
    company_id: UUID, principal: Principal = Depends(get_principal), db: Session = Depends(get_db),
) -> dict:
    company = _company(company_id, principal, db)
    return register.register_view(db, company, can_edit=principal.role in register.WRITE_ROLES)


@router.get("/template")
def download_template(
    company_id: UUID, principal: Principal = Depends(require_roles(*register.WRITE_ROLES)), db: Session = Depends(get_db),
):
    _company(company_id, principal, db)
    return _xlsx([], "yance-ip-template.xlsx")


@router.get("/export")
def export_register(
    company_id: UUID, principal: Principal = Depends(require_roles(*register.WRITE_ROLES)), db: Session = Depends(get_db),
):
    company = _company(company_id, principal, db)
    rows = register.register_view(db, company, can_edit=False)["items"]
    return _xlsx(rows, "yance-ip-register.xlsx")


@router.post("/import")
def import_register(
    company_id: UUID,
    file: Annotated[UploadFile, File()],
    confirmed_sha256: Annotated[str | None, Form(pattern=r"^[a-f0-9]{64}$")] = None,
    principal: Principal = Depends(require_roles(*register.WRITE_ROLES)), db: Session = Depends(get_db),
):
    company = _company(company_id, principal, db, lock=confirmed_sha256 is not None)
    parsed = workbook.import_batch(
        db, company, file.file.read(workbook.MAX_BYTES + 1), actor=principal.user.id, confirmed_sha256=confirmed_sha256,
    )
    if confirmed_sha256 and parsed["inserted"]:
        record_audit(db, tenant_id=company.tenant_id, actor_user_id=principal.user.id, action="ip_register.imported",
                     resource_type="company", resource_id=str(company.id),
                     details={"file_sha256": parsed["sha256"], "inserted": parsed["inserted"]})
        db.commit()
    return parsed


@router.post("", status_code=201)
def create_ip_asset(
    company_id: UUID, data: register.AssetData,
    principal: Principal = Depends(require_roles(*register.WRITE_ROLES)), db: Session = Depends(get_db),
):
    company = _company(company_id, principal, db, lock=True)
    products, documents = register.available_options(db, company)
    register.validate_references(data, products, documents)
    asset = register.save_asset(db, company, data, actor=principal.user.id, documents=documents)
    result = {"id": str(asset.id)}
    db.commit()
    return result


@router.put("/{asset_id}")
def update_ip_asset(
    company_id: UUID, asset_id: UUID, payload: AssetUpdate,
    principal: Principal = Depends(require_roles(*register.WRITE_ROLES)), db: Session = Depends(get_db),
):
    company = _company(company_id, principal, db, lock=True)
    asset = register.get_asset(db, company, asset_id)
    if not isinstance(asset.updated_at, datetime) or payload.expected_updated_at != asset.updated_at:
        raise HTTPException(409, "该记录已被更新，请重新读取后再保存")
    data = register.AssetData.model_validate(payload.model_dump(exclude={"expected_updated_at"}))
    products, documents = register.available_options(db, company)
    register.validate_references(data, products, documents)
    register.save_asset(db, company, data, actor=principal.user.id, documents=documents, asset=asset)
    db.commit()
    return {"id": str(asset_id)}
