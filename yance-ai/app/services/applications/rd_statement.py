"""Deterministic, source-pinned R&D statement and consistency check."""

import hashlib
import re
import unicodedata
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.models.models import (
    ApplicationArtifact,
    Document,
    DocumentContent,
    DocumentFactCandidate,
    RDProject,
)
from app.services.applications.artifacts import RD_STATEMENT_KIND, content_checksum
from app.services.applications.workspace import readiness, workspace_fingerprint, workspace_records
from app.services.qualifications.evidence import USABLE_DOCUMENT

FLAG = "rd_statement_v2"
KIND = RD_STATEMENT_KIND
METHOD = "deterministic-rd-statement-v2"
FIELDS = ("annual_revenue", "founded_date")
REVENUE = re.compile(
    r"((?:19|20)\d{2})\s*年度(?:营业收入|营收)\s*:\s*"
    r"((?:\d{1,16}|\d{1,3}(?:,\d{3}){1,5})(?:\.\d{1,4})?)\s*(亿元|万元|元)"
)
FOUNDED = re.compile(r"(?:成立日期|成立时间)\s*:\s*(\d{4})[年-](\d{1,2})[月-](\d{1,2})日?")


def parse_fact(field, line):
    line = unicodedata.normalize("NFKC", line.strip())
    if field == "annual_revenue" and (match := REVENUE.fullmatch(line)):
        year, amount, unit = match.groups()
        normalized = Decimal(amount.replace(",", "")) * {"元": 1, "万元": 10_000, "亿元": 100_000_000}[unit]
        return "年度营业收入", year, normalized
    if field == "founded_date" and (match := FOUNDED.fullmatch(line)):
        try:
            return "成立日期", "企业存续", date(*(int(value) for value in match.groups()))
        except ValueError:
            return None
    return None


def project_options(application):
    return select(RDProject).where(
        RDProject.tenant_id == application.tenant_id, RDProject.company_id == application.company_id,
    )


def latest(db, application):
    return db.scalar(select(ApplicationArtifact).where(
        ApplicationArtifact.tenant_id == application.tenant_id,
        ApplicationArtifact.application_id == application.id, ApplicationArtifact.artifact_type == KIND,
    ).order_by(ApplicationArtifact.version.desc()).limit(1))


def _plain_value(value):
    return format(value.normalize(), "f") if isinstance(value, Decimal) else str(value)


def confirmed_document_input(db, application, records):
    linked = {link.document_id for link in records["links"] if link.status == "linked"}
    docs = {doc.id: doc for doc in records["documents"] if doc.id in linked
            and doc.company_id == application.company_id}
    facts = db.execute(select(DocumentFactCandidate, DocumentContent).join(
        Document, Document.id == DocumentFactCandidate.document_id,
    ).join(DocumentContent, DocumentContent.document_id == Document.id).where(
        Document.id.in_(docs), Document.tenant_id == application.tenant_id,
        Document.company_id == application.company_id, *USABLE_DOCUMENT,
        DocumentContent.tenant_id == application.tenant_id,
        DocumentFactCandidate.company_id == application.company_id,
        DocumentFactCandidate.tenant_id == application.tenant_id,
        DocumentFactCandidate.status == "accepted", DocumentFactCandidate.reviewed_at.is_not(None),
        DocumentFactCandidate.field_key.in_(FIELDS),
    ).order_by(DocumentFactCandidate.id).limit(101)).all()
    if len(facts) > 100:
        return [], ["待核对资料超过本批处理上限，请缩小关联材料范围。"]
    accepted, gaps = [], []
    for fact, source in facts:
        doc = docs[fact.document_id]
        position = fact.source_locator_json or {}
        start, end = position.get("character_start"), position.get("character_end")
        valid_offset = type(start) is int and type(end) is int and 0 <= start < end <= len(source.text)
        if (not valid_offset or hashlib.sha256(source.text.encode()).hexdigest() != source.text_sha256
                or source.text[start:end] not in fact.evidence_excerpt):
            gaps.append(f"{doc.filename} 的原文定位不可验证")
            continue
        before = source.text.rfind("\n", 0, start) + 1
        after = source.text.find("\n", start)
        after = len(source.text) if after < 0 else after
        line = source.text[before:after]
        parsed = parse_fact(fact.field_key, line) if end <= after and len(line) <= 240 else None
        reviewed = (fact.value_json or {}).get("value")
        if not parsed or not _value_matches(parsed[2], reviewed):
            gaps.append(f"{doc.filename} 缺少明确期间、单位或与确认事实一致的原文")
            continue
        label, period, value = parsed
        accepted.append({
            "metric": label, "period": period, "value": _plain_value(value),
            "unit": "元" if isinstance(value, Decimal) else "日期",
            "source": doc.filename, "document_id": str(doc.id), "candidate_id": str(fact.id),
            "quote": line.strip(), "start": before, "end": after, "sha256": source.text_sha256,
            "file_sha256": doc.checksum_sha256,
        })
    return accepted, gaps


def _value_matches(value, reviewed):
    if isinstance(value, date):
        return reviewed == value.isoformat()
    if type(reviewed) not in (str, float, int):
        return False
    try:
        return Decimal(str(reviewed)) == value
    except ArithmeticError:
        return False


def _evidence(records):
    version = records["policy_version"]
    if not version or hashlib.sha256((version.content or "").encode()).hexdigest() != version.content_sha256:
        return []
    return [{
        "source_title": item.source_title, "source_url": item.source_url, "article": item.article,
        "quote": item.quote, "verified": True, "policy_version_id": str(version.id),
        "start": item.quote_start, "end": item.quote_end, "sha256": version.content_sha256,
    } for item in records["evidence"] if item.verified and item.quote
        and item.policy_version_id == version.id and item.quote_start is not None and item.quote_end is not None
        and 0 <= item.quote_start < item.quote_end <= len(version.content)
        and version.content[item.quote_start:item.quote_end] == item.quote]


def fact_conflicts(facts):
    groups = defaultdict(list)
    for fact in facts:
        groups[(fact["metric"], fact["period"], fact["unit"])].append(fact)
    return [{"metric": metric, "period": period, "sources": rows}
                 for (metric, period, _), rows in groups.items() if len({row["value"] for row in rows}) > 1]


def compute(db, application, project):
    records = workspace_records(db, application)
    company, profile = records["company"], records["profile"]
    accepted, gaps = confirmed_document_input(db, application, records)
    evidence = _evidence(records)
    blockers = list(readiness(records)["blockers"]) + gaps
    if not profile:
        blockers.append("缺少已发布的企业画像")
    if not accepted:
        blockers.append("需关联并确认至少一项可定位的企业材料事实")
    if not evidence:
        blockers.append("缺少有哈希和精确位置的政策原文")
    profile_date = (profile.snapshot_json or {}).get("founded_date") if profile else None
    if profile_date:
        accepted.append({"metric": "成立日期", "period": "企业存续", "unit": "日期", "value": profile_date,
                         "source": f"已发布企业画像 v{profile.version}", "profile_version_id": str(profile.id)})
    conflicts = fact_conflicts(accepted)
    statements = [
        {"title": "研发项目", "description": project.name, "status": "企业研发台账"},
        {"title": "项目开始日期", "description": project.started_on.isoformat(), "status": "企业研发台账"},
    ]
    if project.ended_on:
        statements.append({"title": "项目结束日期", "description": project.ended_on.isoformat(), "status": "企业研发台账"})
    if project.description:
        statements.append({"title": "研发项目说明", "description": project.description, "status": "企业登记原文"})
    statements.extend({
        "title": f'{fact["metric"]} · {fact["period"]}', "description": f'{fact["value"]} {fact["unit"]} · {fact["source"]}',
        "status": fact.get("quote", "企业画像已发布"),
    } for fact in accepted)
    content = {
        "schema_version": KIND, "title": "研发项目说明", "company_name": company.name if company and profile else "",
        "executive_summary": "按企业研发台账及已复核材料整理。事实以附件原文及复核记录为据。",
        "disclaimer": "由客户或其授权团队复核。文件用于准备申报材料，资格与申报结论以主管部门为准。",
        "requirements": statements, "facts": accepted, "evidence": evidence,
        "conflicts": conflicts, "blockers": list(dict.fromkeys(blockers)),
        "project": {"id": str(project.id), "code": project.code, "name": project.name},
    }
    basis = {"contract": METHOD, "rd_project_id": str(project.id), "workspace_fingerprint": workspace_fingerprint(records),
             "basis_sha256": content_checksum(content)}
    return content, basis
