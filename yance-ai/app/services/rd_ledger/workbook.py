"""Excel template, bounded import preview and formula-safe reconciliation export."""

import hashlib
import io
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models.models import Company, RDExpenseEntry
from app.services.documents.security import validate_office_archive
from app.services.rd_ledger import ledger

MAX_BYTES = 1024 * 1024
MAX_ROWS = 500
SHEET = "费用导入"
INPUT_LABELS = ("项目代码", "会计月份", "费用类别", "金额（元）", "凭证行号", "来源文件ID")
STATUSES = {"draft": "待客户确认", "confirmed": "已确认", "void": "已作废", "source_unavailable": "凭证失效"}
SOURCES = {"excel": "Excel", "manual": "手工"}


def write_row(sheet, values: Iterable):
    sheet.append(list(values))
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def excel_bytes(workbook) -> bytes:
    try:
        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()


def template() -> bytes:
    book = Workbook()
    rows = book.active
    rows.title = SHEET
    write_row(rows, INPUT_LABELS)
    rows.column_dimensions["A"].number_format = "@"
    rows.column_dimensions["E"].number_format = "@"
    notes = book.create_sheet("说明")
    write_row(notes, ["每批最多 500 行，项目代码、凭证行号使用文本。月份格式 YYYY-MM。"])
    write_row(notes, ["费用类别", " / ".join(ledger.CATEGORIES.values())])
    write_row(notes, ["Excel 导入的记录由客户复核。该模板记录原始归集金额。"])
    return excel_bytes(book)


def export_summary(view: dict) -> bytes:
    book = Workbook()
    summary = book.active
    summary.title = "月度汇总"
    write_row(summary, ["研发支出辅助账汇总表（待专家核实）", view["month"]])
    for key, label in (("recorded", "原始归集合计"), ("confirmed", "客户已确认"), ("pending", "待核对")):
        write_row(summary, [label, view["totals"][key]])
    for key, label in (("high_tech", "高企认定口径"), ("additional_deduction", "加计扣除口径")):
        write_row(summary, [label, "待核对", view["review"][key]["version"]])
    projects = {row["id"]: row["code"] for row in view["projects"]}
    sheet = book.create_sheet("费用明细")
    write_row(sheet, [*INPUT_LABELS, "录入来源", "确认状态"])
    for row in view["expenses"]:
        write_row(sheet, [projects[row["project_id"]], row["month"], ledger.CATEGORIES[row["category"]],
                          row["amount"], row["voucher_ref"], row["source_document_id"],
                          SOURCES[row["source"]], STATUSES[row["status"]]])
    staff = book.create_sheet("工时分摊")
    write_row(staff, ["项目代码", "会计月份", "人员内部代号", "分摊比例（%）"])
    for item in view["staff"]:
        write_row(staff, [projects[item["project_id"]], view["month"], item["staff_code"], item["percentage"]])
    return excel_bytes(book)


def _read_file(payload: bytes, projects: dict, month: date):
    if not payload or len(payload) > MAX_BYTES:
        raise HTTPException(413, "Excel 文件须小于或等于 1 MB")
    try:
        validate_office_archive(payload, ".xlsx")
        book = load_workbook(io.BytesIO(payload), read_only=True, data_only=False, keep_links=False)
    except Exception as exc:  # invalid archive/XML has multiple parser-specific exceptions
        raise HTTPException(422, "无法读取 Excel，请使用研发费用模板") from exc

    result = []
    labels = {value: key for key, value in ledger.CATEGORIES.items()}
    try:
        if SHEET not in book.sheetnames:
            raise HTTPException(422, "缺少费用导入工作表")
        sheet = book[SHEET]
        sheet.reset_dimensions()
        rows = sheet.iter_rows(min_row=1, max_col=len(INPUT_LABELS) + 1)
        if tuple(cell.value for cell in next(rows, ())) != (*INPUT_LABELS, None):
            raise HTTPException(422, "Excel 列名或顺序不匹配")
        for number, cells in enumerate(rows, start=2):
            if number > MAX_ROWS + 1:
                raise HTTPException(422, "每批最多 500 行")
            if all(cell.value in (None, "") for cell in cells):
                continue
            try:
                if any(cell.data_type in {"f", "e"} for cell in cells):
                    raise ValueError("请移除公式和 Excel 错误单元格")
                code, period, category, amount, voucher, document, extra = [cell.value for cell in cells]
                if extra is not None or not isinstance(code, str) or not isinstance(voucher, str):
                    raise ValueError("项目代码与凭证行号须为文本，且不含模板以外的列")
                if isinstance(period, datetime):
                    period = period.strftime("%Y-%m")
                if period != month.strftime("%Y-%m"):
                    raise ValueError("该行月份与当前选择的会计月份不同")
                project = projects.get(code.strip().upper())
                if not project:
                    raise ValueError("项目代码不属于当前企业")
                data = ledger.ExpenseData(
                    project_id=project.id, month=period, category=labels.get(category, category),
                    amount=str(amount) if isinstance(amount, (int, float, Decimal)) and not isinstance(amount, bool) else amount,
                    voucher_ref=voucher, source_document_id=document or None,
                )
                result.append((number, data, project, None))
            except ValidationError:
                result.append((number, None, None, "请核对月份、类别、金额、凭证行号或来源文件 ID"))
            except (TypeError, ValueError) as exc:
                result.append((number, None, None, str(exc)))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Excel 内容无法解析") from exc
    finally:
        book.close()
    return result


def import_batch(db: Session, company: Company, raw: bytes, month: date, *, digest: str | None, actor) -> dict:
    checksum = hashlib.sha256(raw).hexdigest()
    if digest and digest != checksum:
        raise HTTPException(409, "文件已改变，请重新预检")
    projects = {row.code: row for row in db.scalars(ledger.project_query(company))}
    docs = ledger.active_sources(db, company)
    existing = {
        (row.project_id, row.month, row.category, row.voucher_ref): row
        for row in db.scalars(ledger.company_entries(RDExpenseEntry, company).where(RDExpenseEntry.month == month))
    }
    ready, results, seen = [], [], set()
    for number, data, project, issue in _read_file(raw, projects, month):
        status = "error" if issue else "ready"
        if data is not None:
            key = ledger.expense_key(data)
            if key in seen:
                status, issue = "error", "本文件存在重复凭证行"
            else:
                try:
                    ledger.validate_expense(data, project, docs)
                except HTTPException as exc:
                    status, issue = "error", str(exc.detail)
                if not issue and (old := existing.get(key)):
                    if (old.amount == data.amount and old.source_document_id == data.source_document_id
                            and old.status != "void" and ledger.source_is_current(old, docs)):
                        status = "unchanged"
                    else:
                        status, issue = "error", "已有同凭证行且内容不同，请逐项更正"
                if status == "ready":
                    ready.append(data)
                seen.add(key)
        results.append({"row": number, "status": status, "message": issue})
    can_commit = bool(results) and all(row["status"] != "error" for row in results)
    if digest and not can_commit:
        raise HTTPException(409, detail={"code": "rd_import_invalid", "message": "请修正错误行并再次预检", "rows": results})
    if digest:
        for data in ready:
            ledger.save_expense(db, company, data, actor=actor, docs=docs, imported=True)
    return {"sha256": checksum, "can_commit": can_commit, "rows": results, "inserted": len(ready) if digest else 0}
