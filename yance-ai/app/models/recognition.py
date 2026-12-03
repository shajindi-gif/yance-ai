"""Versioned public recognition evidence and tenant-owned confirmations."""

import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.models import TenantOwnedMixin, TimestampMixin


class RecognitionAnnouncement(Base, TimestampMixin):
    __tablename__ = "recognition_announcements"
    __table_args__ = (
        UniqueConstraint("batch_key", "revision", name="uq_recognition_batch_revision"),
        Index("ix_recognition_announcements_city_year", "city", "year"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_key: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(24))
    city: Mapped[str] = mapped_column(String(80))
    year: Mapped[int] = mapped_column(Integer)
    batch: Mapped[int | None] = mapped_column(Integer)
    notice_number: Mapped[str | None] = mapped_column(String(80))
    phase: Mapped[str] = mapped_column(String(16))
    authority: Mapped[str] = mapped_column(String(160))
    source_url: Mapped[str] = mapped_column(String(1000))
    list_url: Mapped[str] = mapped_column(String(1000))
    source_sha256: Mapped[str] = mapped_column(String(64))
    list_sha256: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("policy_raw_evidence.id", ondelete="RESTRICT")
    )
    published_on: Mapped[date] = mapped_column(Date)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    review_json: Mapped[dict] = mapped_column(JSON)


class RecognitionEntry(Base, TimestampMixin):
    __tablename__ = "recognition_entries"
    __table_args__ = (
        Index("ix_recognition_entries_announcement_id", "announcement_id"),
        Index("ix_recognition_entries_credit_code", "credit_code"),
        Index("ix_recognition_entries_company_name", "company_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    announcement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recognition_announcements.id", ondelete="RESTRICT")
    )
    company_name: Mapped[str] = mapped_column(String(240))
    credit_code: Mapped[str | None] = mapped_column(String(18))
    district: Mapped[str | None] = mapped_column(String(80))
    recognized_on: Mapped[date | None] = mapped_column(Date)
    locator: Mapped[dict] = mapped_column(JSON)


class RecognitionConfirmation(Base, TimestampMixin, TenantOwnedMixin):
    __tablename__ = "recognition_confirmations"
    __table_args__ = (
        UniqueConstraint("company_id", "entry_id", name="uq_recognition_company_entry"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE")
    )
    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recognition_entries.id", ondelete="RESTRICT")
    )
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    identity: Mapped[str] = mapped_column(String(24))
