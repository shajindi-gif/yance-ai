"""Conservative, location-preserving parser for reviewed list formats."""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser

import pymupdf

MAX_BYTES = 16 * 1024 * 1024
MAX_PAGES = 100
MAX_ROWS = 10_000
ALPHABET = "0123456789ABCDEFGHJKLMNPQRTUWXY"
WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)
DISTRICTS = frozenset("浦东新区 黄浦区 徐汇区 长宁区 静安区 普陀区 虹口区 杨浦区 闵行区 宝山区 嘉定区 金山区 松江区 青浦区 奉贤区 崇明区".split())
HEADERS = {
    "company_name": {"企业名称", "单位名称"},
    "credit_code": {"统一社会信用代码", "统一信用代码"},
    "district": {"区", "所属区", "注册地", "所在区"},
    "recognized_on": {"认定日期"},
}


@dataclass(frozen=True)
class Entry:
    company_name: str
    credit_code: str | None
    district: str | None
    recognized_on: date | None
    locator: dict[str, int]


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def valid_credit_code(value: str) -> bool:
    if len(value) != 18 or any(char not in ALPHABET for char in value):
        return False
    total = sum(ALPHABET.index(char) * weight for char, weight in zip(value[:17], WEIGHTS, strict=True))
    return ALPHABET[(31 - total % 31) % 31] == value[-1]


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables: list[tuple[bool, list[list[str]]]] = []
        self.depth = 0
        self.bad = False
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self.depth == 0:
                self.bad, self.rows, self.row, self.cell = False, [], None, None
            else:
                self.bad = True
            self.depth += 1
        elif self.depth == 1:
            if tag in {"script", "style", "template"}:
                self.hidden += 1
                self.bad = True
            elif tag == "tr":
                self.bad |= self.row is not None
                self.row = []
            elif tag in {"td", "th"}:
                self.bad |= self.cell is not None or self.row is None
                self.bad |= any(key in {"rowspan", "colspan"} and value != "1" for key, value in attrs)
                self.cell = []

    def handle_data(self, data):
        if self.depth == 1 and self.cell is not None and not self.hidden:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if self.depth == 1:
            if tag in {"script", "style", "template"} and self.hidden:
                self.hidden -= 1
            elif tag in {"td", "th"}:
                if self.row is not None and self.cell is not None:
                    self.row.append("".join(self.cell))
                    self.cell = None
                else:
                    self.bad = True
            elif tag == "tr":
                if self.row is not None and self.cell is None:
                    self.rows.append(self.row)
                    self.row = None
                else:
                    self.bad = True
            elif tag == "table":
                self.tables.append((self.bad or self.row is not None, self.rows))
        if tag == "table" and self.depth:
            self.depth -= 1


def checked_date(value: str) -> date | None:
    if not value:
        return None
    match = re.fullmatch(r"(\d{4})(?:-|年)(\d{1,2})(?:-|月)(\d{1,2})日?", value)
    if not match:
        raise ValueError("recognition date requires review")
    return date(*(int(number) for number in match.groups()))


def _extract(rows, locator, malformed):
    if not rows:
        return None
    header = [normalized(value or "").replace(" ", "") for value in rows[0]]
    columns = {field: [i for i, name in enumerate(header) if name in aliases]
               for field, aliases in HEADERS.items()}
    if not columns["company_name"]:
        return None
    if malformed or any(len(indexes) > 1 for indexes in columns.values()):
        raise ValueError("ambiguous list header or merged table")
    entries = []
    for index, cells in enumerate(rows[1:], 2):
        if not any(cells):
            continue
        if len(cells) != len(header) or None in cells:
            raise ValueError("incomplete or merged row")
        data = {field: normalized(cells[indexes[0]]) if indexes else "" for field, indexes in columns.items()}
        name, code, district = data["company_name"], data["credit_code"].upper(), data["district"]
        if not 2 <= len(name) <= 240 or any(unicodedata.category(char).startswith("C") for char in name):
            raise ValueError("company name requires review")
        if code and not valid_credit_code(code):
            raise ValueError("credit code requires review")
        if district and district not in DISTRICTS:
            raise ValueError("district requires review")
        entries.append(Entry(name, code or None, district or None, checked_date(data["recognized_on"]),
                             {**locator, "row": index}))
    return entries


def parse_rows(payload: bytes, content_type: str, *, expected: int) -> list[Entry]:
    if not 1 <= expected <= MAX_ROWS or not 0 < len(payload) <= MAX_BYTES:
        raise ValueError("list size requires review")
    mime = content_type.split(";", 1)[0].lower().strip()
    entries: list[Entry] = []
    if mime in {"text/html", "application/xhtml+xml"}:
        match = re.search(r"charset\s*=\s*([\w-]+)", content_type, re.I)
        encoding = match.group(1).lower() if match else "utf-8-sig"
        if encoding not in {"utf-8", "utf-8-sig", "gb18030", "gbk", "gb2312"}:
            raise ValueError("unsupported HTML encoding")
        parser = TableParser()
        parser.feed(payload.decode(encoding))
        parser.close()
        tables = [_extract(rows, {"table": index}, malformed)
                  for index, (malformed, rows) in enumerate(parser.tables, 1)]
        candidates = [rows for rows in tables if rows is not None]
        if parser.depth or len(candidates) != 1:
            raise ValueError("HTML must contain exactly one identifiable list table")
        entries = candidates[0]
    elif mime == "application/pdf":
        with pymupdf.open(stream=payload, filetype="pdf") as doc:
            if doc.needs_pass or not 1 <= len(doc) <= MAX_PAGES:
                raise ValueError("PDF page count or encryption requires review")
            for page_number, page in enumerate(doc, 1):
                candidates = []
                for table_number, table in enumerate(page.find_tables().tables, 1):
                    rows = _extract(table.extract(), {"page": page_number, "table": table_number}, False)
                    if rows is not None:
                        candidates.append(rows)
                if len(candidates) != 1 or not candidates[0]:
                    raise ValueError(f"PDF page {page_number} has no single identifiable text table")
                entries.extend(candidates[0])
                if len(entries) > expected:
                    raise ValueError("PDF contains more rows than verified")
    else:
        raise ValueError("unsupported recognition list format")

    codes = [row.credit_code for row in entries if row.credit_code]
    name_counts = {}
    for entry in entries:
        name_counts[entry.company_name] = name_counts.get(entry.company_name, 0) + 1
    ambiguous = any(not entry.credit_code and name_counts[entry.company_name] > 1 for entry in entries)
    if len(entries) != expected or len(codes) != len(set(codes)) or ambiguous:
        raise ValueError("list row count or duplicate identities require review")
    return entries
