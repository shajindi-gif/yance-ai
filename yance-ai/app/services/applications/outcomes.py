"""Outcome feedback and a quarantined aggregate evaluation candidate."""

import hashlib
from collections import Counter, defaultdict
from uuid import uuid4

from sqlalchemy import and_, func, select, update

from app.models.application_outcome import ApplicationOutcome as Outcome
from app.models.models import (
    Application,
    Company,
    Document,
    EligibilityResult,
    EvalCase,
    EvalDataset,
    EvalDatasetVersion,
    FundingPipelineItem,
    Opportunity,
    Policy,
    PolicyVersion,
    Tenant,
)
from app.services.applications.artifacts import content_checksum
from app.services.enterprise.agency_delegation import flag_enabled
from app.services.funding.pipeline import FLAG as FUNDING_FLAG
from app.services.qualifications.checkup import policy_day
from app.services.qualifications.evidence import USABLE_DOCUMENT
from app.services.recognition.parser import normalized, valid_credit_code

FLAG = "application_outcomes"
DATASET = "application-outcomes-aggregate-candidate"
EVAL_TYPE = "outcome_aggregate_candidate"
REVIEW = "awaiting_professional_review"
SUPPORTED_PREDICTIONS = {"ELIGIBLE", "POTENTIALLY_ELIGIBLE", "NOT_ELIGIBLE", "NEED_MORE_INFORMATION"}
MIN_CELL = 5
MAX_CANDIDATES = 10_000


def lock_candidates(db):
    db.execute(select(func.pg_advisory_xact_lock(16241056)))


def invalidate_candidates(db):
    db.execute(update(EvalDatasetVersion).where(
        EvalDatasetVersion.review_status == REVIEW,
        EvalDatasetVersion.dataset_id.in_(select(EvalDataset.id).where(EvalDataset.key == DATASET)),
    ).values(review_status="withdrawn"))


def current(db, application):
    return db.scalar(select(Outcome).where(
        Outcome.tenant_id == application.tenant_id, Outcome.application_id == application.id,
        Outcome.company_id == application.company_id,
    ).order_by(Outcome.revision.desc()).limit(1))


def latest_revisions():
    return select(Outcome.application_id, func.max(Outcome.revision).label("revision")).group_by(Outcome.application_id).subquery()


def scoped_opportunity(db, application):
    return db.scalar(select(Opportunity).where(
        Opportunity.id == application.opportunity_id, Opportunity.company_id == application.company_id,
        Opportunity.tenant_id == application.tenant_id,
    )) if application.opportunity_id else None


def proof_for(db, application, identifier):
    return db.scalar(select(Document).where(
        Document.id == identifier, Document.tenant_id == application.tenant_id,
        Document.company_id == application.company_id, *USABLE_DOCUMENT,
    )) if identifier else None


def receipt(db, application):
    enabled = db.scalar(select(Company.id).where(
        Company.id == application.company_id, Company.tenant_id == application.tenant_id,
        flag_enabled(Company.tenant_id, FUNDING_FLAG),
    ))
    if not enabled:
        return None
    item = db.scalar(select(FundingPipelineItem).where(
        FundingPipelineItem.application_id == application.id, FundingPipelineItem.tenant_id == application.tenant_id,
        FundingPipelineItem.company_id == application.company_id,
    ))
    if not item or item.stage != "received" or item.received_amount is None:
        return None
    approval = proof_for(db, application, item.approved_document_id)
    received = proof_for(db, application, item.received_document_id)
    if not approval or not received or approval.checksum_sha256 != item.approved_digest or received.checksum_sha256 != item.received_digest:
        return None
    return format(item.received_amount, ".2f")


def evaluation_cells(groups):
    return [{"quarter": quarter, "policy_version": version, "prediction": prediction,
             "approved": counts[0], "not_approved": counts[1]}
            for (quarter, version, prediction), counts in sorted(groups.items()) if min(counts) >= MIN_CELL]


def evaluation_rows(db, outcome_id=None):
    latest = latest_revisions()
    query = select(Outcome, Company, PolicyVersion, EligibilityResult).join(
        latest, and_(latest.c.application_id == Outcome.application_id, latest.c.revision == Outcome.revision),
    ).join(Application, and_(
        Application.id == Outcome.application_id, Application.tenant_id == Outcome.tenant_id,
        Application.company_id == Outcome.company_id,
    )).join(Company, and_(Company.id == Outcome.company_id, Company.tenant_id == Outcome.tenant_id)).join(
        Tenant, Tenant.id == Outcome.tenant_id,
    ).join(Opportunity, and_(
        Opportunity.id == Application.opportunity_id, Opportunity.tenant_id == Outcome.tenant_id,
        Opportunity.company_id == Outcome.company_id, Opportunity.policy_version_id == Outcome.policy_version_id,
    )).join(PolicyVersion, and_(
        PolicyVersion.id == Outcome.policy_version_id, PolicyVersion.policy_id == Opportunity.policy_id,
    )).join(Policy, Policy.id == PolicyVersion.policy_id).join(EligibilityResult, and_(
        EligibilityResult.opportunity_id == Opportunity.id, EligibilityResult.tenant_id == Outcome.tenant_id,
        EligibilityResult.policy_version_id == PolicyVersion.id,
        EligibilityResult.profile_version_id == Opportunity.profile_version_id,
    )).join(Document, and_(
        Document.id == Outcome.proof_id, Document.tenant_id == Outcome.tenant_id,
        Document.company_id == Outcome.company_id, Document.checksum_sha256 == Outcome.proof_sha256,
    )).where(
        Outcome.consented_at.is_not(None), Outcome.consent_withdrawn_at.is_(None),
        Outcome.result.in_(("approved", "not_approved")), Tenant.is_active.is_(True), Tenant.is_demo.is_(False),
        flag_enabled(Tenant.id, FLAG), *USABLE_DOCUMENT,
        Policy.tenant_id.is_(None), PolicyVersion.tenant_id.is_(None), Policy.status == "published",
        PolicyVersion.status == "published", Policy.quality_deliverable.is_not(False),
        EligibilityResult.status.in_(SUPPORTED_PREDICTIONS), EligibilityResult.verified_at.is_not(None),
    )
    if outcome_id:
        return query.where(Outcome.id == outcome_id)
    return query.where(Outcome.eval_reviewed_at.is_not(None), Outcome.eval_reviewed_by.is_not(None))


def evaluation_basis(row):
    outcome, company, version, prediction = row
    identifier = normalized(company.unified_credit_code or "").upper()
    if (not valid_credit_code(identifier) or not version.content
            or hashlib.sha256(version.content.encode()).hexdigest() != version.content_sha256
            or policy_day(prediction.verified_at) >= outcome.decided_on):
        return None
    when = outcome.decided_on
    return ((f"{when.year}-Q{(when.month - 1) // 3 + 1}", str(version.id), identifier),
            (prediction.status, outcome.result))


def basis_digest(row):
    basis = evaluation_basis(row)
    if not basis:
        return None
    outcome, _, version, prediction = row
    return content_checksum({"cohort_basis": basis, "proof": outcome.proof_sha256,
                             "version_sha256": version.content_sha256,
                             "prediction_id": str(prediction.id), "verified_at": prediction.verified_at.isoformat()})


def _compiled_cells(db):
    rows = db.execute(evaluation_rows(db).order_by(Outcome.id).limit(MAX_CANDIDATES + 1)).all()
    if len(rows) > MAX_CANDIDATES:
        return None
    per_entity = defaultdict(set)
    for row in rows:
        basis = evaluation_basis(row)
        if basis and row[0].eval_basis_sha256 == basis_digest(row):
            identity, conclusion = basis
            per_entity[identity].add(conclusion)
    counters = defaultdict(Counter)
    for (quarter, version, _), values in per_entity.items():
        if len(values) == 1:
            prediction, result = next(iter(values))
            counters[(quarter, version, prediction)][result] += 1
    return evaluation_cells({key: (counts["approved"], counts["not_approved"]) for key, counts in counters.items()})


def rebuild_candidate(db):
    cells = _compiled_cells(db)
    if not cells:
        invalidate_candidates(db)
        return {"status": "over_limit" if cells is None else "insufficient", "version": None, "cells": 0}
    dataset = db.scalar(select(EvalDataset).where(EvalDataset.key == DATASET))
    if not dataset:
        dataset = EvalDataset(
            key=DATASET, name="申报结果聚合评测候选", eval_type=EVAL_TYPE, status="quarantined",
            data_classification="consented_aggregate", description="已授权客户反馈的聚合统计，仅供专业复核。",
        )
        db.add(dataset)
        db.flush()
    checksum = content_checksum({"schema": EVAL_TYPE, "cells": cells})
    prior = db.scalar(select(EvalDatasetVersion).where(
        EvalDatasetVersion.dataset_id == dataset.id, EvalDatasetVersion.review_status == REVIEW,
        EvalDatasetVersion.content_sha256 == checksum,
    ).order_by(EvalDatasetVersion.created_at.desc()).limit(1))
    if prior:
        return {"status": "unchanged", "version": prior.version, "cells": prior.case_count}
    invalidate_candidates(db)
    version = EvalDatasetVersion(
        dataset_id=dataset.id, version=uuid4().hex, content_sha256=checksum, case_count=len(cells),
        target_key="application-outcome-comparison", target_version="v1", scorer_version="not-approved",
        review_status=REVIEW, card_json={
            "schema": EVAL_TYPE, "source": "证据复核后的客户反馈聚合",
            "no_case_level_data": True, "minimum_per_result": MIN_CELL, "run_eligible": False,
            "limitations": ["自选授权与反馈存在选择偏差", "获批结果不等于资格真值", "未经专业复核"],
        },
    )
    db.add(version)
    db.flush()
    for index, cell in enumerate(cells, 1):
        db.add(EvalCase(dataset_version_id=version.id, case_id=f"cell-{index}", eval_type=EVAL_TYPE,
                        question="汇总同季度、同政策版本和同判断组的客户反馈结果。",
                        input_json={key: cell[key] for key in ("quarter", "policy_version", "prediction")},
                        ground_truth_json={"approved": cell["approved"], "not_approved": cell["not_approved"]},
                        risk_tier="high", content_sha256=content_checksum(cell)))
    return {"status": "created", "version": version.version, "cells": len(cells)}
