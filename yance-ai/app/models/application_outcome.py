"""Private outcome revisions and revocable evaluation permission."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.models import TenantOwnedMixin, TimestampMixin


class ApplicationOutcome(Base, TimestampMixin, TenantOwnedMixin):
    __tablename__ = "application_outcomes"
    __table_args__ = (
        UniqueConstraint("application_id", "revision", name="uq_application_outcome_revision"),
        CheckConstraint("result IN ('pending','approved','not_approved')", name="ck_application_outcome_result"),
        CheckConstraint(
            "(result='pending' AND decided_on IS NULL) OR (result<>'pending' AND decided_on IS NOT NULL)",
            name="ck_application_outcome_date",
        ),
        CheckConstraint("amount IS NULL OR (result='approved' AND amount >= 0)", name="ck_application_outcome_amount"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"))
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("policy_versions.id", ondelete="RESTRICT"))
    revision: Mapped[int]
    result: Mapped[str] = mapped_column(String(20))
    decided_on: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(16, 2))
    note: Mapped[str | None] = mapped_column(Text)
    change_reason: Mapped[str | None] = mapped_column(String(300))
    proof_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    proof_sha256: Mapped[str | None] = mapped_column(String(64))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consented_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    consent_withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    eval_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    eval_reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    eval_basis_sha256: Mapped[str | None] = mapped_column(String(64))
