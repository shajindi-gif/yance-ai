"""An independently authorized cohort and one immutable publication per park pilot."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.models import TenantOwnedMixin, TimestampMixin


class ParkAggregatePilot(Base, TimestampMixin):
    __tablename__ = "park_aggregate_pilots"

    park_id: Mapped[str] = mapped_column(String(80), ForeignKey("parks.park_id", ondelete="RESTRICT"), primary_key=True)
    operator_tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), unique=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    basis_sha256: Mapped[str | None] = mapped_column(String(64))
    publication_json: Mapped[dict | None] = mapped_column(JSON)


class ParkAggregateConsent(Base, TimestampMixin, TenantOwnedMixin):
    __tablename__ = "park_aggregate_consents"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_park_consent_company"),
        UniqueConstraint("entity_key", name="uq_park_consent_entity"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    park_id: Mapped[str] = mapped_column(ForeignKey("park_aggregate_pilots.park_id", ondelete="RESTRICT"), index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))
    entity_key: Mapped[str] = mapped_column(String(64))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    document_sha256: Mapped[str] = mapped_column(String(64))
    boundary_sha256: Mapped[str] = mapped_column(String(64))
    verified_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    granted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
