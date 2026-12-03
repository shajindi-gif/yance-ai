"""Local-only evidence retrieval with revocable source references."""

import hashlib
import re
from uuid import UUID

from sqlalchemy import or_, select

from app.models.models import Document, DocumentChunk, DocumentContent, Policy, PolicyVersion
from app.services.funding.pipeline import published_profile
from app.services.policies.applicability import policy_context_blocking_issues
from app.services.qualifications.checkup import run_checkup
from app.services.qualifications.evidence import USABLE_DOCUMENT

FLAG = "workspace_evidence_answers"
MARKER = "e8_source_reference"
UNAVAILABLE = "历史依据已失效或无权读取，请重新提问。"
SAVED = "已保存本次核对的引用。查看引用时将重新验证来源。"
INSUFFICIENT = "没有找到依据。可尝试输入文件中的专有名称、编号或政策名称。"
ROLES = {"owner", "admin", "member"}
QUALIFICATION_WORDS = ("资格", "能否", "能不能", "是否符合", "不符合", "能申报", "能报", "能申请", "符合", "可以申请", "可以申报", "认定条件", "申报条件")
TARGETS = {
    "high_tech": ("高新技术企业", "高企"),
    "tech_sme": ("科技型中小企业", "科小"),
    "specialized_sme": ("专精特新中小企业", "专精特新"),
}


def _terms(question):
    text = question[:180].lower()
    terms = re.findall(r"[a-z0-9][a-z0-9._-]{2,47}", text)
    for phrase in re.findall(r"[\u3400-\u9fff]{4,}", text):
        terms.extend(phrase[index:index + 4] for index in range(len(phrase) - 3))
    return list(dict.fromkeys(terms))[:40]


def related(question, passage):
    text = passage.lower()
    return any(
        bool(re.search(r"(?<![\w.-])" + re.escape(term) + r"(?![\w.-])", text, flags=re.ASCII))
        if term.isascii() else term in text
        for term in _terms(question)
    )


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _docs(company, *, with_text=True):
    fields = (Document, DocumentChunk, DocumentContent) if with_text else (DocumentChunk.id, DocumentChunk.content)
    return select(*fields).select_from(Document).join(
        DocumentChunk, (DocumentChunk.document_id == Document.id) & (DocumentChunk.tenant_id == Document.tenant_id)
    ).join(
        DocumentContent, (DocumentContent.document_id == Document.id) & (DocumentContent.tenant_id == Document.tenant_id)
    ).where(Document.tenant_id == company.tenant_id, Document.company_id == company.id, *USABLE_DOCUMENT)


def _citation(pin, index, conversation, title, text, **extra):
    return {
        "index": index, "source_type": pin["kind"], "title": title, "policy_quote": text,
        "char_start": pin["offset"], "char_end": pin["offset"] + pin["length"],
        "source_sha256": pin["sha256"], "conversation_id": str(conversation), **extra,
    }


def material_pins(db, company, question, *, limit):
    terms = _terms(question)
    if not terms:
        return []
    initial = db.execute(_docs(company, with_text=False).where(or_(*[
        DocumentChunk.content.icontains(term, autoescape=True) for term in terms
    ])).order_by(DocumentChunk.created_at.desc(), DocumentChunk.id).limit(60)).all()
    requests = {}
    for chunk_id, content in initial:
        for match in re.finditer(r"[^\n。；！？]+[。；！？]?", content):
            quote = match.group().strip()
            if 4 <= len(quote) <= 480 and related(question, quote):
                requests[chunk_id] = (match.start() + len(match.group()) - len(match.group().lstrip()), quote)
                break
        if len(requests) >= 2 * limit:
            break
    if not requests:
        return []
    pins, seen = [], set()
    rows = db.execute(_docs(company).where(DocumentChunk.id.in_(requests))).all()
    rows = {chunk.id: (doc, chunk, source) for doc, chunk, source in rows}
    for chunk_id, (relative, quote) in requests.items():
        if chunk_id not in rows:
            continue
        doc, chunk, source = rows[chunk_id]
        start, end = chunk.character_start, chunk.character_end
        segment = source.text[start:end]
        offset = start + len(segment) - len(segment.lstrip()) + relative
        fingerprint = (doc.id, digest(quote))
        if (digest(source.text) != source.text_sha256 or digest(chunk.content) != chunk.content_sha256
                or segment.strip() != chunk.content or source.text[offset:offset + len(quote)] != quote
                or fingerprint in seen):
            continue
        seen.add(fingerprint)
        pins.append({
            "marker": MARKER, "kind": "document", "document_id": str(doc.id), "chunk_id": str(chunk.id),
            "file_sha256": doc.checksum_sha256, "sha256": source.text_sha256, "chunk_sha256": chunk.content_sha256,
            "offset": offset, "length": len(quote), "quote_sha256": digest(quote),
        })
        if len(pins) >= limit:
            break
    return pins


def _exact_slice(text, pin):
    start = pin["offset"]
    end = start + pin["length"]
    if not 0 <= start < end <= len(text) or end - start > 1200:
        return None
    quote = text[start:end]
    return quote if digest(quote) == pin["quote_sha256"] else None


def policy_pin(db, company, source):
    version = db.get(PolicyVersion, UUID(source["version_id"]))
    if not version or version.tenant_id not in (None, company.tenant_id):
        return None
    text = source["policy_quote"]
    return {
        "marker": MARKER, "kind": "policy", "policy_id": str(version.policy_id), "version_id": str(version.id),
        "sha256": version.content_sha256, "offset": source["char_start"], "length": len(text),
        "quote_sha256": digest(text),
    }


def resolve(db, company, pins, conversation):
    citations = []
    for pin in pins:
        if pin.get("marker") != MARKER:
            return []
        if pin["kind"] == "document":
            row = db.execute(_docs(company).where(
                Document.id == UUID(pin["document_id"]), DocumentChunk.id == UUID(pin["chunk_id"]),
                Document.checksum_sha256 == pin["file_sha256"], DocumentContent.text_sha256 == pin["sha256"],
                DocumentChunk.content_sha256 == pin["chunk_sha256"],
            )).one_or_none()
            if not row:
                return []
            doc, chunk, source = row
            quote = _exact_slice(source.text, pin)
            if (not quote or digest(source.text) != source.text_sha256
                    or digest(chunk.content) != chunk.content_sha256
                    or not chunk.character_start <= pin["offset"] < pin["offset"] + pin["length"] <= chunk.character_end):
                return []
            citations.append(_citation(pin, len(citations) + 1, conversation, doc.filename, quote, document_id=str(doc.id)))
        elif pin["kind"] == "policy":
            policy = db.get(Policy, UUID(pin["policy_id"]))
            latest = db.scalar(select(PolicyVersion).where(
                PolicyVersion.policy_id == UUID(pin["policy_id"]),
                or_(PolicyVersion.tenant_id.is_(None), PolicyVersion.tenant_id == company.tenant_id),
            ).order_by(PolicyVersion.version.desc()).limit(1))
            if (not policy or policy.tenant_id not in (None, company.tenant_id) or not latest
                    or str(latest.id) != pin["version_id"] or latest.content_sha256 != pin["sha256"]
                    or policy.quality_deliverable is False or digest(latest.content or "") != pin["sha256"]):
                return []
            profile = published_profile(db, company)
            region = dict(profile.snapshot_json or {}) if profile else {}
            region.update({key: getattr(company, key) for key in ("province", "city") if getattr(company, key)})
            issues = policy_context_blocking_issues(policy, latest, region)
            collected = policy.status == latest.status == "collected"
            if collected:
                issues = [item for item in issues if item != "政策未发布或已撤回，需人工复核"]
            quote = _exact_slice(latest.content, pin)
            if issues or not quote:
                return []
            citations.append(_citation(
                pin, len(citations) + 1, conversation, latest.title, quote,
                policy_id=str(policy.id), version_id=str(latest.id), source_url=latest.source_url,
                review_state="unreviewed" if collected else "published",
            ))
        else:
            return []
    return citations


def is_qualification(question):
    return any(marker in question for marker in QUALIFICATION_WORDS)


def qualification_answer(db, company, question, *, limit):
    targets = [key for key, names in TARGETS.items() if any(name in question for name in names)]
    profile = published_profile(db, company)
    if len(targets) != 1 or not profile:
        return ("没有找到可核对的资格依据。请明确一项资质名称，并先发布该企业画像。", [])
    result = run_checkup(db, tenant_id=company.tenant_id, profile=profile.snapshot_json or {}, expanded=True)
    item = next((item for item in result["qualifications"] if item["key"] == targets[0]), None)
    if not item or item["source_status"] != "verified" or not item["policy"]:
        reason = {
            "policy_inactive": "政策尚未生效或已过期",
            "source_conflict": "发现冲突的政策来源",
            "policy_superseded": "政策已被后续规则替换",
            "integrity_failed": "原文哈希未通过核对",
        }.get(item["source_status"] if item else "", "缺少当前可核验的政策原文")
        return (f"没有找到可核对的资格依据。{reason}，请核对主管部门通知。", [])
    policy = item["policy"]
    version = db.get(PolicyVersion, UUID(policy["version_id"]))
    if not version or not version.content:
        return ("没有找到可定位的资格原文。", [])
    label = {"met": "画像所填条件满足本条阈值", "gap": "画像所填条件与本条阈值有差距",
             "missing_info": "画像缺少必要事实", "needs_review": "需人工核对"}
    notes, pins = [], []
    for criterion in item["criteria"]:
        if len(pins) >= limit:
            break
        source = criterion.get("source")
        if not source or criterion["status"] not in label or not 1 <= len(source["quote"]) <= 1200:
            continue
        quote, anchor_start, anchor_end = source["quote"], source["char_start"], source["char_end"]
        start = version.content.rfind(quote, max(0, anchor_start - len(quote) + 1),
                                      min(len(version.content), anchor_end + len(quote)))
        if not start <= anchor_start < anchor_end <= start + len(quote) or start < 0:
            start, quote = anchor_start, version.content[anchor_start:anchor_end]
        pin = policy_pin(db, company, {**policy, "policy_quote": quote, "char_start": start})
        if pin:
            pins.append(pin)
            notes.append(f"{criterion['name']}：{label[criterion['status']]} [{len(pins)}]")
    if not notes:
        return ("没有找到能支持逐项核对的资格条款。请补充当期原文及企业资料。", [])
    return (f"{item['name']} · 基于已发布画像的部分条件自查。请核对所有条件与当期窗口。\n" + "\n".join(notes), pins)
