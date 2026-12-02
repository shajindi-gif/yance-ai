"""Durable customer-to-agency grants."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.models import TenantOwnedMixin, TimestampMixin


class AgencyDelegation(Base, TimestampMixin, TenantOwnedMixin):
    """Scope is fixed to readiness and project counts for one company."""

    __tablename__ = "agency_delegations"
    __table_args__ = (
        CheckConstraint("tenant_id <> agency_tenant_id", name="ck_agency_delegation_distinct_tenants"),
        Index("ix_agency_delegations_incoming", "agency_tenant_id", "id"),
        Index("ix_agency_delegations_outgoing", "company_id", "agency_tenant_id", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    agency_tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    granted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
