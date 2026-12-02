"""Enterprise IP register with customer-confirmed records and scoped sources."""

import re
import unicodedata
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.models.models import (
    Company,
    CompanyProfile,
    Document,
    DocumentFactCandidate,
    IPAsset,
    IPProductLink,
    Membership,
    User,
    UserRole,
)
from app.services.billing.plan_features import tracking_company_scopes
from app.services.enterprise.audit import record_audit
from app.services.enterprise.flags import effective_flags
from app.services.notifications.deadlines import add_notification
from app.services.qualifications.checkup import CHINA_TIME
from app.services.qualifications.evidence import USABLE_DOCUMENT
from app.services.qualifications.reminders import tracking_policy

FLAG = "ip_register"
WRITE_ROLES = (UserRole.owner, UserRole.admin, UserRole.member)
PATENTS = {"invention", "utility_model", "design"}
KIND_LABELS = {
    "invention": "发明专利", "utility_model": "实用新型", "design": "外观设计",
    "software": "软件著作权", "layout": "集成电路布图设计", "other": "其他",
}
STATUS_LABELS = {"pending": "申请中", "active": "有效", "expired": "已到期", "inactive": "已失效"}
ACQUISITION_LABELS = {"self": "自主研发", "assigned": "受让", "donated": "受赠", "merger": "并购", "other": "其他"}


def number_key(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).upper()


class AssetData(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["invention", "utility_model", "design", "software", "layout", "other"]
    number: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=240)
    status: Literal["pending", "active", "expired", "inactive"]
    acquisition: Literal["self", "assigned", "donated", "merger", "other"] | None = None
    filed_on: date | None = None
    granted_on: date | None = None
    expires_on: date | None = None
    next_fee_due_on: date | None = None
    source_document_id: UUID | None = None
    products: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("number")
    @classmethod
    def validate_number(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.()/_-]{0,99}", number_key(value)):
            raise ValueError("请输入完整编号，保留前导零及正式编号中的标点")
        return value

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        if any(ord(char) < 32 and char not in "\t\n\r" for char in value):
            raise ValueError("名称包含无效字符")
        return value

    @field_validator("products")
    @classmethod
    def validate_products(cls, values: list[str]) -> list[str]:
        if any(not value or len(value) > 240 or "\n" in value or "\r" in value for value in values):
            raise ValueError("产品名称格式无效")
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def validate_dates(self):
        chronology = [date_ for date_ in (self.filed_on, self.granted_on, self.expires_on) if date_]
        if chronology != sorted(chronology):
            raise ValueError("申请、授权、到期日期顺序有误")
        if self.next_fee_due_on and (
            self.kind not in PATENTS or self.status != "active"
            or (self.granted_on and self.next_fee_due_on < self.granted_on)
            or (self.expires_on and self.next_fee_due_on > self.expires_on)
        ):
            raise ValueError("年费日期仅适用于有效专利，且须落在授权和到期日期之间")
        return self


def _assets(company: Company):
    return select(IPAsset).where(IPAsset.company_id == company.id, IPAsset.tenant_id == company.tenant_id)


def _available_documents(company: Company):
    return select(Document).where(Document.company_id == company.id, Document.tenant_id == company.tenant_id, *USABLE_DOCUMENT)


def available_options(db: Session, company: Company, *, include_candidates: bool = False) -> tuple[list[str], dict]:
    profile = db.scalar(select(CompanyProfile).where(
        CompanyProfile.tenant_id == company.tenant_id, CompanyProfile.company_id == company.id,
    ))
    values = (profile.draft_json or {}).get("core_products", []) if profile else []
    products = list(dict.fromkeys(value.strip() for value in values
                                  if isinstance(value, str) and value.strip() and len(value) <= 240
                                  and "\n" not in value and "\r" not in value)) if isinstance(values, list) else []
    docs = list(db.scalars(_available_documents(company).order_by(Document.created_at.desc())))
    by_id = {doc.id: {"id": str(doc.id), "label": doc.filename, "checksum": doc.checksum_sha256} for doc in docs}
    if include_candidates and by_id:
        for row in db.scalars(select(DocumentFactCandidate).where(
            DocumentFactCandidate.tenant_id == company.tenant_id, DocumentFactCandidate.company_id == company.id,
            DocumentFactCandidate.document_id.in_(by_id), DocumentFactCandidate.field_key == "intellectual_property",
            DocumentFactCandidate.status == "accepted",
        ).order_by(DocumentFactCandidate.reviewed_at.desc(), DocumentFactCandidate.id)):
            value = (row.value_json or {}).get("value")
            titles = value if isinstance(value, list) else [value]
            current = by_id[row.document_id].setdefault("candidate_titles", [])
            for title in titles:
                if isinstance(title, str) and title and len(title) <= 240 and title not in current:
                    current.append(title)
    return products, by_id


def sources_match(asset: IPAsset, documents: dict) -> bool:
    if not asset.source_document_id:
        return not asset.source_checksum
    return bool((doc := documents.get(asset.source_document_id)) and doc["checksum"] == asset.source_checksum)


def asset_data(asset: IPAsset, products: list[str]) -> dict:
    return {
        "kind": asset.kind, "number": asset.number, "title": asset.title, "status": asset.status,
        "acquisition": asset.acquisition, "filed_on": asset.filed_on, "granted_on": asset.granted_on,
        "expires_on": asset.expires_on, "next_fee_due_on": asset.next_fee_due_on, "products": products,
        "source_document_id": asset.source_document_id,
    }


def existing_register(db: Session, company: Company):
    records = list(db.scalars(_assets(company).order_by(IPAsset.created_at.desc(), IPAsset.id)))
    products: dict[UUID, list[str]] = {asset.id: [] for asset in records}
    if products:
        for asset_id, name in db.execute(select(IPProductLink.asset_id, IPProductLink.product_name).where(
            IPProductLink.tenant_id == company.tenant_id, IPProductLink.asset_id.in_(products),
        ).order_by(IPProductLink.product_name)):
            products[asset_id].append(name)
    return records, products


def effective_status(asset: IPAsset, today: date) -> str:
    if asset.status == "active":
        if asset.expires_on and asset.expires_on < today:
            return "expired"
        if asset.granted_on and asset.granted_on > today:
            return "pending"
    return asset.status


def register_view(db: Session, company: Company, *, can_edit: bool) -> dict:
    today = datetime.now(CHINA_TIME).date()
    records, associations = existing_register(db, company)
    products, docs = available_options(db, company, include_candidates=can_edit)
    return {
        "can_edit": can_edit,
        "products": products if can_edit else [],
        "documents": [{k: v for k, v in doc.items() if k != "checksum"} for doc in docs.values()] if can_edit else [],
        "items": [
            {**asset_data(asset, associations[asset.id]), "id": str(asset.id), "updated_at": asset.updated_at,
             "effective_status": effective_status(asset, today),
             "source_document_id": asset.source_document_id if sources_match(asset, docs) else None,
             "source_status": "unavailable" if not sources_match(asset, docs)
             else "available" if asset.source_document_id else "not_provided"}
            for asset in records
        ],
    }


def validate_references(data: AssetData, products: list[str], documents: dict) -> None:
    if set(data.products) - set(products):
        raise HTTPException(422, "请先在本企业资料中保存产品，再关联知识产权")
    if data.source_document_id and data.source_document_id not in documents:
        raise HTTPException(404, "该企业没有可用的对应来源文件")


def save_asset(db: Session, company: Company, data: AssetData, *, actor: UUID, documents: dict,
               asset: IPAsset | None = None, check_duplicate: bool = True) -> IPAsset:
    key = number_key(data.number)
    if check_duplicate:
        duplicate = db.scalar(_assets(company).where(IPAsset.kind == data.kind, IPAsset.number_key == key))
        if duplicate and (asset is None or duplicate.id != asset.id):
            raise HTTPException(409, "本企业已有相同类别及编号的知识产权")
    verb = "updated" if asset else "recorded"
    if asset is None:
        asset = IPAsset(company_id=company.id, tenant_id=company.tenant_id)
    prior_source = asset.source_document_id
    payload = data.model_dump(exclude={"products"})
    for field, value in payload.items():
        setattr(asset, field, value)
    asset.number_key = key
    asset.updated_by = actor
    asset.updated_at = datetime.now(UTC)
    asset.source_checksum = documents[data.source_document_id]["checksum"] if data.source_document_id else None
    db.add(asset)
    db.flush()
    db.execute(delete(IPProductLink).where(IPProductLink.asset_id == asset.id, IPProductLink.tenant_id == company.tenant_id))
    db.add_all(IPProductLink(tenant_id=company.tenant_id, asset_id=asset.id, product_name=name) for name in data.products)
    if check_duplicate:
        record_audit(db, tenant_id=company.tenant_id, actor_user_id=actor, action=f"ip_register.{verb}",
                     resource_type="ip_asset", resource_id=str(asset.id), details={
                         "company_id": str(company.id),
                         "previous_source_document_id": str(prior_source) if prior_source else None,
                         "source_document_id": str(asset.source_document_id) if asset.source_document_id else None,
                     })
    return asset


def get_asset(db: Session, company: Company, asset_id: UUID):
    asset = db.scalar(_assets(company).where(IPAsset.id == asset_id))
    if not asset:
        raise HTTPException(404, "知识产权记录不存在")
    return asset


def readiness_assets(db: Session, company: Company, *, today: date) -> list[dict]:
    records, associations = existing_register(db, company)
    products, documents = available_options(db, company)
    return [
        {"id": str(asset.id), "title": asset.title, "kind": asset.kind, "acquisition": asset.acquisition,
         "products": [value for value in associations[asset.id] if value in products],
         "source_document_id": str(asset.source_document_id) if asset.source_document_id else None}
        for asset in records
        if effective_status(asset, today) == "active" and sources_match(asset, documents)
    ]


def apply_readiness(db: Session, company: Company, result: dict) -> None:
    assets = readiness_assets(db, company, today=date.fromisoformat(result["generated_on"]))
    supported = {("high_tech", "core_ip"), ("specialized_sme", "ip"), ("little_giant", "ip")}
    for qualification in result["qualifications"]:
        for criterion in qualification["criteria"]:
            if (qualification["key"], criterion["key"]) not in supported:
                continue
            criterion["ip_register"] = {"total": len(assets), "items": assets[:25]}
            if not criterion["source"] or qualification["key"] != "high_tech":
                continue
            old = criterion["status"]
            status = "needs_review" if assets else "missing_info"
            qualification["counts"][old] -= 1
            qualification["counts"][status] = qualification["counts"].get(status, 0) + 1
            criterion["status"] = status
            criterion["reason"] = "请核对有效台账记录是否支持主要产品。" if assets else "台账暂无企业确认且有效的知识产权。"


def scan_ip_dates(db: Session, *, now: datetime | None = None) -> int:
    moment = now or datetime.now(UTC)
    today = moment.astimezone(CHINA_TIME).date()
    start, end = today - timedelta(days=7), today + timedelta(days=30)
    tracking_default, overrides = tracking_policy(db)
    paid = tracking_company_scopes(db, moment)
    tenants = {tenant for tenant, active in overrides.items() if active} | {tenant for tenant, _ in paid}
    if not tracking_default and not tenants:
        return 0

    query = select(IPAsset).join(Company, (Company.id == IPAsset.company_id) & (Company.tenant_id == IPAsset.tenant_id)).where(
        IPAsset.status == "active",
        or_(IPAsset.next_fee_due_on.between(start, end), IPAsset.expires_on.between(start, end)),
    )
    if not tracking_default:
        query = query.where(IPAsset.tenant_id.in_(tenants))
    recipients: dict = {}
    created = 0
    for asset in db.scalars(query):
        tenant = asset.tenant_id
        if overrides.get(tenant) is False or (
            not overrides.get(tenant, tracking_default) and (tenant, asset.company_id) not in paid
        ):
            continue
        if asset.source_document_id and not db.scalar(select(Document.id).where(
            Document.id == asset.source_document_id, Document.company_id == asset.company_id,
            Document.tenant_id == tenant, Document.checksum_sha256 == asset.source_checksum, *USABLE_DOCUMENT,
        )):
            continue
        if tenant not in recipients:
            recipients[tenant] = list(db.scalars(select(Membership.user_id).join(User,
                (User.id == Membership.user_id) & (User.tenant_id == Membership.tenant_id)).where(
                Membership.tenant_id == tenant, Membership.status == "active",
                Membership.role.in_((UserRole.owner, UserRole.admin)), User.is_active.is_(True),
            ))) if effective_flags(db, tenant).get(FLAG, False) else []
        for event, label, due in (
            ("fee", "年费", asset.next_fee_due_on if asset.kind in PATENTS and (not asset.expires_on or asset.expires_on >= today) else None),
            ("expiry", "权利有效期", asset.expires_on),
        ):
            if not due or not start <= due <= end:
                continue
            delta = (due - today).days
            stage = "past" if delta < 0 else "7d" if delta <= 7 else "30d"
            for user in recipients[tenant]:
                created += add_notification(
                    db, tenant_id=tenant, user_id=user, kind="ip_register_due",
                    title=f"知识产权{label}{'日期已过' if delta < 0 else '即将到期'}",
                    body=f"企业登记日期为 {due.isoformat()}。请回台账核对实际状态。",
                    dedup_key=f"ip:{asset.id}:{event}:{due}:{stage}:{user}",
                    entity_type="company", entity_id=str(asset.company_id),
                )
    if created:
        db.commit()
    return created
