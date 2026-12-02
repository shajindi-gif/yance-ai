"""Validated drafts for two independently reviewed expense methodologies."""

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.services.qualifications.catalog import UniqueKeyLoader


class DraftMethod(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = Field(min_length=1, max_length=40)
    review_status: Literal["pending"]
    source_url: HttpUrl | None = None
    effective_on: date | None = None
    reviewed_by: None = None
    reviewed_at: None = None
    mappings: dict[str, str] = Field(default_factory=dict, max_length=0)

    @model_validator(mode="after")
    def validate_source(self):
        if self.effective_on and not self.source_url:
            raise ValueError("A dated draft needs a source")
        return self


class DraftReview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    high_tech: DraftMethod
    additional_deduction: DraftMethod


def load_review(file: Path) -> DraftReview:
    try:
        return DraftReview.model_validate(yaml.load(file.read_text(encoding="utf-8"), Loader=UniqueKeyLoader))
    except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"{file}: invalid RD methodology configuration") from exc


REVIEW = load_review(Path(__file__).resolve().parents[3] / "config" / "rd_ledger" / "review.yaml")


def pending_review() -> dict:
    return {
        key: {
            "status": method.review_status, "version": method.version, "amount": None,
            "reason": "待财税专家核对正式规则及企业凭证，当前展示原始归集金额。",
        }
        for key, method in (("high_tech", REVIEW.high_tech), ("additional_deduction", REVIEW.additional_deduction))
    }
