"""Synthetic recognition lists. No customer records or external calls."""
from datetime import date

import pymupdf
import pytest


def html_table(*rows):
    return "<table>" + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    ) + "</table>"


def test_html_preserves_exact_row_location_and_rejects_partial_tables():
    from app.services.recognition.parser import parse_rows

    payload = html_table(("序号", "企业名称", "所属区", "统一社会信用代码"),
                         ("1", "合成甲科技", "浦东新区", "99000000000000001X")).encode()
    rows = parse_rows(payload, "text/html", expected=1)
    assert [(row.company_name, row.district, row.locator) for row in rows] == [
        ("合成甲科技", "浦东新区", {"table": 1, "row": 2})
    ]
    for invalid, count in ((payload.replace(b"<td>1", b"<td rowspan='2'>1"), 1), (payload, 2)):
        with pytest.raises(ValueError):
            parse_rows(invalid, "text/html", expected=count)


def test_pdf_keeps_page_and_table_locator_and_refuses_unreadable_pages():
    from app.services.recognition.parser import parse_rows

    with pymupdf.open() as doc:
        page = doc.new_page()
        for x in (40, 95, 245, 410):
            page.draw_line((x, 50), (x, 110))
        for y in (50, 80, 110):
            page.draw_line((40, y), (410, y))
        for x, header, value in zip((45, 100, 250), ("序号", "企业名称", "统一社会信用代码"),
                                    ("1", "合成甲科技", "99000000000000001X"), strict=True):
            page.insert_text((x, 70), header, fontname="china-s", fontsize=8)
            page.insert_text((x, 100), value, fontname="china-s", fontsize=8)
        rows = parse_rows(doc.tobytes(), "application/pdf", expected=1)
        assert rows[0].locator == {"page": 1, "table": 1, "row": 2}
        assert rows[0].company_name == "合成甲科技"
        doc.new_page()
        with pytest.raises(ValueError):
            parse_rows(doc.tobytes(), "application/pdf", expected=1)


def test_invalid_credit_code_or_ambiguous_identity_never_becomes_name_match():
    from app.services.recognition.parser import parse_rows

    headers = ("企业名称", "统一社会信用代码")
    for rows in [(("合成甲科技", "99000000000000001Z"),),
                 (("合成甲科技", "99000000000000001X"), ("合成乙科技", "99000000000000001X")),
                 (("合成甲科技", ""), ("合成甲科技", ""))]:
        with pytest.raises(ValueError):
            parse_rows(html_table(headers, *rows).encode(), "text/html", expected=len(rows))
    rows = parse_rows(html_table(headers, ("合成甲科技", "")).encode(), "text/html", expected=1)
    assert rows[0].credit_code is None and rows[0].district is None
    assert rows[0].recognized_on is None
    dated = parse_rows(html_table(("企业名称", "认定日期"), ("合成甲科技", "2025年12月1日")).encode(),
                       "text/html", expected=1)
    assert dated[0].recognized_on == date(2025, 12, 1)


def test_recognition_endpoint_is_scoped_and_feature_gated():
    import os

    from fastapi.testclient import TestClient
    from test_qualification_checkup import _enable, _register

    from app.main import app

    if os.getenv("APP_ENV") != "test":
        pytest.skip("isolated PostgreSQL required")
    with TestClient(app) as client:
        owner, company = _register(client)
        outsider, other = _register(client)
        path = f"/api/v1/companies/{company['id']}/recognition-announcements"
        assert client.get(path, headers=owner).status_code == 404
        for org in (company, other):
            _enable(org["tenant_id"], "recognition_announcements")
        assert client.get(path, headers=outsider).status_code == 404
        response = client.get(path, headers=owner)
        assert response.status_code == 200
        assert response.json()["matches"] == []
        assert response.json()["benchmark"]["count"] is None


SYNTHETIC_NAME = "合成资质体检企业"
SYNTHETIC_CODE = "99000000000000001X"
OTHER_CODE = "990000000000000021"


def _review(db, store, *, year, batch=1, revision=1, phase="formal", rows=(), day=None, revision_note="", phase_prefix=""):
    from datetime import UTC, datetime

    from app.models.policy_collection import PolicyRawEvidence
    from app.services.recognition.ingest import PHRASES, SOURCE_ID, ReviewedList

    day = day or date(year, 12, revision)
    date_text = f"发布日期：{day.isoformat()}"
    batch_text = f"{year}年上海市第{batch}批"
    phase_text = PHRASES[phase][0]
    table = html_table(("企业名称", "统一社会信用代码", "所属区", "认定日期"), *rows) if rows else ""
    payload = f"<h1>合成{batch_text}</h1><p>{phase_prefix}{phase_text}</p><p>{date_text}</p><p>{revision_note}</p>{table}".encode()
    url = f"https://stcsm.sh.gov.cn/synthetic/{year}-{batch}-{revision}-{phase}.html"
    now = datetime.now(UTC)
    stored = store.save(source_id=SOURCE_ID, url=url, payload=payload, content_type="text/html", fetched_at=now)
    row = PolicyRawEvidence(source_id=SOURCE_ID, purpose="document", url_normalized=url, final_url=url,
                            http_status=200, content_type="text/html", fetched_at=now, byte_size=stored.byte_size,
                            storage_path=stored.path, content_sha256=stored.sha256)
    db.add(row)
    db.flush()
    return ReviewedList(
        snapshot_id=row.id, announcement_sha256=stored.sha256, list_sha256=stored.sha256,
        year=year, batch=batch, revision=revision, phase=phase, published_on=day,
        batch_quote=batch_text, phase_quote=phase_text, expected_rows=len(rows), verified_by="合成测试审阅",
    )


@pytest.fixture
def recognition_clients():
    import os

    if os.getenv("APP_ENV") != "test":
        pytest.skip("isolated PostgreSQL required")
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        yield client


def _shanghai(db, company, code, *, district="浦东新区", city="上海市"):
    from uuid import UUID

    from app.models.models import Company
    from app.services.company_profiles import get_or_create_company_profile, publish_company_profile

    record = db.get(Company, UUID(company["id"]))
    record.province = record.city = city
    record.unified_credit_code = code
    profile = get_or_create_company_profile(db, record)
    profile.draft_json = {**profile.draft_json, "province": city, "city": city, "district": district}
    publish_company_profile(db, profile, created_by=None)


def test_import_match_review_aggregate_and_full_withdrawal(recognition_clients, tmp_path):
    from datetime import UTC, datetime
    from uuid import UUID

    from sqlalchemy import func, select
    from test_qualification_checkup import _enable, _register

    from app.core.db import SessionLocal
    from app.models.models import CompanyProfile, UserRole
    from app.models.recognition import RecognitionConfirmation
    from app.services.policy_collection.catalog import load_catalog
    from app.services.policy_collection.rawstore import RawEvidenceStore
    from app.services.qualifications.checkup import policy_day
    from app.services.recognition.ingest import ingest

    client = recognition_clients
    owner, company = _register(client)
    outsider, other = _register(client)
    for org in (company, other):
        _enable(org["tenant_id"], "recognition_announcements")
    year = policy_day(datetime.now(UTC)).year - 1
    catalog, store = load_catalog("config/policy_sources"), RawEvidenceStore(tmp_path)
    exact = (SYNTHETIC_NAME, SYNTHETIC_CODE, "浦东新区", "")
    alternative = ("合成外区科技", OTHER_CODE, "杨浦区", "")
    endpoint = f"/api/v1/companies/{company['id']}/recognition-announcements"
    other_url = f"/api/v1/companies/{other['id']}/recognition-announcements"

    with SessionLocal() as db:
        _shanghai(db, company, SYNTHETIC_CODE)
        _shanghai(db, other, OTHER_CODE)
        proposed = _review(db, store, year=year, phase="proposed", rows=(exact, alternative))
        assert ingest(db, catalog, store, proposed, dry_run=True) == {"status": "reviewed", "rows": 2}
        db.commit()
        assert client.get(endpoint, headers=owner).json()["matches"] == []
        result = ingest(db, catalog, store, proposed)
        assert result["status"] == "imported"
        assert ingest(db, catalog, store, proposed)["status"] == "unchanged"
        db.commit()

        proposal = client.get(endpoint, headers=owner).json()
        entry_id = proposal["matches"][0]["entry_id"]
        assert proposal["matches"][0]["phase"] == "proposed"
        assert proposal["benchmark"]["count"] is None
        assert client.post(f"{endpoint}/{entry_id}/confirm", headers=owner,
                           json={"verified_same_company": True}).status_code == 409

        negative = _review(db, store, year=year, revision=2, rows=(exact,), phase_prefix="尚未")
        with pytest.raises(ValueError, match="complete affirmative"):
            ingest(db, catalog, store, negative)

        formal_row = exact[:3] + (f"{year}-12-01",)
        formal = _review(db, store, year=year, revision=2, rows=(formal_row, alternative))
        assert ingest(db, catalog, store, formal)["rows"] == 2
        second = _review(db, store, year=year, batch=2, rows=(formal_row,))
        ingest(db, catalog, store, second)
        db.commit()

        board = client.get(endpoint, headers=owner).json()
        assert {item["phase"] for item in board["matches"]} == {"formal"}
        assert {item["recognized_on"] for item in board["matches"]} == {f"{year}-12-01"}
        assert board["benchmark"]["count"] == 1
        assert len(board["benchmark"]["sources"]) == 2
        assert client.get(other_url, headers=outsider).json()["matches"] == []
        first = next(item for item in board["matches"] if item["batch"] == 1)
        path = f"{endpoint}/{first['entry_id']}/confirm"
        body = {"verified_same_company": True}
        assert client.post(path, headers=outsider, json=body).status_code == 404
        assert client.post(path, headers=owner, json={"verified_same_company": False}).status_code == 422
        for _ in range(2):
            response = client.post(path, headers=owner, json=body)
            assert response.status_code == 200, response.text
            assert any(item["customer_confirmed"] for item in response.json()["matches"])
        assert db.scalar(select(func.count()).select_from(RecognitionConfirmation).where(
            RecognitionConfirmation.company_id == UUID(company["id"])
        )) == 1
        saved_profile = db.scalar(select(CompanyProfile).where(CompanyProfile.company_id == UUID(company["id"])))
        assert not saved_profile.draft_json.get("high_tech_certified_at")
        assert not saved_profile.draft_json.get("high_tech_status")

        silent_change = _review(db, store, year=year, revision=3, rows=(alternative,))
        with pytest.raises(ValueError, match="complete replacement"):
            ingest(db, catalog, store, silent_change)
        correction = _review(db, store, year=year, revision=3, rows=(alternative,),
                             revision_note="更正后的完整名单")
        ingest(db, catalog, store, correction)
        withdrawn = _review(db, store, year=year, revision=4, phase="withdrawn")
        ingest(db, catalog, store, withdrawn)
        assert ingest(db, catalog, store, proposed)["status"] == "unchanged"
        db.commit()
        current = client.get(endpoint, headers=owner).json()
        assert current["has_previous_review"] is True
        assert len(current["matches"]) == 1 and current["matches"][0]["batch"] == 2
        assert client.post(path, headers=owner, json=body).status_code == 404

        from app.models.models import Membership

        member = db.scalar(select(Membership).where(Membership.tenant_id == UUID(company["tenant_id"])))
        member.role = UserRole.viewer
        db.commit()
        latest = current["matches"][0]["entry_id"]
        assert client.post(f"{endpoint}/{latest}/confirm", headers=owner, json=body).status_code == 403


def test_same_name_is_review_only_and_tampered_snapshot_is_refused(recognition_clients, tmp_path):
    from datetime import UTC, datetime

    from test_qualification_checkup import _enable, _register

    from app.core.db import SessionLocal
    from app.models.policy_collection import PolicyRawEvidence
    from app.services.policy_collection.catalog import load_catalog
    from app.services.policy_collection.rawstore import RawEvidenceStore
    from app.services.qualifications.checkup import policy_day
    from app.services.recognition.ingest import ingest

    client = recognition_clients
    owner, company = _register(client)
    _enable(company["tenant_id"], "recognition_announcements")
    endpoint = f"/api/v1/companies/{company['id']}/recognition-announcements"
    year = policy_day(datetime.now(UTC)).year - 2
    catalog, store = load_catalog("config/policy_sources"), RawEvidenceStore(tmp_path)

    with SessionLocal() as db:
        _shanghai(db, company, OTHER_CODE, city="北京市")
        review = _review(db, store, year=year, rows=((SYNTHETIC_NAME, "", "浦东新区", ""),))
        snapshot = db.get(PolicyRawEvidence, review.snapshot_id)
        original_url = snapshot.final_url
        snapshot.final_url = "https://stcsm.sh.gov.cn.example.com/"
        with pytest.raises(ValueError, match="official notice"):
            ingest(db, catalog, store, review)
        snapshot.final_url = original_url
        with pytest.raises(ValueError, match="hash"):
            ingest(db, catalog, store, review.model_copy(update={"list_sha256": "a" * 64}))
        with pytest.raises(ValueError, match="phase quote"):
            ingest(db, catalog, store, review.model_copy(update={"phase": "proposed"}))
        ingest(db, catalog, store, review)
        db.commit()
        assert client.get(endpoint, headers=owner).json()["matches"] == []
        _shanghai(db, company, None, district="杨浦区")
        db.commit()
        assert client.get(endpoint, headers=owner).json()["matches"] == []
        _shanghai(db, company, OTHER_CODE)
        db.commit()
        matches = client.get(endpoint, headers=owner).json()["matches"]
        assert len(matches) == 1 and matches[0]["identity"] == "name_only"
        assert matches[0]["recognized_on"] is None
        assert matches[0]["customer_confirmed"] is False
        response = client.post(f"{endpoint}/{matches[0]['entry_id']}/confirm", headers=owner,
                               json={"verified_same_company": True})
        assert response.status_code == 200, response.text
        assert response.json()["matches"][0]["customer_confirmed"] is True


def test_numbered_notice_without_batch_stays_proposed(recognition_clients, tmp_path):
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models.recognition import RecognitionAnnouncement
    from app.services.policy_collection.catalog import load_catalog
    from app.services.policy_collection.rawstore import RawEvidenceStore
    from app.services.qualifications.checkup import policy_day
    from app.services.recognition.ingest import ingest

    store = RawEvidenceStore(tmp_path)
    year = policy_day(datetime.now(UTC)).year - 1
    catalog = load_catalog("config/policy_sources")
    number = f"沪高企认办〔{year}〕99999号"  # synthetic notice identifier
    with SessionLocal() as db:
        proposed = _review(db, store, year=year, batch=5, phase="proposed",
                           rows=((SYNTHETIC_NAME, "", "", ""),), revision_note=number)
        reference = proposed.model_copy(update={"batch": None, "batch_quote": None})
        with pytest.raises(ValueError, match="missing batch"):
            ingest(db, catalog, store, reference)
        with pytest.raises(ValueError, match="official notice number"):
            ingest(db, catalog, store, reference.model_copy(update={"notice_number": number.replace("99999", "1")}))
        reference = reference.model_copy(update={"notice_number": number})
        ingest(db, catalog, store, reference)
        db.flush()
        row = db.scalar(select(RecognitionAnnouncement).where(RecognitionAnnouncement.notice_number == number))
        assert row.batch is None and row.phase == "proposed"
        with pytest.raises(ValueError, match="missing batch"):
            ingest(db, catalog, store, reference.model_copy(update={"phase": "formal"}))
