"""Discover and verify new collection sources from bare site roots.

Why this exists
---------------
Growing the catalog by hand does not scale: a "national high-tech zone" usually
publishes policy notices under a column whose path nobody can guess
(``/zwgk/zcfg/``, ``/xxgk/tzgg/``, ``/col/col1234/`` ...). Writing those by hand
produces catalogs full of dead entries, which is exactly how a collector ends up
with 1281 documents and a 0.19% hit rate.

This script takes **site roots** (the one URL that is easy to get right), then:

1. fetches the home page and scores every same-site link as a potential
   policy/notice column (政策/通知/公告/法规/申报/公示/文件 ...);
2. probes the best columns until one yields a real list;
3. verifies that list actually exposes documents (>=5 candidate links, first
   document parses to >=400 readable chars);
4. detects the pagination shape (``index_N.html`` / ``?page=N`` / none);
5. writes ready-to-use catalog YAML for the columns that passed, with the
   evidence attached in ``notes``.

Everything that fails is reported with a reason instead of being silently
written into the catalog.

Usage
-----
    python -m scripts.policy_collection.expand_sources \
        --roots config/policy_sources/candidates/roots_high_tech.yaml \
        --out config/policy_sources/high_tech_zones.yaml \
        --report /tmp/expand-hightech.json

The output file is a normal catalog file (``sources:`` list) picked up by
``config/policy_sources/*.yaml`` on the next load.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import socket
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.policy_collection.extract import (  # noqa: E402
    detect_page_count,
    extract_document_page,
    extract_list_entries,
    pagination_urls,
)

logger = logging.getLogger("expand_sources")

_ORIG_GETADDRINFO = socket.getaddrinfo


def _ipv4_only_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    """Force A-record resolution.

    Several government hosts publish both A and AAAA records but are only
    reachable over IPv4 from this host; letting getaddrinfo return the AAAA
    first produces EAI_FAMILY / address-family errors instead of a fallback.
    """
    try:
        infos = _ORIG_GETADDRINFO(host, port, socket.AF_INET, type, proto, flags)
    except socket.gaierror:
        infos = []
    if infos:
        return infos
    return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)


socket.getaddrinfo = _ipv4_only_getaddrinfo  # type: ignore[assignment]


# Government sites sit behind WAFs that reject non-browser agents outright
# (HTTP 403/412) and that only advertise A records for many hosts, so the probe
# must present a browser identity and force IPv4.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "sec-ch-ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

# Column names that carry policy value. Higher score = probed first.
COLUMN_HINTS: tuple[tuple[str, int], ...] = (
    ("政策法规", 100),
    ("政策文件", 98),
    ("政策", 90),
    ("通知公告", 88),
    ("通知", 80),
    ("公告", 76),
    ("申报", 74),
    ("法规", 70),
    ("公示", 66),
    ("文件", 60),
    ("政务公开", 55),
    ("信息公开", 50),
    ("科技创新", 45),
    ("科技", 40),
    ("新闻", 30),
    ("动态", 20),
)

POLICY_PATH_HINTS: tuple[str, ...] = (
    "zcfg",
    "zcwj",
    "tzgg",
    "tzgs",
    "gggs",
    "gfxwj",
    "zcjd",
    "xxgk",
    "zwgk",
    "kjzc",
    "kjcx",
)

# Links that are never a policy column.
SKIP_PATH_HINTS: tuple[str, ...] = (
    "login",
    "register",
    "javascript",
    "mailto",
    "download",
    "wzbs",
    "search",
    "sitemap",
)

MIN_LIST_ENTRIES = 5
MIN_DOCUMENT_CHARS = 400


@dataclass
class Candidate:
    prefix: str
    name: str
    authority: str
    level: str
    province: str
    city: str
    root_url: str
    channel: str = "policy_document"
    district: str | None = None
    extra_domains: list[str] = field(default_factory=list)


@dataclass
class ColumnProbe:
    url: str
    label: str
    entries: int = 0
    sample_url: str | None = None
    sample_chars: int = 0
    declared_pages: int = 0
    page_two_ok: bool = False
    page_parameter: str | None = None
    adapter: str = "generic_list"
    error: str | None = None
    valid: bool = False


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _same_site(candidate: str, root_host: str) -> bool:
    host = _host(candidate)
    if not host:
        return False
    if host == root_host:
        return True
    # ``gxq.example.gov.cn`` and ``www.example.gov.cn`` are the same publisher.
    parts = root_host.split(".")
    tail = ".".join(parts[-3:]) if len(parts) >= 3 else root_host
    return host.endswith(tail)


def _column_score(url: str, text: str) -> int:
    path = urlsplit(url).path.lower()
    if any(bad in path for bad in SKIP_PATH_HINTS):
        return 0
    score = 0
    for hint, weight in COLUMN_HINTS:
        if hint in text:
            score = max(score, weight)
    for hint in POLICY_PATH_HINTS:
        if hint in path:
            score = max(score, 70)
    # A column is a list, so it should look like a directory, not an article.
    if re.search(r"/(index|list|node\d*|col\d*|channel|more)[^/]*\.(html?|htm|shtml)$", path):
        score += 8
    if path.count("/") <= 1:
        score -= 10
    return score


def discover_columns(client: httpx.Client, cand: Candidate) -> list[tuple[int, str, str]]:
    """Return ``(score, url, label)`` for the likeliest policy columns."""
    response = client.get(cand.root_url, headers={"Referer": cand.root_url})
    response.raise_for_status()
    html = response.text
    base_host = _host(str(response.url))
    scored: dict[str, tuple[int, str, str]] = {}
    for match in re.finditer(
        r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', html, re.S | re.I
    ):
        href, label_html = match.group(1), match.group(2)
        absolute = urljoin(str(response.url), href.strip())
        if not absolute.startswith(("http://", "https://")):
            continue
        if not _same_site(absolute, base_host):
            continue
        label = re.sub(r"<[^>]+>", "", label_html).strip()[:40]
        score = _column_score(absolute, label)
        if score <= 0:
            continue
        key = urlsplit(absolute).path.rstrip("/")
        current = scored.get(key)
        if current is None or score > current[0]:
            scored[key] = (score, absolute, label)
    ranked = sorted(scored.values(), key=lambda item: -item[0])
    return ranked[:6]


def probe_column(client: httpx.Client, cand: Candidate, url: str, label: str) -> ColumnProbe:
    probe = ColumnProbe(url=url, label=label)
    try:
        response = client.get(url, headers={"Referer": cand.root_url})
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - probe must never raise
        probe.error = f"{type(exc).__name__}: {exc}"[:200]
        return probe
    final_url = str(response.url)
    html = response.text
    entries = extract_list_entries(html, final_url, link_pattern=None, same_host_only=True)
    probe.entries = len(entries)
    probe.declared_pages = detect_page_count(html, cap=50)

    if entries:
        sample = entries[0].url
        probe.sample_url = sample
        try:
            detail = client.get(sample, headers={"Referer": url})
            detail.raise_for_status()
            page = extract_document_page(detail.text, str(detail.url))
            text = page.text or ""
            probe.sample_chars = len(re.sub(r"\s+", "", text))
        except Exception as exc:  # noqa: BLE001
            probe.error = f"detail: {type(exc).__name__}: {exc}"[:200]

    # Pagination shape: does the site really serve a second screen?
    if probe.declared_pages > 1 or entries:
        try:
            deeper = pagination_urls(
                html, final_url, cap=3, page_parameter=None
            )
        except Exception:  # noqa: BLE001
            deeper = []
        if deeper:
            try:
                second = client.get(deeper[0], headers={"Referer": url})
                if second.status_code == 200:
                    page_entries = extract_list_entries(
                        second.text, str(second.url), link_pattern=None, same_host_only=True
                    )
                    probe.page_two_ok = len(page_entries) >= 3
                    if probe.page_two_ok and "page=" in deeper[0]:
                        probe.page_parameter = "page"
            except Exception:  # noqa: BLE001
                probe.page_two_ok = False

    probe.valid = probe.entries >= MIN_LIST_ENTRIES and probe.sample_chars >= MIN_DOCUMENT_CHARS
    if not probe.valid and not probe.error:
        if probe.entries < MIN_LIST_ENTRIES:
            probe.error = f"only {probe.entries} candidate links on the list page"
        else:
            probe.error = f"sample document only {probe.sample_chars} chars"
    return probe


# Path fragment -> semantic column slug, so regenerating the catalog does not
# churn source_id values (downstream cursors key on them).
SLUG_RULES: tuple[tuple[str, str], ...] = (
    ("zcwj", "policy_docs"),
    ("gfxwj", "regulations"),
    ("zcfg", "regulations"),
    ("zcjd", "interpretation"),
    ("tzgg", "notices"),
    ("ggtz", "notices"),
    ("tzgs", "notices"),
    ("gggs", "notices"),
    ("ggxxs", "notices"),
    ("zcyz", "industry"),
    ("rczc", "talents"),
    ("xxgk", "disclosure"),
    ("zfxxgk", "disclosure"),
    ("zwgk", "disclosure"),
    ("jcgk", "disclosure"),
    ("xwzx", "news"),
    ("keji", "keji"),
    ("news", "news"),
)

_INDEX_SUFFIX = re.compile(r"(?:/index\.(?:html?|shtml|jhtml|aspx)|\.(?:html?|shtml|jhtml|aspx))$", re.I)


def _column_slug(probe: "ColumnProbe", index: int) -> str:
    low = probe.url.lower()
    for key, slug in SLUG_RULES:
        if key in low:
            return slug
    return f"col{index}"


def _list_key(url: str) -> str:
    """Collapse index.html / trailing page 1 variants to one list identity."""
    parts = urlsplit(url)
    path = _INDEX_SUFFIX.sub("", parts.path.rstrip("/"))
    path = re.sub(r"/1$", "", path)
    return f"{parts.netloc.lower()}{path.lower()}"


def _is_detail_page(url: str) -> bool:
    parts = urlsplit(url)
    path = parts.path.lower()
    if "detail" in path or "content" in path:
        return True
    return bool(parts.query) and "list" not in path and "index" not in path


def build_source(
    cand: Candidate, probe: ColumnProbe, index: int, now: str
) -> dict:
    suffix = _column_slug(probe, index)
    source_id = f"{cand.prefix}_{suffix}"[:60]
    host = _host(probe.url)
    interval = 24 if cand.level == "national" else 24
    notes = [
        f"auto-discovered {now[:10]} from {cand.root_url} (column label: {probe.label})",
        f"list {probe.entries} links, sample document {probe.sample_chars} chars",
        f"pagination: {'index_N' if probe.page_two_ok else 'single page'}"
        f"{'/?page=' if probe.page_parameter else ''}",
    ]
    return {
        "source_id": source_id,
        "name": f"{cand.name}-{probe.label or '列表'}",
        "authority": cand.authority,
        "level": cand.level,
        "province": cand.province,
        "city": cand.city,
        **({"district": cand.district} if cand.district else {}),
        "channel": cand.channel,
        "entry_url": probe.url,
        "allowed_domains": sorted({host, *cand.extra_domains}),
        "adapter": probe.adapter,
        "check_interval_hours": interval,
        "page_parameter": probe.page_parameter,
        "enabled": True,
        "verification_state": "document_verified",
        "last_verified_at": now,
        "notes": "；".join(notes),
    }


def _finalize_sources(sources: list[dict]) -> list[dict]:
    """Drop detail pages, merge duplicates and guarantee unique source_id."""
    kept: dict[str, dict] = {}
    for item in sources:
        if _is_detail_page(item["entry_url"]):
            logger.info("drop detail page %s", item["entry_url"])
            continue
        key = _list_key(item["entry_url"])
        current = kept.get(key)
        if current is None or item["notes"] > current["notes"]:
            kept[key] = item
    final: list[dict] = []
    seen: dict[str, int] = {}
    for item in kept.values():
        base = item["source_id"]
        count = seen.get(base, 0) + 1
        seen[base] = count
        if count > 1:
            item["source_id"] = f"{base}_{count}"[:60]
        final.append(item)
    return sorted(final, key=lambda row: row["source_id"])


def expand(
    roots_path: Path,
    out_path: Path,
    report_path: Path,
    *,
    limit: int | None = None,
    workers: int = 6,
) -> int:
    payload = yaml.safe_load(roots_path.read_text(encoding="utf-8")) or {}
    candidates = [Candidate(**item) for item in payload.get("roots", [])]
    if limit:
        candidates = candidates[:limit]
    now = datetime.now(UTC).replace(microsecond=0).isoformat()

    sources: list[dict] = []
    report: list[dict] = []

    timeout = httpx.Timeout(25.0, connect=10.0)

    def work(cand: Candidate) -> dict:
        transport = httpx.HTTPTransport(retries=2, verify=False)
        with httpx.Client(
            transport=transport,
            timeout=timeout,
            headers=BROWSER_HEADERS,
            follow_redirects=True,
            verify=False,
        ) as client:
            row: dict = {
                "prefix": cand.prefix,
                "name": cand.name,
                "root_url": cand.root_url,
                "province": cand.province,
                "city": cand.city,
                "level": cand.level,
                "columns": [],
            }
            try:
                columns = discover_columns(client, cand)
            except Exception as exc:  # noqa: BLE001
                row["error"] = f"root unreachable: {type(exc).__name__}: {exc}"[:200]
                return row
            row["candidate_columns"] = [{"url": url, "label": label, "score": score} for score, url, label in columns]
            accepted: list[ColumnProbe] = []
            for score, url, label in columns:
                if len(accepted) >= 2:
                    break
                probe = probe_column(client, cand, url, label)
                row["columns"].append(
                    {
                        "url": probe.url,
                        "label": probe.label,
                        "entries": probe.entries,
                        "sample_chars": probe.sample_chars,
                        "declared_pages": probe.declared_pages,
                        "page_two_ok": probe.page_two_ok,
                        "valid": probe.valid,
                        "error": probe.error,
                    }
                )
                if probe.valid:
                    accepted.append(probe)
            row["accepted"] = len(accepted)
            row["_built"] = [
                build_source(cand, probe, index, now)
                for index, probe in enumerate(accepted, start=1)
            ]
            return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, cand): cand for cand in candidates}
        for future in as_completed(futures):
            cand = futures[future]
            try:
                row = future.result()
            except Exception as exc:  # noqa: BLE001
                row = {"prefix": cand.prefix, "root_url": cand.root_url, "error": str(exc)[:200]}
            built = row.pop("_built", [])
            sources.extend(built)
            report.append(row)
            status = "OK" if built else "SKIP"
            detail = (
                ", ".join(f"{item['source_id']}" for item in built)
                or row.get("error")
                or "; ".join(
                    f"{col['label']}:{col['error']}" for col in row.get("columns", [])[:2]
                )
            )
            print(f"[{status}] {cand.prefix:32s} {detail}")

    sources = _finalize_sources(sources)

    if sources:
        document = {
            "catalog_version": f"{out_path.stem}.{now[:10]}",
            "generated_at": now,
            "notes": (
                "由 scripts/policy_collection/expand_sources.py 自动发现并实测生成的来源。"
                "每个来源均通过列表可解析 + 首页正文抓取验证，失败候选记录在报告中未写入。"
            ),
            "sources": sources,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(
            {"generated_at": now, "roots": len(candidates), "accepted": len(sources), "report": report},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\naccepted {len(sources)} sources from {len(candidates)} roots -> {out_path}")
    return 0 if sources else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    return expand(
        Path(args.roots),
        Path(args.out),
        Path(args.report),
        limit=args.limit,
        workers=args.workers,
    )


if __name__ == "__main__":
    raise SystemExit(main())
