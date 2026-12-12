"""Step helper: which MD&A line items moved the most year over year.

MD&A tables often carry a `Change` or `Percentage Change` column (Apple's net
sales by product and region, Microsoft's segment results). We read the first
change column of every such table and report the biggest absolute movers among
revenue-type lines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from filings_agent.text import find_tables, normalize_label, parse_number, split_sentences


@dataclass(frozen=True)
class Mover:
    label: str
    pct: float


# Only revenue-type lines (products, segments, regions) are interesting as "drivers";
# costs, margins, tax and investment gains are covered by the metrics step.
_SKIP = re.compile(
    r"cost|expense|research|marketing|general and administrative|income|gain|loss|tax|earnings|margin|"
    r"other|operating|total|diluted|adjusted|^net\b|depreciation|interest|share",
    re.IGNORECASE,
)


def find_movers(mdna_text: str, limit: int = 4) -> list[Mover]:
    """Largest absolute YoY % changes among revenue-type rows of MD&A tables."""
    movers: dict[str, Mover] = {}
    for table in find_tables(mdna_text):
        col = None
        for row in table.header_rows:
            for i, cell in enumerate(row):
                if "change" in cell.lower() and i > 0:
                    col = i
                    break
            if col:
                break
        if not col:
            continue
        group = ""
        for row in table.rows:  # header detection treats group rows as header, so walk every row
            label = row[0].strip()
            if not label:
                continue
            if all(parse_number(c) is None for c in row[1:]):  # a group header row, e.g. a segment name
                if not label.startswith("("):  # skip "(In millions...)" captions
                    group = label
                continue
            if col >= len(row) or "%" not in row[col]:
                continue
            pct = parse_number(row[col])
            if pct is None:
                continue
            if normalize_label(label) in {"revenue", "net sales"} and group and group.lower() != "total":
                label = f"{group} revenue"
            elif _SKIP.search(label) or normalize_label(label) in {"revenue", "net sales"}:
                continue
            movers.setdefault(label, Mover(label, pct))
    return sorted(movers.values(), key=lambda m: -abs(m.pct))[:limit]


_NARRATIVE = re.compile(
    r"^(?:(?:First|Second|Third|Fourth)-quarter\s+)?(?P<label>[A-Z][A-Za-z&/ -]{2,40}?)\s+revenue\s+"
    r"(?:of|was)\s+\$[\d.,]+\s+"
    r"(?:billion|million),?\s+(?:up|down)\s+[\d.]+%\s+from\s+the\s+previous\s+quarter\s+and\s+(?P<dir>up|down)\s+(?P<pct>[\d.]+)%\s+from\s+a\s+year\s+ago"
    r"|^(?:(?:First|Second|Third|Fourth)-quarter\s+)?(?P<label2>[A-Z][A-Za-z&/ -]{2,40}?)\s+revenue\s+of\s+\$[\d.,]+\s+"
    r"(?:billion|million),\s+(?P<dir2>up|down)\s+(?P<pct2>[\d.]+)%\s+from\s+a\s+year\s+ago",
)


def narrative_movers(text: str) -> list[Mover]:
    """Segment lines from an earnings release, e.g. 'Data Center revenue of $107.6 billion, up 110% from a year ago'."""
    out: dict[str, Mover] = {}
    for sentence in split_sentences(text):
        s = sentence.strip().lstrip("\u2022 ").strip()
        m = _NARRATIVE.search(s)
        if not m:
            continue
        label = (m.group("label") or m.group("label2")).strip()
        direction = m.group("dir") or m.group("dir2")
        pct = float(m.group("pct") or m.group("pct2")) * (1 if direction.lower() == "up" else -1)
        if label.lower() in {"total", "third-quarter"} or label.lower().endswith("quarter"):
            continue
        out.setdefault(f"{label} revenue", Mover(f"{label} revenue", pct))
    return list(out.values())
