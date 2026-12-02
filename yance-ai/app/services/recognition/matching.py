"""Scoped recognition matches and conservative district aggregates."""

from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from app.models.models import Company, CompanyProfile, CompanyProfileVersion
from app.models.recognition import RecognitionAnnouncement as Announcement
from app.models.recognition import RecognitionConfirmation as Confirmation
from app.models.recognition import RecognitionEntry as Entry
from app.services.qualifications.checkup import policy_day
from app.services.recognition.ingest import CITY
from app.services.recognition.parser import DISTRICTS, normalized, valid_credit_code

FLAG = "recognition_announcements"


def company_region(db: Session, company: Company) -> tuple[bool, str | None]:
    snapshot = db.scalar(select(CompanyProfileVersion.snapshot_json).join(
        CompanyProfile, (CompanyProfile.id == CompanyProfileVersion.profile_id)
        & (CompanyProfile.published_version == CompanyProfileVersion.version)
        & (CompanyProfile.tenant_id == CompanyProfileVersion.tenant_id)
        & (CompanyProfile.company_id == CompanyProfileVersion.company_id),
    ).where(CompanyProfileVersion.tenant_id == company.tenant_id, CompanyProfileVersion.company_id == company.id)) or {}
    regions = [normalized(value) for value in (
        company.province, company.city, snapshot.get("province"), snapshot.get("city")
    ) if value]
    district = normalized(snapshot.get("district") or "")
    return bool(regions) and all(region in {CITY, "上海"} for region in regions), district if district in DISTRICTS else None


def _current():
    newer = aliased(Announcement)
    return ~select(newer.id).where(
        newer.batch_key == Announcement.batch_key, newer.revision > Announcement.revision
    ).exists()


def _owned_confirmation(company):
    return (Confirmation.company_id == company.id) & (Confirmation.tenant_id == company.tenant_id)


def matches(db: Session, company: Company, district: str | None, entry_id=None):
    code = normalized(company.unified_credit_code or "").upper()
    name = normalized(company.name)
    identities = (Entry.credit_code.is_(None) & (Entry.company_name == name))
    if valid_credit_code(code):
        identities = or_(Entry.credit_code == code, identities)
    query = select(Entry, Announcement, Confirmation).join(
        Announcement, Announcement.id == Entry.announcement_id
    ).outerjoin(Confirmation, (Confirmation.entry_id == Entry.id) & _owned_confirmation(company)).where(
        Announcement.city == CITY, Announcement.phase.in_(("proposed", "formal")), _current(), identities,
    )
    if district:
        query = query.where(or_(Entry.district.is_(None), Entry.district == district))
    if entry_id:
        query = query.where(Entry.id == entry_id)
    return db.execute(query.order_by(Announcement.published_on.desc(), Entry.id).limit(25)).all()


def _source(announcement):
    return {
        "year": announcement.year, "batch": announcement.batch, "revision": announcement.revision,
        "notice_number": announcement.notice_number,
        "published_on": announcement.published_on, "observed_at": announcement.observed_at,
        "institution": announcement.authority, "source_url": announcement.source_url,
    }


def district_benchmark(db: Session, district: str | None):
    year = policy_day(datetime.now(UTC)).year - 1
    result = {"year": year, "district": district, "count": None, "sources": []}
    if not district:
        return result
    relevant = Announcement.phase == "formal", Announcement.city == CITY, Announcement.year == year, _current()
    codes = select(Entry.credit_code).join(Announcement, Announcement.id == Entry.announcement_id).where(
        *relevant, Entry.credit_code.is_not(None),
    ).group_by(Entry.credit_code).having(
        func.count() == func.count().filter(Entry.district == district)
    ).cte()
    contributes = select(Entry.id).where(
        Entry.announcement_id == Announcement.id, Entry.credit_code.in_(select(codes.c.credit_code)),
    ).exists()
    sources = db.execute(select(Announcement, select(func.count()).select_from(codes).scalar_subquery()).where(
        *relevant, contributes,
    ).order_by(Announcement.batch)).all()
    if not sources:
        return result
    return {**result, "count": sources[0][1], "sources": [_source(item) for item, _ in sources]}


def board(db: Session, company: Company, *, can_confirm: bool):
    in_region, district = company_region(db, company)
    current = matches(db, company, district) if in_region else []
    ids = [row.id for row, _, _ in current]
    has_previous_review = bool(db.scalar(select(
        select(Confirmation.id).where(_owned_confirmation(company), Confirmation.entry_id.notin_(ids)).exists()
    )))
    return {
        "in_region": in_region, "can_confirm": can_confirm, "has_previous_review": has_previous_review,
        "matches": [
            {
                **_source(announcement), "entry_id": row.id, "company_name": row.company_name,
                "phase": announcement.phase, "district": row.district, "list_url": announcement.list_url,
                "locator": row.locator, "list_sha256": announcement.list_sha256,
                "recognized_on": row.recognized_on,
                "identity": "credit_code" if row.credit_code else "name_only",
                "customer_confirmed": bool(confirmed),
            }
            for row, announcement, confirmed in current
        ],
        "benchmark": district_benchmark(db, district if in_region else None),
    }
