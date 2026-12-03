"""Fixed-cohort, bounded park statistics with no per-enterprise projection."""

import hashlib
from collections import Counter
from datetime import date, timedelta
from urllib.parse import urlsplit

from sqlalchemy import and_, func, or_, select

from app.models.models import (
    Company,
    Document,
    EligibilityResult,
    Evidence,
    Opportunity,
    Policy,
    PolicyVersion,
    UserRole,
)
from app.models.park_aggregate import ParkAggregateConsent as Consent
from app.models.park_policy import Park
from app.services.applications.artifacts import content_checksum
from app.services.enterprise.agency_delegation import (
    AGENCY_READERS,
    GRANT_MANAGERS,
    flag_enabled,
    has_flag,
)
from app.services.funding import pipeline
from app.services.park_registry.geography import AttachmentStatus, resolve_park_attachment
from app.services.policies.applicability import policy_context_issues
from app.services.qualifications.checkup import add_years, is_held
from app.services.qualifications.evidence import USABLE_DOCUMENT
from app.services.recognition.parser import normalized, valid_credit_code

CLIENT_FLAG = "park_aggregate_consent"
OPERATOR_FLAG = "park_aggregate_operator"
SCOPE = "park_aggregate_only"
MIN_CELL = 5
MAX_COHORT = 100
STATUS_FIELDS = {"tech_sme": "tech_sme_status", "innovative_sme": "innovative_sme_status",
                 "specialized_sme": "specialized_sme_status", "little_giant": "little_giant_status",
                 "high_tech": "high_tech_status"}
METRICS = (*STATUS_FIELDS, "qualification_unknown", "expiry_unknown", "expires_90_days",
           "funding_opportunity", "funding_approved", "funding_received")


def access_options(db, principal):
    if principal.auth_kind != "jwt":
        return False, False
    customer = principal.role in GRANT_MANAGERS and (
        has_flag(db, principal.tenant_id, CLIENT_FLAG) or db.scalar(select(Consent.id).where(
            Consent.tenant_id == principal.tenant_id,
        ).limit(1)) is not None
    )
    return customer, principal.role in AGENCY_READERS and has_flag(db, principal.tenant_id, OPERATOR_FLAG)


def count_band(count, total):
    if min(count, total - count) < MIN_CELL:
        return None
    return "5–9" if count < 10 else "10–19" if count < 20 else "20–49" if count < 50 else "50+"


def valid_park(park: Park | None):
    if not park or park.status != "active" or park.boundary_status != "confirmed":
        return False
    url = urlsplit(park.source_url or "")
    return (park.verification_status == "metadata_verified" and park.verified_at is not None
            and bool(park.catalog_version and park.boundary_note and url.hostname)
            and url.scheme == "https" and not url.username and not url.password)


def boundary_hash(park):
    return content_checksum({"region": [park.province, park.city, park.district], "url": park.source_url,
                             "version": park.catalog_version, "boundary": park.boundary_note})


def entity_key(company):
    identity = normalized(company.unified_credit_code or "").upper()
    return hashlib.sha256(identity.encode()).hexdigest() if valid_credit_code(identity) else None


def profile_matches(park, profile):
    data = profile.snapshot_json if profile else {}
    return bool(data.get("province") == park.province and data.get("city") == park.city
                and (not park.district or data.get("district") == park.district))


def verified_affiliation(db, park, company, consent):
    profile = pipeline.published_profile(db, company)
    document = db.scalar(select(Document.id).where(
        Document.id == consent.document_id, Document.company_id == company.id,
        Document.tenant_id == company.tenant_id, Document.checksum_sha256 == consent.document_sha256,
        *USABLE_DOCUMENT,
    ))
    verdict = resolve_park_attachment(park.park_id, {"registered_park_id": consent.park_id})
    if (document and entity_key(company) == consent.entity_key and profile_matches(park, profile)
            and boundary_hash(park) == consent.boundary_sha256 and verdict.status == AttachmentStatus.CONFIRMED_MEMBER):
        return profile
    return None


def _has_opportunity(db, company, profile):
    latest = select(PolicyVersion.policy_id, func.max(PolicyVersion.version).label("version")).where(
        or_(PolicyVersion.tenant_id.is_(None), PolicyVersion.tenant_id == company.tenant_id),
    ).group_by(PolicyVersion.policy_id).subquery()
    rows = db.execute(select(Policy, PolicyVersion, Evidence).select_from(Opportunity).join(
        Policy, Policy.id == Opportunity.policy_id,
    ).join(PolicyVersion, and_(PolicyVersion.id == Opportunity.policy_version_id, PolicyVersion.policy_id == Policy.id)).join(
        latest, and_(latest.c.policy_id == Policy.id, latest.c.version == PolicyVersion.version),
    ).join(EligibilityResult, and_(
        EligibilityResult.opportunity_id == Opportunity.id, EligibilityResult.tenant_id == company.tenant_id,
        EligibilityResult.policy_version_id == PolicyVersion.id, EligibilityResult.profile_version_id == profile.id,
    )).join(Evidence, and_(
        Evidence.eligibility_result_id == EligibilityResult.id, Evidence.tenant_id == company.tenant_id,
        Evidence.policy_version_id == PolicyVersion.id,
    )).where(
        Opportunity.tenant_id == company.tenant_id, Opportunity.company_id == company.id,
        Opportunity.profile_version_id == profile.id, EligibilityResult.status.in_(("ELIGIBLE", "POTENTIALLY_ELIGIBLE")),
        or_(Policy.tenant_id.is_(None), Policy.tenant_id == company.tenant_id),
        or_(PolicyVersion.tenant_id.is_(None), PolicyVersion.tenant_id == company.tenant_id),
        Policy.quality_deliverable.is_not(False), Evidence.verified.is_(True),
    ).order_by(Opportunity.id, Evidence.id).limit(40)).all()
    for policy, version, evidence in rows:
        if (evidence.quote and version.content
                and 0 <= evidence.quote_start < evidence.quote_end <= len(version.content)
                and version.content[evidence.quote_start:evidence.quote_end] == evidence.quote
                and hashlib.sha256(version.content.encode()).hexdigest() == version.content_sha256
                and not policy_context_issues(policy, version, profile.snapshot_json)):
            return True
    return False


def metric_set(db, company, profile, day):
    data = profile.snapshot_json
    from app.services.qualifications.catalog import checkup_catalog

    definitions = {item.key: item for item in checkup_catalog(expanded=True, today=day)}
    result = set()
    if any(not data.get(field) for field in STATUS_FIELDS.values()):
        result.add("qualification_unknown")
    for key in STATUS_FIELDS:
        definition = definitions.get(key)
        if not definition or not is_held(data, definition):
            continue
        certified = data.get(definition.certified_field) if definition.certified_field else None
        if not certified or not definition.validity_years:
            result.update((key, "expiry_unknown"))
            continue
        try:
            certified_on = date.fromisoformat(certified)
            expiry = add_years(certified_on, definition.validity_years)
        except (TypeError, ValueError):
            result.add("expiry_unknown")
            continue
        if certified_on > day:
            result.add("expiry_unknown")
            continue
        if day < expiry:
            result.add(key)
            if expiry <= day + timedelta(days=90):
                result.add("expires_90_days")
    if _has_opportunity(db, company, profile):
        result.add("funding_opportunity")
    if db.scalar(select(Company.id).where(Company.id == company.id, flag_enabled(Company.tenant_id, pipeline.FLAG))):
        funding = pipeline.board(db, company, UserRole.viewer, compact=True)["totals"]
        if funding["approved"] is not None:
            result.add("funding_approved")
        if funding["received"] is not None:
            result.add("funding_received")
    return result


def cohort(db, park, now):
    from app.models.models import Tenant

    rows = db.execute(select(Consent, Company).join(
        Company, and_(Company.id == Consent.company_id, Company.tenant_id == Consent.tenant_id),
    ).join(Tenant, Tenant.id == Consent.tenant_id).where(
        Consent.park_id == park.park_id, Consent.granted_at.is_not(None), Consent.revoked_at.is_(None),
        Consent.expires_at > now, Tenant.is_active.is_(True), Tenant.is_demo.is_(False),
        flag_enabled(Tenant.id, CLIENT_FLAG),
    ).order_by(Consent.id).limit(MAX_COHORT + 1)).all()
    if len(rows) > MAX_COHORT:
        return None
    counters, fingerprint = Counter(), []
    for consent, company in rows:
        profile = verified_affiliation(db, park, company, consent)
        if not profile:
            continue
        metrics = metric_set(db, company, profile, pipeline.today())
        counters.update(metrics)
        fingerprint.append([str(consent.id), str(profile.id), sorted(metrics)])
    total = len(fingerprint)
    return {
        "total": total, "digest": content_checksum({"boundary": boundary_hash(park), "membership": fingerprint}),
        "bands": {key: count_band(counters[key], total) for key in METRICS},
    }
