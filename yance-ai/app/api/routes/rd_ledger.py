"""Scoped RD raw ledger routes. Methodology results remain gated for review."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Company
from app.services.enterprise.flags import effective_flags
from app.services.rd_ledger import ledger, workbook

router = APIRouter(prefix="/companies/{company_id}/rd-ledger", tags=["rd-ledger"])
writer = require_roles(*ledger.WRITE_ROLES)
reviewer = require_roles(*ledger.REVIEW_ROLES)


class ProjectUpdate(ledger.ProjectData):
    expected_updated_at: AwareDatetime


class ExpenseUpdate(ledger.ExpenseData):
    expected_updated_at: AwareDatetime


class ExpenseReview(BaseModel):
    status: Literal["confirmed", "void"]
    expected_updated_at: AwareDatetime


def _company(db, principal, company_id, *, lock=False, snapshot=False):
    if not effective_flags(db, principal.tenant_id).get(ledger.FLAG, False):
        raise HTTPException(404, "研发台账尚未开放")
    stmt = select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_id)
    if lock or snapshot:
        stmt = stmt.with_for_update(read=snapshot)
    company = db.scalar(stmt)
    if company is None:
        raise HTTPException(404, "企业不存在")
    return company


def _month(value):
    try:
        return ledger.month_start(ledger.current_month() if value is None else value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _xlsx(content: bytes, filename: str):
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("")
def view_ledger(company_id: UUID, month: str | None = None,
                principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, snapshot=True)
    return ledger.view(db, company, _month(month), can_edit=principal.role in ledger.WRITE_ROLES,
                       can_review=principal.role in ledger.REVIEW_ROLES)


@router.get("/template")
def download_template(company_id: UUID, principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    _company(db, principal, company_id)
    return _xlsx(workbook.template(), "yance-rd-template.xlsx")


@router.get("/export")
def export_ledger(company_id: UUID, month: str | None = None,
                  principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, snapshot=True)
    view = ledger.view(db, company, _month(month), can_edit=False, can_review=False)
    return _xlsx(workbook.export_summary(view), f"yance-rd-{view['month']}.xlsx")


@router.post("/projects", status_code=201)
def create_project(company_id: UUID, data: ledger.ProjectData,
                   principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    project = ledger.save_project(db, company, data, actor=principal.user.id)
    identifier = str(project.id)
    db.commit()
    return {"id": identifier}


@router.put("/projects/{project_id}")
def edit_project(company_id: UUID, project_id: UUID, payload: ProjectUpdate,
                 principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    project = ledger.get_project(db, company, project_id)
    if payload.expected_updated_at != project.updated_at:
        raise HTTPException(409, "项目已被更新，请刷新")
    data = ledger.ProjectData.model_validate(payload.model_dump(exclude={"expected_updated_at"}))
    ledger.save_project(db, company, data, actor=principal.user.id, project=project)
    db.commit()
    return {"id": str(project_id)}


@router.post("/expenses", status_code=201)
def create_expense(company_id: UUID, data: ledger.ExpenseData,
                   principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    project = ledger.get_project(db, company, data.project_id)
    docs = ledger.active_sources(db, company)
    ledger.validate_expense(data, project, docs)
    row = ledger.save_expense(db, company, data, actor=principal.user.id, docs=docs)
    identifier = str(row.id)
    db.commit()
    return {"id": identifier}


@router.put("/expenses/{expense_id}")
def edit_expense(company_id: UUID, expense_id: UUID, payload: ExpenseUpdate,
                 principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    row = ledger.expense_by_id(db, company, expense_id)
    if payload.expected_updated_at != row.updated_at:
        raise HTTPException(409, "费用明细已被更新，请刷新")
    data = ledger.ExpenseData.model_validate(payload.model_dump(exclude={"expected_updated_at"}))
    project = ledger.get_project(db, company, data.project_id)
    docs = ledger.active_sources(db, company)
    ledger.validate_expense(data, project, docs)
    ledger.save_expense(db, company, data, actor=principal.user.id, docs=docs, expense=row)
    db.commit()
    return {"id": str(expense_id)}


@router.post("/expenses/{expense_id}/review")
def review_expense(company_id: UUID, expense_id: UUID, payload: ExpenseReview,
                   principal: Principal = Depends(reviewer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    row = ledger.expense_by_id(db, company, expense_id)
    if payload.expected_updated_at != row.updated_at and payload.status != row.status:
        raise HTTPException(409, "费用明细已被更新，请刷新")
    ledger.review_expense(db, company, row, payload.status, principal.user.id)
    db.commit()
    return {"id": str(expense_id), "status": payload.status}


@router.put("/staff")
def allocate_staff(company_id: UUID, data: ledger.StaffData,
                   principal: Principal = Depends(writer), db: Session = Depends(get_db)):
    company = _company(db, principal, company_id, lock=True)
    project = ledger.get_project(db, company, data.project_id)
    row = ledger.save_staff(db, company, project, data, actor=principal.user.id)
    identifier = str(row.id)
    db.commit()
    return {"id": identifier}


@router.post("/import")
def import_expenses(
    company_id: UUID, file: Annotated[UploadFile, File()], month: Annotated[str, Form()],
    confirmed_sha256: Annotated[str | None, Form(pattern=r"^[a-f0-9]{64}$")] = None,
    principal: Principal = Depends(writer), db: Session = Depends(get_db),
):
    company = _company(db, principal, company_id, lock=confirmed_sha256 is not None)
    output = workbook.import_batch(db, company, file.file.read(workbook.MAX_BYTES + 1), _month(month),
                                   actor=principal.user.id, digest=confirmed_sha256)
    if output["inserted"]:
        ledger.audit(db, company, principal.user.id, "expense_batch_imported", "company", company.id,
                     month=month, file_sha256=output["sha256"], inserted=output["inserted"])
        db.commit()
    return output
