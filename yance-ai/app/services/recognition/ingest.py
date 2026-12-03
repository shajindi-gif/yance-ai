"""Import explicitly reviewed Shanghai high-tech evidence from collector storage."""

import hashlib
import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.policy_collection import PolicyAttachment, PolicyRawEvidence
from app.models.recognition import RecognitionAnnouncement, RecognitionEntry
from app.services.policy_collection.catalog import Catalog
from app.services.policy_collection.rawstore import RawEvidenceStore
from app.services.policy_collection.urlguard import normalize_url
from app.services.qualifications.checkup import policy_day
from app.services.recognition.parser import MAX_BYTES, MAX_ROWS, normalized, parse_rows

SOURCE_ID = "prov_shanghai_stcsm"
CITY = "上海市"
KIND = "high_tech"
PHRASES = {
    "proposed": ("拟认定高新技术企业",),
    "formal": ("正式认定为高新技术企业", "认定为高新技术企业名单", "高新技术企业认定备案的公告"),
    "withdrawn": ("撤回整批名单", "撤销本批认定", "取消本批认定"),
}
SHA = r"^[a-f0-9]{64}$"
BLOCK_TAGS = frozenset({"title", "p", "div", "br", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6"})


class ReviewedList(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    snapshot_id: UUID
    attachment_id: UUID | None = None
    announcement_sha256: str = Field(pattern=SHA)
    list_sha256: str = Field(pattern=SHA)
    year: int = Field(ge=2000, le=2100)
    batch: int | None = Field(default=None, ge=1, le=20)
    notice_number: str | None = Field(default=None, min_length=9, max_length=80)
    revision: int = Field(ge=1, le=1000)
    phase: Literal["proposed", "formal", "withdrawn"]
    published_on: date
    batch_quote: str | None = Field(default=None, min_length=6, max_length=180)
    phase_quote: str = Field(min_length=6, max_length=240)
    expected_rows: int = Field(ge=0, le=MAX_ROWS)
    verified_by: str = Field(min_length=2, max_length=100)


class Notice(HTMLParser):
    def __init__(self, payload: bytes, content_type: str):
        super().__init__()
        self.parts: list[str] = []
        self.hrefs: list[str] = []
        self.hidden = 0
        match = re.search(r"charset\s*=\s*([\w-]+)", content_type, re.I)
        encoding = match.group(1).lower() if match else "utf-8-sig"
        if encoding not in {"utf-8", "utf-8-sig", "gb18030", "gbk", "gb2312"}:
            raise ValueError("unsupported announcement encoding")
        self.feed(payload.decode(encoding))
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style", "template"}:
            self.hidden += 1
        if tag in BLOCK_TAGS and not self.hidden:
            self.parts.append("\n")
        if tag == "a" and not self.hidden and attrs.get("href"):
            self.hrefs.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"} and self.hidden:
            self.hidden -= 1
        if tag in BLOCK_TAGS and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def key_for(review: ReviewedList) -> str:
    reference = f"batch:{review.batch}" if review.batch is not None else normalized(review.notice_number or "")
    return hashlib.sha256(f"{CITY}:{KIND}:{review.year}:{reference}".encode()).hexdigest()


def _allowed(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc.lower() == "stcsm.sh.gov.cn" and not parsed.fragment


def _bytes(store: RawEvidenceStore, record, expected_sha: str) -> bytes:
    if not record.storage_path or record.content_sha256 != expected_sha:
        raise ValueError("unexpected evidence hash, path or size")
    path = Path(record.storage_path).resolve()
    if store.root.resolve() not in path.parents or not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError("stored evidence path or size requires review")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if (not 0 < len(data) <= MAX_BYTES or hashlib.sha256(data).hexdigest() != expected_sha
            or (isinstance(record, PolicyRawEvidence) and len(data) != record.byte_size)):
        raise ValueError("stored evidence failed SHA-256 verification")
    return data


def _verify_notice(notice: Notice, review: ReviewedList) -> set[str]:
    text = normalized("".join(notice.parts)).replace(" ", "")
    batch = normalized(review.batch_quote or "").replace(" ", "")
    number = normalized(review.notice_number or "")
    phase = normalized(review.phase_quote).replace(" ", "")
    if number and (not re.fullmatch(rf"沪高企认办〔{review.year}〕[0-9]{{1,5}}号", number) or number not in text):
        raise ValueError("official notice number requires visible evidence")
    if review.batch is None:
        if not number or review.phase != "proposed" or review.revision != 1:
            raise ValueError("a missing batch is only allowed for a dated proposed notice with a verified number")
    else:
        cn = ("零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十")
        batch_cn = (cn[review.batch] if review.batch <= 10
                    else ("二十" if review.batch == 20 else "十" + cn[review.batch - 10]))
        if not batch or batch not in text or f"{review.year}年" not in batch or not any(
            f"第{value}批" in batch for value in (review.batch, batch_cn)
        ):
            raise ValueError("year and batch quote require review")
    if phase not in text or not any(marker in phase for marker in PHRASES[review.phase]):
        raise ValueError("phase quote is not supported by the announcement")
    sentences = {
        normalized(sentence).replace(" ", "")
        for sentence in re.split(r"[。！？；\n]+", "".join(notice.parts))
    }
    affirmative = {sentence for sentence in sentences if not any(
        marker in sentence for marker in ("拟", "征求意见", "未", "不", "并非", "否", "申请", "如需")
    )}
    if review.phase != "proposed" and phase not in affirmative:
        raise ValueError("formal or withdrawn phase requires a complete affirmative source sentence")
    if review.phase == "formal" and any(marker in phase for marker in ("撤销", "撤回", "取消")):
        raise ValueError("withdrawn language is not formal recognition")
    date_pattern = re.compile(r"(?:发布日期|发布时间)[：:]?" + str(review.published_on.year)
                              + rf"(?:年|-|/)0?{review.published_on.month}(?:月|-|/)0?{review.published_on.day}(?:日|(?=\D|$))")
    if not date_pattern.search(text):
        raise ValueError("publication date requires visible source evidence")
    return affirmative


def ingest(db: Session, catalog: Catalog, store: RawEvidenceStore, review: ReviewedList, *, dry_run=False) -> dict:
    source = next((source for source in catalog.sources if source.source_id == SOURCE_ID), None)
    if (not source or not source.enabled or source.verification_state != "document_verified"
            or source.province != CITY or source.city != CITY or not _allowed(source.entry_url)
            or "stcsm.sh.gov.cn" not in source.allowed_domains):
        raise ValueError("Shanghai recognition source is outside the verified catalogue")

    snapshot = db.get(PolicyRawEvidence, review.snapshot_id)
    if (not snapshot or snapshot.source_id != SOURCE_ID or snapshot.purpose != "document"
            or snapshot.http_status != 200 or not _allowed(snapshot.url_normalized)
            or not snapshot.final_url or not _allowed(snapshot.final_url)
            or not (snapshot.content_type or "").lower().startswith("text/html")
            or review.published_on.year < review.year or review.published_on > policy_day(snapshot.fetched_at)):
        raise ValueError("snapshot is not a supported official notice")
    notice = Notice(_bytes(store, snapshot, review.announcement_sha256), snapshot.content_type)
    assertions = _verify_notice(notice, review)

    source_url = snapshot.final_url
    list_url = source_url
    if review.phase == "withdrawn":
        if review.expected_rows or review.attachment_id or review.list_sha256 != review.announcement_sha256:
            raise ValueError("a full withdrawal must not include list entries")
        entries = []
    else:
        record = snapshot
        if review.attachment_id:
            attachment = db.get(PolicyAttachment, review.attachment_id)
            if (not attachment or not snapshot.policy_id or attachment.policy_id != snapshot.policy_id
                    or attachment.source_id != SOURCE_ID or not _allowed(attachment.url)):
                raise ValueError("attachment is not bound to the reviewed notice")
            targets = {normalize_url(urljoin(source_url, href)) for href in notice.hrefs
                       if _allowed(urljoin(source_url, href))}
            if normalize_url(attachment.url) not in targets:
                raise ValueError("announced attachment URL is missing from the snapshot")
            list_url = attachment.url
            record = attachment
        entries = parse_rows(_bytes(store, record, review.list_sha256), record.content_type or "",
                             expected=review.expected_rows)
        if any(row.recognized_on and (
            review.phase != "formal" or row.recognized_on > review.published_on
            or row.recognized_on.year < review.year
        ) for row in entries):
            raise ValueError("row recognition dates require review")

    key = key_for(review)
    if not dry_run:
        db.execute(select(func.pg_advisory_xact_lock(int.from_bytes(bytes.fromhex(key[:16]), "big", signed=True))))
    previous = db.scalar(select(RecognitionAnnouncement).where(
        RecognitionAnnouncement.batch_key == key
    ).order_by(RecognitionAnnouncement.revision.desc()).limit(1))
    existing = db.scalar(select(RecognitionAnnouncement).where(
        RecognitionAnnouncement.batch_key == key, RecognitionAnnouncement.revision == review.revision
    ))
    if existing:
        if (existing.source_sha256, existing.list_sha256, existing.phase, existing.published_on) != (
            review.announcement_sha256, review.list_sha256, review.phase, review.published_on
        ):
            raise ValueError("revision already binds different evidence")
        return {"status": "unchanged", "rows": len(entries), "id": str(existing.id)}
    if previous:
        if (review.revision != previous.revision + 1 or review.published_on < previous.published_on
                or snapshot.fetched_at < previous.observed_at
                or (previous.phase != "proposed" and review.phase == "proposed")):
            raise ValueError("revision cannot supersede the current evidence")
        if previous.phase == "formal" and review.phase == "formal" and not any(
            marker in assertions for marker in ("更正后的完整名单", "以本次公布的完整名单为准")
        ):
            raise ValueError("a formal correction needs an explicit complete replacement list")
        if previous.phase == "withdrawn":
            if review.phase != "formal" or "恢复本批认定" not in assertions:
                raise ValueError("a withdrawn batch needs a formal reinstatement notice")
    elif review.revision != 1 or review.phase == "withdrawn":
        raise ValueError("first revision must start with a proposed or formal list")
    if dry_run:
        return {"status": "reviewed", "rows": len(entries)}

    announcement = RecognitionAnnouncement(
        batch_key=key, revision=review.revision, kind=KIND, city=CITY, year=review.year, batch=review.batch,
        phase=review.phase, notice_number=review.notice_number,
        authority=source.authority, source_url=source_url, list_url=list_url,
        source_sha256=review.announcement_sha256, list_sha256=review.list_sha256, snapshot_id=snapshot.id,
        published_on=review.published_on, observed_at=snapshot.fetched_at, review_json=review.model_dump(mode="json"),
    )
    db.add(announcement)
    db.flush()
    db.add_all(RecognitionEntry(announcement_id=announcement.id, company_name=row.company_name,
                                credit_code=row.credit_code, district=row.district,
                                recognized_on=row.recognized_on, locator=row.locator) for row in entries)
    return {"status": "imported", "rows": len(entries), "id": str(announcement.id)}
