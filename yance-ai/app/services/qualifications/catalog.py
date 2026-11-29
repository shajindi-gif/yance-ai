"""Qualification criteria catalog for the free self-check.

Every criterion is anchored to a short literal phrase that must be found, verbatim,
in the latest stored version of the named policy before the criterion is judged.
Thresholds are written into the anchors on purpose: when the anchor verifies, the
number used for the comparison is confirmed by the source text itself.

NOT YET EXPERT-REVIEWED: anchors, thresholds and the list of criteria were written
from the published measures and must be checked by a policy specialist. Runtime
verification protects against a wrong anchor or number (that criterion is then not
judged), but not against a criterion missing from this list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Kind = Literal["min_years_since", "listed_items", "manual", "min", "max", "rd_tiered"]


@dataclass(frozen=True)
class Criterion:
    key: str
    name: str
    kind: Kind
    anchor: str = ""
    fact: str | None = None
    threshold: float | None = None
    unit: str = ""
    # rd_tiered only: (revenue ceiling in yuan or None for "above", min ratio %, anchor)
    tiers: tuple[tuple[float | None, float, str], ...] = ()
    note: str = ""


@dataclass(frozen=True)
class Qualification:
    key: str
    name: str
    policy_titles: tuple[str, ...]
    reference: str
    held_field: str
    criteria: tuple[Criterion, ...]
    certified_field: str | None = None
    validity_years: int | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)


HIGH_TECH = Qualification(
    key="high_tech",
    name="高新技术企业",
    policy_titles=("高新技术企业认定管理办法",),
    reference="《高新技术企业认定管理办法》（国科发火〔2016〕32号）",
    held_field="high_tech_status",
    certified_field="high_tech_certified_at",
    validity_years=3,
    criteria=(
        Criterion("founded", "注册成立一年以上", "min_years_since", "注册成立一年以上", "founded_date", 1, "年"),
        Criterion(
            "core_ip", "拥有核心支持作用的知识产权", "listed_items", "核心支持作用的知识产权",
            "intellectual_property", note="需确认这些知识产权对主要产品（服务）在技术上发挥核心支持作用",
        ),
        Criterion("tech_field", "技术属于国家重点支持的高新技术领域", "manual", "国家重点支持的高新技术领域"),
        Criterion("tech_staff", "科技人员占职工总数比例", "min", "职工总数的比例不低于10%", "tech_staff_ratio", 10, "%"),
        Criterion(
            "rd_ratio", "研发费用占销售收入比例", "rd_tiered", fact="rd_expense_ratio",
            tiers=(
                (50_000_000, 5, "比例不低于5%"),
                (200_000_000, 4, "比例不低于4%"),
                (None, 3, "比例不低于3%"),
            ),
            note="认定办法按近三个会计年度合计计算；画像中只有一个比例，请按三年合计核对",
        ),
        Criterion(
            "high_tech_revenue", "高新技术产品（服务）收入占比", "min", "同期总收入的比例不低于60%",
            "high_tech_revenue_ratio", 60, "%",
        ),
        Criterion("innovation", "创新能力评价达到要求", "manual", "创新能力评价应达到相应要求"),
        Criterion("no_incident", "申请前一年内无重大安全、质量事故或严重环境违法", "manual", "重大安全、重大质量事故或严重环境违法行为"),
    ),
)

TECH_SME = Qualification(
    key="tech_sme",
    name="科技型中小企业",
    policy_titles=("科技型中小企业评价办法",),
    reference="《科技型中小企业评价办法》",
    held_field="tech_sme_status",
    criteria=(
        Criterion("staff", "职工总数", "max", "职工总数不超过500人", "employee_count", 500, "人"),
        Criterion("revenue", "年销售收入", "max", "年销售收入不超过2亿元", "annual_revenue", 200_000_000, "元"),
        Criterion("assets", "资产总额", "max", "资产总额不超过2亿元", "total_assets", 200_000_000, "元"),
        Criterion("score", "综合评价得分", "manual", "综合评价得分不低于60分"),
    ),
    notes=("科技型中小企业每年需重新评价，各地评价时间不同，本体检不做到期提醒。",),
)

SPECIALIZED_SME = Qualification(
    key="specialized_sme",
    name="专精特新中小企业",
    policy_titles=("优质中小企业梯度培育管理暂行办法",),
    reference="《优质中小企业梯度培育管理暂行办法》",
    held_field="specialized_sme_status",
    certified_field="specialized_sme_certified_at",
    validity_years=3,
    criteria=(
        Criterion("niche_years", "从事特定细分市场时间达到 2 年以上", "manual", "从事特定细分市场时间达到2年以上"),
        Criterion("rd_amount", "上年度研发费用总额", "min", "研发费用总额不低于100万元", "rd_expense_amount", 1_000_000, "元"),
        Criterion("rd_ratio", "研发费用占营业收入比重", "min", "占营业收入总额比重不低于3%", "rd_expense_ratio", 3, "%"),
        Criterion("score", "专精特新评价指标得分", "manual", "得分达到60分以上"),
    ),
)

QUALIFICATIONS: tuple[Qualification, ...] = (HIGH_TECH, TECH_SME, SPECIALIZED_SME)
