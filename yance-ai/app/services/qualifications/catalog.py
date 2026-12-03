"""Validated, source-addressed qualification configuration."""

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

EXTENDED_FLAG = "qualification_readiness"
LEGACY_KEYS = ("high_tech", "tech_sme", "specialized_sme")
NATIONAL_PILOT_KEYS = ("innovative_sme", "little_giant", "specialized_sme_current")


class RuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True, allow_inf_nan=False)


class ReviewedRule(RuleModel):
    review_status: Literal["draft", "expert_reviewed"] = "draft"
    reviewed_by: str | None = None
    reviewed_at: date | None = None

    @model_validator(mode="after")
    def review_has_provenance(self):
        if self.review_status == "expert_reviewed" and not (self.reviewed_by and self.reviewed_at):
            raise ValueError("Expert review requires reviewed_by and reviewed_at")
        return self


class Criterion(ReviewedRule):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    name: str = Field(min_length=1, max_length=180)
    kind: Literal["min_years_since", "min_years_at_previous_year_end", "listed_items", "manual", "min", "max", "rd_tiered"]
    anchor: str = ""
    fact: str | None = None
    threshold: float | None = None
    unit: str = ""
    tiers: tuple[tuple[float | None, float, str], ...] = ()
    note: str = ""
    source_policy_title: str | None = None

    @model_validator(mode="after")
    def validate_rule(self):
        if self.kind == "rd_tiered":
            boundaries = [row[0] for row in self.tiers[:-1]]
            if (not self.tiers or self.tiers[-1][0] is not None
                    or any(x is None or x <= 0 for x in boundaries)
                    or any(x >= y for x, y in zip(boundaries, boundaries[1:], strict=False))
                    or any(not anchor.strip() or not 0 <= value <= 100 for _, value, anchor in self.tiers)):
                raise ValueError("Invalid revenue tiers")
        elif not self.anchor:
            raise ValueError("Missing policy anchor")
        if self.kind != "manual" and not self.fact:
            raise ValueError("Missing enterprise fact")
        if self.kind in {"min", "max", "min_years_since", "min_years_at_previous_year_end"}:
            if self.threshold is None or (self.kind.startswith("min_years") and (
                self.threshold <= 0 or not self.threshold.is_integer()
            )):
                raise ValueError("Invalid threshold")
        return self


class OfficialSource(RuleModel):
    issuer: str = Field(min_length=1)
    urls: tuple[str, ...] = Field(min_length=1)
    effective_on: date

    @model_validator(mode="after")
    def validate_urls(self):
        if any(not url.startswith("https://") for url in self.urls):
            raise ValueError("Expected HTTPS source URLs")
        return self


class Qualification(ReviewedRule):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    name: str = Field(min_length=1)
    policy_titles: tuple[str, ...] = Field(min_length=1)
    reference: str
    held_field: str
    criteria: tuple[Criterion, ...] = Field(min_length=1)
    certified_field: str | None = None
    validity_years: int | None = Field(default=None, gt=0)
    notes: tuple[str, ...] = ()
    anchor: str | None = None
    source: OfficialSource | None = None
    ends_on: date | None = None
    section_end: str | None = None

    @model_validator(mode="after")
    def validate_qualification(self):
        if len({rule.key for rule in self.criteria}) != len(self.criteria):
            raise ValueError("Duplicate criterion keys")
        if self.source and (not self.anchor or any(
            rule.source_policy_title not in self.policy_titles for rule in self.criteria
        )):
            raise ValueError("Loaded rules require explicit source titles and a qualification anchor")
        if bool(self.certified_field) != bool(self.validity_years):
            raise ValueError("Certification date and term must be configured together")
        return self


class Obligation(ReviewedRule):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    qualification_key: str
    title: str = Field(min_length=1)
    source_policy_title: str = Field(min_length=1)
    source: OfficialSource
    anchor: str = Field(min_length=1)
    detail: str
    month: int | None = Field(default=None, ge=1, le=12)

    @model_validator(mode="after")
    def fixed_date_has_clause(self):
        if self.month is not None and f"{self.month}月底前" not in self.anchor:
            raise ValueError("Fixed month-end must appear in the policy anchor")
        return self


class CatalogFile(RuleModel):
    qualifications: tuple[Qualification, ...] = ()
    obligations: tuple[Obligation, ...] = ()


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        pairs = self.construct_pairs(node, deep=deep)
        if len({key for key, _ in pairs}) != len(pairs):
            raise ValueError("Duplicate YAML mapping key")
        return dict(pairs)


def load_catalog(directory: Path) -> tuple[tuple[Qualification, ...], tuple[Obligation, ...]]:
    qualifications, obligations = [], []
    paths = sorted(directory.glob("*.yaml"))
    if not paths:
        raise ValueError(f"{directory}: qualification catalog missing")
    for path in paths:
        try:
            raw = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
            document = CatalogFile.model_validate(raw)
        except (TypeError, ValueError, yaml.YAMLError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        qualifications.extend(document.qualifications)
        obligations.extend(document.obligations)
    for entries in (qualifications, obligations):
        if len({entry.key for entry in entries}) != len(entries):
            raise ValueError(f"{directory}: duplicate catalog identifiers")
    by_key = {qualification.key: qualification for qualification in qualifications}
    if set((*LEGACY_KEYS, *NATIONAL_PILOT_KEYS)) - by_key.keys():
        raise ValueError(f"{directory}: missing required qualifications")
    if by_key["specialized_sme"].ends_on is None:
        raise ValueError(f"{directory}: specialized_sme requires legacy rule expiry")
    if any(obligation.qualification_key not in LEGACY_KEYS for obligation in obligations):
        raise ValueError(f"{directory}: unknown obligation qualification")
    return tuple(qualifications), tuple(obligations)


_catalog_directory = Path(__file__).resolve().parents[3] / "config" / "qualifications"
_catalog, OBLIGATIONS = load_catalog(_catalog_directory)
QUALIFICATIONS = tuple(next(entry for entry in _catalog if entry.key == key) for key in LEGACY_KEYS)
EXTENDED_QUALIFICATIONS = tuple(entry for entry in _catalog if entry.key not in LEGACY_KEYS)


def checkup_catalog(*, expanded: bool, today: date) -> tuple[Qualification, ...]:
    if not expanded:
        return QUALIFICATIONS
    current = next(entry for entry in EXTENDED_QUALIFICATIONS if entry.key == "specialized_sme_current")
    legacy = QUALIFICATIONS[-1]
    selected = current.model_copy(update={"key": legacy.key}) if today >= legacy.ends_on else legacy
    return (*QUALIFICATIONS[:-1], selected, *(entry for entry in EXTENDED_QUALIFICATIONS if entry is not current))
