"""Bounded Excel import and formula-safe workbook exports for the IP register."""

import hashlib
import io
from datetime import datetime

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models.models import Company
from app.services.documents.security import DocumentIngestionError, validate_office_archive
from app.services.ip_register.register import (
    ACQUISITION_LABELS,
    KIND_LABELS,
    STATUS_LABELS,
    AssetData,
    asset_data,
    available_options,
    existing_register,
    number_key,
    save_asset,
    sources_match,
    validate_references,
)

SHEET = "知识产权台账"
MAX_ROWS = 500
MAX_BYTES = 1024 * 1024
COLUMNS = {
    "kind": "类别", "number": "编号（文本）", "title": "名称", "status": "状态",
    "acquisition": "取得方式", "filed_on": "申请日期", "granted_on": "授权日期",
    "expires_on": "到期日期", "next_fee_due_on": "下次年费日期",
    "source_document_id": "来源文件ID", "products": "关联产品（每行一个）",
}
LABELS = {"kind": KIND_LABELS, "status": STATUS_LABELS, "acquisition": ACQUISITION_LABELS}


def _write_row(sheet, values) -> None:
    sheet.append(list(values))
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def build_workbook(rows: list[dict]) -> bytes:
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.title = SHEET
        sheet.freeze_panes = "D2"
        _write_row(sheet, COLUMNS.values())
        for row in rows:
            formatted = []
            for field in COLUMNS:
                value = row.get(field)
                if field == "products":
                    value = "\n".join(value or [])
                elif field in LABELS:
                    value = LABELS[field].get(value, "")
                elif value is not None:
                    value = str(value)
                formatted.append(value)
            _write_row(sheet, formatted)
        sheet.column_dimensions["B"].width = 27
        sheet.column_dimensions["B"].number_format = "@"
        sheet.column_dimensions["C"].width = 34
        help_sheet = workbook.create_sheet("填写说明")
        _write_row(help_sheet, ["每批最多 500 行，使用工作表“知识产权台账”。按文本填写编号并保留前导零。"])
        _write_row(help_sheet, ["日期使用 YYYY-MM-DD。直接填写已确认日期，空白表示未提供。"])
        for field, labels in LABELS.items():
            _write_row(help_sheet, [COLUMNS[field], " / ".join(labels.values())])
        _write_row(help_sheet, ["文件 ID 选填，须是本企业已完成解析的文件。按现有企业资料中的名称关联产品。"])
        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()


def _parse_row(cells) -> AssetData:
    if any(cell.data_type in {"f", "e"} for cell in cells):
        raise ValueError("请用实际值填写，移除公式和 Excel 错误单元格")
    if cells[-1].value is not None:
        raise ValueError("存在额外列，请使用台账模板")
    values = {key: cell.value for key, cell in zip(COLUMNS, cells, strict=False)}
    if not isinstance(values["number"], str):
        raise ValueError("编号须按文本填写，以保留前导零")
    for key, labels in LABELS.items():
        if isinstance(values[key], str):
            values[key] = {label: value for value, label in labels.items()}.get(values[key].strip(), values[key].strip())
    for key in ("filed_on", "granted_on", "expires_on", "next_fee_due_on"):
        if isinstance(values[key], datetime):
            values[key] = values[key].date()
        elif values[key] is not None and not isinstance(values[key], str):
            raise ValueError("日期须为 Excel 日期或 YYYY-MM-DD 文本")
    products = values.pop("products")
    if products is not None and not isinstance(products, str):
        raise ValueError("产品须按名称填写")
    return AssetData.model_validate({
        **{key: value for key, value in values.items() if value not in (None, "")},
        "products": [line.strip() for line in (products or "").splitlines() if line.strip()],
    })


def workbook_rows(raw: bytes):
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(413, "Excel 文件须小于或等于 1 MB")
    try:
        validate_office_archive(raw, ".xlsx")
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    except (DocumentIngestionError, ValueError, OSError, KeyError, TypeError) as exc:
        raise HTTPException(422, "无法读取 Excel，请使用台账模板重试") from exc
    results = []
    try:
        if SHEET not in workbook.sheetnames:
            raise HTTPException(422, "缺少“知识产权台账”工作表")
        worksheet = workbook[SHEET]
        worksheet.reset_dimensions()
        rows = worksheet.iter_rows(min_row=1, max_col=len(COLUMNS) + 1)
        headers = next(rows, ())
        if tuple(cell.value for cell in headers) != (*COLUMNS.values(), None):
            raise HTTPException(422, "Excel 列名或顺序不匹配，请下载最新模板")
        for row_number, cells in enumerate(rows, start=2):
            if row_number > MAX_ROWS + 1:
                raise HTTPException(422, "台账工作表最多 500 行数据")
            if all(cell.value in (None, "") for cell in cells):
                continue
            try:
                results.append((row_number, _parse_row(cells), None))
            except ValidationError as exc:
                issues = exc.errors(include_input=False, include_context=False, include_url=False)
                fields = "、".join(COLUMNS.get(item["loc"][0], "记录") if item["loc"] else "日期或字段" for item in issues)
                results.append((row_number, None, f"请核对{fields}"))
            except ValueError as exc:
                results.append((row_number, None, str(exc)))
    except HTTPException:
        raise
    except Exception as exc:  # malformed spreadsheet XML may fail during lazy cell iteration
        raise HTTPException(422, "Excel 内容无法解析，请使用台账模板重试") from exc
    finally:
        workbook.close()
    return results


def import_batch(db: Session, company: Company, payload: bytes, *, actor, confirmed_sha256: str | None) -> dict:
    digest = hashlib.sha256(payload).hexdigest()
    if confirmed_sha256 and digest != confirmed_sha256:
        raise HTTPException(409, "文件已改变，请重新预检")
    products, docs = available_options(db, company)
    records, associations = existing_register(db, company)
    existing = {(item.kind, item.number_key): item for item in records}
    accepted, results, seen = [], [], set()
    for row, data, issue in workbook_rows(payload):
        status = "error" if issue else "ready"
        if data is not None:
            key = (data.kind, number_key(data.number))
            if key in seen:
                status, issue = "error", "文件中已出现同类别和编号"
            else:
                try:
                    validate_references(data, products, docs)
                except HTTPException as exc:
                    status, issue = "error", str(exc.detail)
                if old := existing.get(key):
                    saved = asset_data(old, sorted(associations[old.id]))
                    incoming = data.model_dump()
                    incoming["products"] = sorted(incoming["products"])
                    if not issue and saved == incoming and sources_match(old, docs):
                        status = "unchanged"
                    elif not issue:
                        status, issue = "error", "台账已有同编号且内容不同，请逐项核对"
                if status == "ready":
                    accepted.append(data)
                seen.add(key)
        results.append({"row": row, "status": status, "message": issue})
    can_commit = bool(results) and all(item["status"] != "error" for item in results)
    if confirmed_sha256 and not can_commit:
        raise HTTPException(409, detail={"code": "ip_import_invalid", "message": "预检未通过，请核对错误行", "rows": results})
    if confirmed_sha256:
        for item in accepted:
            save_asset(db, company, item, actor=actor, documents=docs, check_duplicate=False)
    return {"sha256": digest, "rows": results, "can_commit": can_commit,
            "inserted": len(accepted) if confirmed_sha256 else 0}
