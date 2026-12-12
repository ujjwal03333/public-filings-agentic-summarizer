"""Text utilities: HTML to text, table parsing, number and date parsing.

Filings arrive as HTML. We turn them into plain text in which every table row
is a pipe-delimited line (`| Revenue | $92,279 | $77,673 |`). The offline
samples are stored in exactly that format, so the same parsers serve both the
live and the offline path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser

_MONTHS = {
    m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)
}
DATE_RE = re.compile(r"\b([A-Z][a-z]{2,8})\.?\s+(\d{1,2}),\s*(\d{4})")
MONTH_DAY_RE = re.compile(r"\b([A-Z][a-z]{2,8})\.?\s+(\d{1,2}),?\s*$")
_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")


# --------------------------------------------------------------------------- #
# numbers and dates
# --------------------------------------------------------------------------- #
def parse_number(cell: str) -> float | None:
    """Parse a table cell like `$1,234`, `(56)`, `12%`, `(6)%` or an em dash.

    Returns None for anything that is not a number. An em dash means zero.
    """
    s = cell.strip().replace("\u00a0", " ")
    if s in {"\u2014", "\u2013", "-", "\u2014 %"}:
        return 0.0
    s = s.replace("$", "").replace(" ", "")
    s = s.replace("%", "")  # "(6)%" and "(6%)" both mean minus six
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace(",", "")
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return None
    value = float(s)
    return -value if negative else value


def parse_date(text: str) -> date | None:
    """First `Month D, YYYY` date found in `text` (full or abbreviated month)."""
    for m in DATE_RE.finditer(text):
        month = _MONTHS.get(m.group(1)[:3].lower())
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(2)))
            except ValueError:
                continue
    return None


def month_day(text: str) -> tuple[int, int] | None:
    """`Three Months Ended September 30,` -> (9, 30); used when the year sits in another cell."""
    m = MONTH_DAY_RE.search(text.strip())
    if not m:
        return None
    month = _MONTHS.get(m.group(1)[:3].lower())
    return (month, int(m.group(2))) if month else None


def squash(line: str) -> str:
    """Lowercase letters and digits only. Makes `ITEM 1A. RIS K FACTORS` comparable."""
    return re.sub(r"[^a-z0-9]", "", line.lower())


def normalize_label(label: str) -> str:
    """Row label -> lowercase, no footnote markers, no trailing colon."""
    s = re.sub(r"\(\d+\)|\([a-z]\)", "", label.lower())
    s = s.replace("\u2019", "'").replace(":", "")
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------- #
# tables
# --------------------------------------------------------------------------- #
@dataclass
class Table:
    """A pipe-delimited table found in the text."""

    start_line: int
    rows: list[list[str]]
    context: str  # up to eight non-table lines directly above the table
    header_rows: list[list[str]] = field(default_factory=list)
    body_rows: list[list[str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._split_header()

    def _split_header(self) -> None:
        """Header = leading rows with no numeric cell (a bare 4-digit year counts as header)."""
        n = 0
        for row in self.rows:
            if any(_is_data_number(c) for c in row[1:]) and row[0].strip():
                break
            n += 1
        self.header_rows = self.rows[:n]
        self.body_rows = self.rows[n:]


def _is_data_number(cell: str) -> bool:
    value = parse_number(cell)
    if value is None:
        return False
    return not (re.fullmatch(r"(19|20)\d\d", cell.strip()))  # a year header, not data


def split_row(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    return [c.strip() for c in inner.split("|")]


def find_tables(text: str) -> list[Table]:
    """Return every run of consecutive `|` lines as a Table, in document order."""
    lines = text.split("\n")
    tables: list[Table] = []
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|"):
            start = i
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = split_row(lines[i])
                is_separator = all(_SEPARATOR_CELL.match(c) or not c for c in cells)
                if any(cells) and not is_separator:
                    rows.append(cells)
                i += 1
            ctx: list[str] = []
            j = start - 1
            while j >= 0 and len(ctx) < 8:
                if lines[j].lstrip().startswith("|"):
                    break
                if lines[j].strip():
                    ctx.append(lines[j].strip())
                j -= 1
            if rows:
                tables.append(Table(start_line=start, rows=rows, context=" ".join(reversed(ctx))))
        else:
            i += 1
    return tables


def detect_scale(*chunks: str) -> float | None:
    """Look for `(In millions ...)` style unit notes. Returns units per printed unit."""
    blob = " ".join(chunks).lower()
    for word, scale in (("in billions", 1e9), ("in millions", 1e6), ("in thousands", 1e3)):
        if word in blob:
            return scale
    return None


# --------------------------------------------------------------------------- #
# HTML -> text
# --------------------------------------------------------------------------- #
_BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}
_SKIP_TAGS = {"script", "style", "head", "title"}


class _TextExtractor(HTMLParser):
    """Minimal HTML to text converter that keeps tables as `| a | b |` rows."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0
        self._hidden_tags: list[str] = []
        self._in_cell = False
        self._row: list[str] | None = None
        self._cell: list[str] = []
        self._first_row_of_table = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        style = dict(attrs).get("style") or ""
        if tag in _SKIP_TAGS or tag == "ix:header" or "display:none" in style.replace(" ", ""):
            self._skip += 1
            self._hidden_tags.append(tag)
            return
        if self._skip:
            return
        if tag == "table":
            self.out.append("\n")
            self._first_row_of_table = True
        elif tag == "tr":
            self._row = []
        elif tag in {"td", "th"}:
            self._in_cell = True
            self._cell = []
        elif tag in _BLOCK_TAGS and self._row is None:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skip and self._hidden_tags and self._hidden_tags[-1] == tag:
            self._hidden_tags.pop()
            self._skip -= 1
            return
        if self._skip:
            return
        if tag in {"td", "th"} and self._row is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._in_cell = False
        elif tag == "tr" and self._row is not None:
            cells = self._row
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                self.out.append("| " + " | ".join(cells) + " |\n")
                if self._first_row_of_table:
                    self.out.append("| " + " | ".join("---" for _ in cells) + " |\n")
                    self._first_row_of_table = False
            self._row = None
        elif tag == "table" or (tag in _BLOCK_TAGS and self._row is None):
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_cell:
            self._cell.append(data)
        elif self._row is None:
            self.out.append(data)


def html_to_text(html: str) -> str:
    """Convert filing HTML to plain text with pipe-delimited tables."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.out).replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).rstrip() for ln in text.split("\n")]
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return cleaned.strip() + "\n"


def split_sentences(text: str) -> list[str]:
    """Split on sentence-ending punctuation followed by an upper-case start."""
    out: list[str] = []
    for chunk in text.split("\u2022"):  # every bullet starts a new sentence
        flat = re.sub(r"\s+", " ", chunk).strip()
        out.extend(p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z\u201c\"(])", flat) if p.strip())
    return out
