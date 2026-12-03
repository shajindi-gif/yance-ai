"""Company-scoped monthly RD records. Amounts and apportionment use Decimal."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import (
    Company,
    Document,
    RDExpenseEntry,
    RDProject,
    RDStaffAllocation,
    UserRole,
)
from app.services.enterprise.audit import record_audit
from app.services.qualifications.checkup import CHINA_TIME
from app.services.qualifications.evidence import USABLE_DOCUMENT
from app.services.rd_ledger.review import pending_review

FLAG = "rd_ledger"
WRITE_ROLES = (UserRole.owner, UserRole.admin, UserRole.member)
REVIEW_ROLES = (UserRole.owner, UserRole.admin)
ZERO = Decimal("0.00")
CATEGORIES = {
    "personnel": "人员", "materials": "材料及直接投入", "depreciation": "设备折旧",
    "amortization": "无形资产摊销", "commissioned": "委托研发", "other": "其他",
}


def _decimal_input(value):
    if isinstance(value, (float, bool)):
        raise ValueError("使用精确金额文本，例如 12.30")
    return value


Money = Annotated[Decimal, BeforeValidator(_decimal_input), Field(allow_inf_nan=False, max_digits=14, decimal_places=2)]
Percent = Annotated[Decimal, BeforeValidator(_decimal_input), Field(ge=0, le=100, allow_inf_nan=False, decimal_places=2)]


def current_month() -> str:
    return datetime.now(CHINA_TIME).strftime("%Y-%m")


def month_start(month: str) -> date:
    try:
        result = date.fromisoformat(f"{month}-01")
    except ValueError as exc:
        raise ValueError("月份格式须为 YYYY-MM") from exc
    if not 1900 <= result.year <= 2199:
        raise ValueError("月份须位于 1900 至 2199 年")
    return result


class LedgerInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def safe_text(cls, value):
        if isinstance(value, str) and any(ord(char) < 32 and char not in "\t\n\r" for char in value):
            raise ValueError("字段含无效控制字符")
        return value


class ProjectData(LedgerInput):
    code: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
    name: str = Field(min_length=1, max_length=200)
    started_on: date
    ended_on: date | None = None
    budget: Money | None = Field(default=None, ge=0)
    status: Literal["planned", "active", "completed", "paused"]
    description: str | None = Field(default=None, max_length=1200)

    @model_validator(mode="after")
    def valid_dates(self):
        if self.ended_on and self.ended_on < self.started_on:
            raise ValueError("结束日期不得早于开始日期")
        return self


class MonthlyData(LedgerInput):
    project_id: UUID
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")

    @field_validator("month")
    @classmethod
    def valid_month(cls, value):
        month_start(value)
        return value


class ExpenseData(MonthlyData):
    category: Literal["personnel", "materials", "depreciation", "amortization", "commissioned", "other"]
    amount: Money = Field(gt=0)
    voucher_ref: str = Field(min_length=1, max_length=120)
    source_document_id: UUID | None = None

    @field_validator("voucher_ref")
    @classmethod
    def valid_voucher(cls, value: str):
        if any(ord(char) < 32 for char in value):
            raise ValueError("凭证编号或行号含无效字符")
        return value


class StaffData(MonthlyData):
    staff_code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{1,23}$")
    percentage: Percent


def project_query(company: Company):
    return select(RDProject).where(RDProject.company_id == company.id, RDProject.tenant_id == company.tenant_id)


def company_entries(model, company: Company):
    return select(model).join(
        RDProject, (RDProject.id == model.project_id) & (RDProject.tenant_id == model.tenant_id),
    ).where(RDProject.company_id == company.id, RDProject.tenant_id == company.tenant_id)


def get_project(db: Session, company: Company, project_id: UUID) -> RDProject:
    project = db.scalar(project_query(company).where(RDProject.id == project_id))
    if project is None:
        raise HTTPException(404, "该企业没有对应的研发项目")
    return project


def expense_by_id(db: Session, company: Company, expense_id: UUID) -> RDExpenseEntry:
    expense = db.scalar(company_entries(RDExpenseEntry, company).where(RDExpenseEntry.id == expense_id))
    if expense is None:
        raise HTTPException(404, "费用明细不存在")
    return expense


def audit(db: Session, company: Company, actor: UUID, action: str, resource: str, identifier: UUID, **details):
    record_audit(db, tenant_id=company.tenant_id, actor_user_id=actor, action=f"rd_ledger.{action}",
                 resource_type=resource, resource_id=str(identifier),
                 details={"company_id": str(company.id), **details})


def save_project(db: Session, company: Company, data: ProjectData, *, actor: UUID, project: RDProject | None = None):
    code = data.code.upper()
    duplicate = db.scalar(project_query(company).where(RDProject.code == code))
    if duplicate and (project is None or duplicate.id != project.id):
        raise HTTPException(409, "该企业已有相同项目代码")
    action = "project_updated" if project else "project_created"
    if project:
        for model in (RDExpenseEntry, RDStaffAllocation):
            outside = select(model.id).where(
                model.project_id == project.id, model.tenant_id == company.tenant_id,
            )
            start = data.started_on.replace(day=1)
            end = data.ended_on.replace(day=1) if data.ended_on else None
            condition = model.month < start
            if end:
                condition |= model.month > end
            if db.scalar(outside.where(condition).limit(1)):
                raise HTTPException(409, "项目期间变更会排除已有台账明细")
    else:
        project = RDProject(company_id=company.id, tenant_id=company.tenant_id)
    for key, value in data.model_dump().items():
        setattr(project, key, value)
    project.code = code
    db.add(project)
    db.flush()
    audit(db, company, actor, action, "rd_project", project.id)
    return project


def documents_query(company: Company):
    return select(Document.id, Document.filename, Document.checksum_sha256).where(
        Document.company_id == company.id, Document.tenant_id == company.tenant_id, *USABLE_DOCUMENT,
    )


def active_sources(db: Session, company: Company) -> dict:
    return {row.id: row for row in db.execute(documents_query(company))}


def validate_month(project: RDProject, month: date):
    if month < project.started_on.replace(day=1) or (project.ended_on and month > project.ended_on.replace(day=1)):
        raise HTTPException(422, "会计月份须位于项目存续月份内")


def validate_expense(data: ExpenseData, project: RDProject, docs: dict) -> None:
    validate_month(project, month_start(data.month))
    if data.source_document_id and data.source_document_id not in docs:
        raise HTTPException(404, "该企业没有可用的对应凭证")


def expense_key(data: ExpenseData) -> tuple:
    return data.project_id, month_start(data.month), data.category, data.voucher_ref


def expense_lookup(db: Session, company: Company, data: ExpenseData):
    project, month, category, voucher = expense_key(data)
    return db.scalar(company_entries(RDExpenseEntry, company).where(
        RDExpenseEntry.project_id == project, RDExpenseEntry.month == month,
        RDExpenseEntry.category == category, RDExpenseEntry.voucher_ref == voucher,
    ))


def save_expense(
    db: Session, company: Company, data: ExpenseData, *, actor: UUID, docs: dict,
    expense: RDExpenseEntry | None = None, imported: bool = False,
):
    if not imported:
        duplicate = expense_lookup(db, company, data)
        if duplicate and (not expense or duplicate.id != expense.id):
            raise HTTPException(409, "相同项目、月份、类别和凭证行已登记")
    prior = None
    if expense:
        if expense.status == "void":
            raise HTTPException(409, "已作废的记录不能修改")
        prior = {"amount": money(expense.amount), "status": expense.status, "month": expense.month.isoformat()}
    else:
        expense = RDExpenseEntry(tenant_id=company.tenant_id, source="excel" if imported else "manual")
    for field, value in data.model_dump(exclude={"month"}).items():
        setattr(expense, field, value)
    expense.month = month_start(data.month)
    expense.status = "draft"
    expense.confirmed_at = None
    expense.confirmed_by = None
    expense.source_checksum = docs[data.source_document_id].checksum_sha256 if data.source_document_id else None
    db.add(expense)
    db.flush()
    if not imported:
        audit(db, company, actor, "expense_updated" if prior else "expense_created", "rd_expense", expense.id, previous=prior)
    return expense


def source_is_current(expense: RDExpenseEntry, docs: dict) -> bool:
    if expense.source_document_id is None:
        return expense.source_checksum is None
    doc = docs.get(expense.source_document_id)
    return doc is not None and doc.checksum_sha256 == expense.source_checksum


def review_expense(db: Session, company: Company, expense: RDExpenseEntry, status: str, actor: UUID):
    if expense.status == status:
        return
    if expense.status == "void":
        raise HTTPException(409, "已作废的记录不能确认")
    if status == "confirmed" and not source_is_current(expense, active_sources(db, company)):
        raise HTTPException(409, "凭证已失效，请更正明细后再确认")
    expense.status = status
    expense.confirmed_by = actor if status == "confirmed" else None
    expense.confirmed_at = datetime.now(UTC) if status == "confirmed" else None
    audit(db, company, actor, f"expense_{status}", "rd_expense", expense.id)


def save_staff(db: Session, company: Company, project: RDProject, data: StaffData, *, actor: UUID):
    month = month_start(data.month)
    validate_month(project, month)
    code = data.staff_code.upper()
    query = company_entries(RDStaffAllocation, company).where(
        RDStaffAllocation.month == month, RDStaffAllocation.staff_code == code,
    )
    records = list(db.scalars(query))
    other = sum((row.percentage for row in records if row.project_id != data.project_id), ZERO)
    if other + data.percentage > 100:
        raise HTTPException(409, "同一人员代号在本企业当月的跨项目分摊合计不得超过 100%")
    row = next((item for item in records if item.project_id == project.id), None)
    if row is None:
        row = RDStaffAllocation(
            tenant_id=company.tenant_id, project_id=project.id, month=month, staff_code=code,
        )
    row.percentage = data.percentage
    db.add(row)
    db.flush()
    audit(db, company, actor, "staff_allocated", "rd_staff_allocation", row.id,
          month=data.month, percentage=money(data.percentage))
    return row


def money(amount: Decimal) -> str:
    return f"{amount:.2f}"


def view(db: Session, company: Company, month: date, *, can_edit: bool, can_review: bool) -> dict:
    projects = list(db.scalars(project_query(company).order_by(RDProject.code)))
    entries = list(db.scalars(company_entries(RDExpenseEntry, company).where(
        RDExpenseEntry.month == month,
    ).order_by(RDExpenseEntry.created_at, RDExpenseEntry.id)))
    staff = list(db.scalars(company_entries(RDStaffAllocation, company).where(
        RDStaffAllocation.month == month,
    ).order_by(RDStaffAllocation.staff_code, RDStaffAllocation.project_id)))
    docs = active_sources(db, company)
    totals = {"recorded": ZERO, "confirmed": ZERO, "pending": ZERO}
    serialized = []
    for entry in entries:
        status = entry.status
        valid_source = source_is_current(entry, docs)
        if status == "confirmed" and not valid_source:
            status = "source_unavailable"
        if status != "void":
            totals["recorded"] += entry.amount
            totals["confirmed" if status == "confirmed" else "pending"] += entry.amount
        serialized.append({
            "id": str(entry.id), "project_id": str(entry.project_id), "month": month.strftime("%Y-%m"),
            "category": entry.category, "amount": money(entry.amount), "voucher_ref": entry.voucher_ref,
            "source": entry.source, "status": status, "updated_at": entry.updated_at,
            "source_document_id": str(entry.source_document_id) if entry.source_document_id and valid_source else None,
        })
    return {
        "month": month.strftime("%Y-%m"), "can_edit": can_edit, "can_review": can_review,
        "categories": CATEGORIES, "totals": {label: money(value) for label, value in totals.items()},
        "review": pending_review(), "documents": [{"id": str(row.id), "label": row.filename} for row in docs.values()] if can_edit else [],
        "projects": [
            {"id": str(p.id), "code": p.code, "name": p.name, "started_on": p.started_on, "ended_on": p.ended_on,
             "budget": money(p.budget) if p.budget is not None else None, "status": p.status,
             "description": p.description, "updated_at": p.updated_at}
            for p in projects
        ],
        "expenses": serialized,
        "staff": [
            {"id": str(a.id), "project_id": str(a.project_id), "staff_code": a.staff_code, "percentage": money(a.percentage)}
            for a in staff
        ],
    }
