"""Company-owned evidence links and deterministic candidate suggestions."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import (
    Company,
    CompanyFact,
    CompanyProfile,
    CompanyProfileVersion,
    Document,
    DocumentContent,
    DocumentFactCandidate,
    Membership,
    QualificationEvidenceLink,
    User,
    UserRole,
)
from app.services.billing.plan_features import tracking_company_scopes
from app.services.enterprise.audit import record_audit
from app.services.enterprise.flags import effective_flags
from app.services.notifications.deadlines import add_notification
from app.services.qualifications.catalog import EXTENDED_FLAG, Criterion, checkup_catalog
from app.services.qualifications.checkup import CHINA_TIME
from app.services.qualifications.reminders import tracking_policy

FLAG = "qualification_evidence_library"
WRITE_ROLES = (UserRole.owner, UserRole.admin, UserRole.member)
LINK = QualificationEvidenceLink
USABLE_DOCUMENT = (Document.status == "active", Document.ingestion_status == "completed", Document.checksum_sha256.is_not(None))
CURRENT_FACT = (
    (CompanyFact.tenant_id == CompanyProfileVersion.tenant_id)
    & (CompanyProfileVersion.tenant_id == CompanyProfile.tenant_id)
    & (CompanyProfileVersion.company_id == CompanyProfile.company_id)
    & (CompanyProfileVersion.version == CompanyProfile.published_version)
)
TRANSITIONS = {"suggested": {"confirmed", "rejected"}, "confirmed": {"revoked"}}


def enabled(flags: dict[str, bool]) -> bool:
    return all(flags.get(key, False) for key in ("qualification_checkup", EXTENDED_FLAG, FLAG))


def find_criterion(qualification_key: str, criterion_key: str) -> Criterion:
    for qualification in checkup_catalog(expanded=True, today=datetime.now(CHINA_TIME).date()):
        if qualification.key == qualification_key:
            for criterion in qualification.criteria:
                if criterion.key == criterion_key:
                    return criterion
    raise HTTPException(404, "资质条件不存在")


def fact_fields(criterion: Criterion) -> tuple[str, ...]:
    if criterion.kind == "rd_tiered":
        return ("annual_revenue", criterion.fact)
    return (criterion.fact,) if criterion.fact else ()


def _current_facts(company: Company):
    return (
        select(CompanyFact)
        .join(CompanyProfileVersion, CompanyProfileVersion.id == CompanyFact.profile_version_id)
        .join(CompanyProfile, CompanyProfile.id == CompanyProfileVersion.profile_id)
        .where(CURRENT_FACT, CompanyProfile.company_id == company.id, CompanyFact.tenant_id == company.tenant_id)
    )


def _documents(company: Company):
    return select(Document).where(Document.company_id == company.id, Document.tenant_id == company.tenant_id)


def _located_candidate(candidate: DocumentFactCandidate, content: DocumentContent) -> dict | None:
    raw = candidate.source_locator_json or {}
    start, end = raw.get("character_start"), raw.get("character_end")
    if not (type(start) is int and type(end) is int and 0 <= start < end <= len(content.text)):
        return None
    snippet = candidate.evidence_excerpt
    if not snippet or snippet not in content.text[max(0, start - 80):end + 120]:
        return None
    locator = {"character_start": start, "character_end": end}
    page = raw.get("page")
    if type(page) is int and content.page_count and 1 <= page <= content.page_count:
        locator["page"] = page
    return locator


def _content(db: Session, document: Document) -> DocumentContent | None:
    return db.scalar(select(DocumentContent).where(
        DocumentContent.tenant_id == document.tenant_id, DocumentContent.document_id == document.id,
    ))


def _candidate_query(company: Company, fields: tuple[str, ...]):
    return select(DocumentFactCandidate).where(
        DocumentFactCandidate.tenant_id == company.tenant_id,
        DocumentFactCandidate.company_id == company.id,
        DocumentFactCandidate.field_key.in_(fields),
        DocumentFactCandidate.status == "accepted",
    )


def options(db: Session, company: Company, criterion: Criterion) -> list[dict]:
    # The selector shows recent documents; the API still checks an older explicit ID.
    documents = list(db.scalars(_documents(company).where(*USABLE_DOCUMENT)
                               .order_by(Document.created_at.desc(), Document.id).limit(100)))
    by_id = {document.id: document for document in documents}
    fields = fact_fields(criterion)
    suggestions = []
    if by_id and fields:
        candidates = list(db.scalars(_candidate_query(company, fields)
                                     .where(DocumentFactCandidate.document_id.in_(by_id))
                                     .order_by(DocumentFactCandidate.reviewed_at.desc(), DocumentFactCandidate.id)))
        contents = {item.document_id: item for item in db.scalars(select(DocumentContent).where(
            DocumentContent.tenant_id == company.tenant_id,
            DocumentContent.document_id.in_({candidate.document_id for candidate in candidates}),
        ))}
        located = [
            (candidate, locator) for candidate in candidates
            if (content := contents.get(candidate.document_id))
            and (locator := _located_candidate(candidate, content))
        ]
        for candidate, locator in located:
            conflict = any(other.field_key == candidate.field_key and other.value_json != candidate.value_json
                           for other, _ in located)
            suggestions.append({
                "kind": "document", "reference_id": str(candidate.document_id), "candidate_id": str(candidate.id),
                "label": by_id[candidate.document_id].filename, "origin": "suggested_document",
                "locator": locator, "conflict": conflict, "excerpt": candidate.evidence_excerpt,
            })
    facts = db.scalars(_current_facts(company).where(CompanyFact.fact_key.in_(fields))
                      .order_by(CompanyFact.fact_key))
    return suggestions + [
        {"kind": "company_fact", "reference_id": str(fact.id),
         "label": "已发布企业事实", "fact_key": fact.fact_key, "origin": "published_fact"}
        for fact in facts
    ] + [
        {"kind": "document", "reference_id": str(document.id), "label": document.filename, "origin": "manual"}
        for document in documents
    ]


def _read_query():
    return (
        select(LINK, Document, DocumentContent.text_sha256, CompanyFact, CompanyProfile.id, DocumentFactCandidate)
        .outerjoin(Document, (Document.id == LINK.source_document_id) & (Document.tenant_id == LINK.tenant_id)
                   & (Document.company_id == LINK.company_id) & USABLE_DOCUMENT[0] & USABLE_DOCUMENT[1])
        .outerjoin(DocumentContent, (DocumentContent.document_id == Document.id)
                   & (DocumentContent.tenant_id == LINK.tenant_id))
        .outerjoin(CompanyFact, (LINK.reference_kind == "company_fact") & (CompanyFact.id == LINK.reference_id)
                   & (CompanyFact.tenant_id == LINK.tenant_id))
        .outerjoin(CompanyProfileVersion, CompanyProfileVersion.id == CompanyFact.profile_version_id)
        .outerjoin(CompanyProfile, (CompanyProfile.id == CompanyProfileVersion.profile_id)
                   & CURRENT_FACT & (CompanyProfile.company_id == LINK.company_id))
        .outerjoin(DocumentFactCandidate, (DocumentFactCandidate.id == LINK.candidate_id)
                   & (DocumentFactCandidate.tenant_id == LINK.tenant_id) & (DocumentFactCandidate.company_id == LINK.company_id)
                   & (DocumentFactCandidate.document_id == Document.id) & (DocumentFactCandidate.status == "accepted"))
    )


def _source_reason(row) -> str | None:
    link, document, current_hash, fact, current_profile, candidate = row
    if link.source_document_id and (
        not document or document.checksum_sha256 != link.source_sha256 or current_hash != link.text_sha256
        or (link.candidate_id and not candidate)
    ):
        return "document_unavailable"
    if link.reference_kind == "company_fact" and (
        not current_profile or not fact or fact.source_document_id != link.source_document_id
    ):
        return "fact_superseded"
    return None


def _serialize(row, today: date) -> dict:
    link, document, _, fact, _, candidate = row
    status = link.status
    reason = _source_reason(row)
    visible = status in {"suggested", "confirmed"} and reason is None
    if status in {"suggested", "confirmed"}:
        if reason:
            status = "invalid"
        elif link.valid_until and link.valid_until < today:
            status = "expired"
    return {
        "id": str(link.id), "qualification_key": link.qualification_key, "criterion_key": link.criterion_key,
        "status": status, "review_status": link.status, "valid_until": link.valid_until, "invalid_reason": reason,
        "label": document.filename if visible and document else ("企业资料事实" if fact else "历史证据"),
        "origin": "document" if link.source_document_id else "user_asserted",
        "document_id": str(document.id) if visible and document else None,
        "locator": link.locator if visible and candidate else {},
        "excerpt": candidate.evidence_excerpt if visible and candidate else None,
    }


def evidence_rows(db: Session, company: Company, *, qualification_key=None, criterion_key=None):
    query = _read_query().where(LINK.company_id == company.id, LINK.tenant_id == company.tenant_id)
    if qualification_key:
        query = query.where(LINK.qualification_key == qualification_key, LINK.criterion_key == criterion_key)
    return db.execute(query.order_by(LINK.created_at.desc(), LINK.id)).all()


def summaries(db: Session, company: Company) -> dict:
    statuses: dict[tuple[str, str], set[str]] = {}
    today = datetime.now(CHINA_TIME).date()
    for row in evidence_rows(db, company):
        link = row[0]
        key = (link.qualification_key, link.criterion_key)
        statuses.setdefault(key, set()).add(_serialize(row, today)["status"])
    priority = ("confirmed", "suggested", "expired", "invalid")
    return {key: next((value for value in priority if value in values), "missing") for key, values in statuses.items()}


def list_evidence(db: Session, company: Company, qualification_key: str, criterion_key: str) -> list[dict]:
    today = datetime.now(CHINA_TIME).date()
    return [_serialize(row, today) for row in evidence_rows(
        db, company, qualification_key=qualification_key, criterion_key=criterion_key,
    )]


def add_link(
    db: Session, *, company: Company, qualification_key: str, criterion: Criterion, kind: str,
    reference_id: UUID, candidate_id: UUID | None, valid_until: date | None, renew: bool, actor: UUID,
) -> dict:
    criteria = (
        LINK.tenant_id == company.tenant_id, LINK.company_id == company.id,
        LINK.qualification_key == qualification_key, LINK.criterion_key == criterion.key,
        LINK.reference_kind == kind, LINK.reference_id == reference_id,
    )
    today = datetime.now(CHINA_TIME).date()
    existing = db.execute(_read_query().where(*criteria)).one_or_none()
    if existing and not renew:
        return _serialize(existing, today)
    if existing and _serialize(existing, today)["status"] in {"suggested", "confirmed"}:
        return _serialize(existing, today)
    if valid_until and valid_until < today:
        raise HTTPException(422, "有效期不能早于今天")
    if kind == "company_fact" and candidate_id:
        raise HTTPException(422, "已发布事实使用其自身的来源")

    fields = fact_fields(criterion)
    document_id = reference_id
    fact = None
    if kind == "company_fact":
        fact = db.scalar(_current_facts(company).where(CompanyFact.id == reference_id, CompanyFact.fact_key.in_(fields)))
        if not fact:
            raise HTTPException(404, "该企业当前版本中没有对应的事实")
        document_id = fact.source_document_id
        if not document_id and fact.extraction_method == "document_reviewed":
            raise HTTPException(409, "企业事实的源文件已失效")
    document = db.scalar(_documents(company).where(Document.id == document_id, *USABLE_DOCUMENT)) if document_id else None
    if document_id and not document:
        raise HTTPException(404, "该企业没有可用的对应文件")
    content = _content(db, document) if document else None
    candidate, locator = None, {}
    if candidate_id or (fact and document):
        query = _candidate_query(company, fields).where(DocumentFactCandidate.document_id == document_id)
        if candidate_id:
            candidate = db.scalar(query.where(DocumentFactCandidate.id == candidate_id))
        else:
            for item in db.scalars(query.where(DocumentFactCandidate.field_key == fact.fact_key)
                                   .order_by(DocumentFactCandidate.reviewed_at.desc())):
                if item.value_json == fact.value_json and content and _located_candidate(item, content):
                    candidate = item
                    break
        if candidate_id and (not candidate or not content or not _located_candidate(candidate, content)):
            raise HTTPException(409, "解析位置无法核对，请重新选择文件")
        if candidate and content:
            locator = _located_candidate(candidate, content) or {}

    link = existing[0] if existing else LINK(
        tenant_id=company.tenant_id, company_id=company.id,
        qualification_key=qualification_key, criterion_key=criterion.key,
        reference_kind=kind, reference_id=reference_id,
    )
    link.source_document_id = document.id if document else None
    link.source_sha256 = document.checksum_sha256 if document else None
    link.text_sha256 = content.text_sha256 if content else None
    link.candidate_id = candidate.id if candidate else None
    link.locator = locator
    link.valid_until = valid_until
    link.status = "suggested"
    link.confirmed_at = None
    link.confirmed_by = None
    db.add(link)
    db.flush()
    _audit(db, link, actor)
    row = db.execute(_read_query().where(LINK.id == link.id)).one()
    return _serialize(row, today)


def _audit(db: Session, link: QualificationEvidenceLink, actor: UUID):
    record_audit(
        db, tenant_id=link.tenant_id, actor_user_id=actor, action=f"qualification_evidence.{link.status}",
        resource_type="qualification_evidence_link", resource_id=str(link.id),
        details={"company_id": str(link.company_id), "qualification_key": link.qualification_key,
                 "criterion_key": link.criterion_key, "origin": link.reference_kind},
    )


def review_link(db: Session, *, company: Company, link_id: UUID, status: str, actor: UUID) -> dict:
    # Serialize reviews with new links and retries for this company.
    row = db.execute(_read_query().where(
        LINK.id == link_id, LINK.company_id == company.id, LINK.tenant_id == company.tenant_id,
    ).with_for_update(of=LINK)).one_or_none()
    if not row:
        raise HTTPException(404, "证据关联不存在")
    link = row[0]
    today = datetime.now(CHINA_TIME).date()
    if link.status == status:
        return _serialize(row, today)
    if status not in TRANSITIONS.get(link.status, set()):
        raise HTTPException(409, "证据状态已改变，请刷新后重试")
    if status == "confirmed" and (_source_reason(row) or (link.valid_until and link.valid_until < today)):
        raise HTTPException(409, "证据已失效，无法确认")
    link.status = status
    if status == "confirmed":
        link.confirmed_by = actor
        link.confirmed_at = datetime.now(UTC)
    _audit(db, link, actor)
    return _serialize(row, today)


def scan_evidence_expiry(db: Session, *, now: datetime | None = None) -> int:
    moment = now or datetime.now(UTC)
    today = moment.astimezone(CHINA_TIME).date()
    default, overrides = tracking_policy(db)
    scopes = tracking_company_scopes(db, moment)
    tenants = {tenant for tenant, on in overrides.items() if on} | {tenant for tenant, _ in scopes}
    if not default and not tenants:
        return 0
    query = _read_query().where(
        LINK.status == "confirmed", LINK.valid_until.between(today - timedelta(days=7), today + timedelta(days=30)),
    )
    if not default:
        query = query.where(LINK.tenant_id.in_(tenants))
    recipients: dict = {}
    created = 0
    for row in db.execute(query):
        link = row[0]
        tenant = link.tenant_id
        if _source_reason(row) or overrides.get(tenant) is False or (
            not overrides.get(tenant, default) and (tenant, link.company_id) not in scopes
        ):
            continue
        if tenant not in recipients:
            flags = effective_flags(db, tenant)
            recipients[tenant] = list(db.scalars(select(Membership.user_id).join(
                User, (User.id == Membership.user_id) & (User.tenant_id == Membership.tenant_id),
            ).where(Membership.tenant_id == tenant, Membership.status == "active",
                    Membership.role.in_((UserRole.owner, UserRole.admin)), User.is_active.is_(True)))) if enabled(flags) else []
        days = (link.valid_until - today).days
        stage = "expired" if days < 0 else "7d" if days <= 7 else "30d"
        for recipient in recipients[tenant]:
            created += add_notification(
                db, tenant_id=tenant, user_id=recipient, kind="qualification_evidence_expiry",
                title=f"企业资质证据{'已到期' if days < 0 else '即将到期'}",
                body=f"登记的证据有效期至 {link.valid_until.isoformat()}。请在企业资质体检中核对并更新证明。",
                dedup_key=f"qualification-evidence:{link.id}:{link.valid_until}:{stage}:{recipient}",
                entity_type="company", entity_id=str(link.company_id),
            )
    if created:
        db.commit()
    return created
