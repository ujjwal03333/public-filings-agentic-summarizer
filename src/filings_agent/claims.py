"""Numbers the filing *states in words*, extracted so they can be verified.

Two kinds:
* reported year-over-year changes printed in MD&A tables (`Percentage Change` column)
* narrative claims in prose, e.g. "Revenue of $115.8 billion, up 103% from a year ago"
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from filings_agent.metrics import GROSS_LABELS, NETINC_LABELS, OPINC_LABELS, REVENUE_LABELS
from filings_agent.text import find_tables, normalize_label, parse_number, split_sentences

_LABEL_TO_KEY = {
    **dict.fromkeys(REVENUE_LABELS, "revenue"),
    **dict.fromkeys(GROSS_LABELS, "gross_profit"),
    **dict.fromkeys(OPINC_LABELS, "operating_income"),
    **dict.fromkeys(NETINC_LABELS, "net_income"),
}


@dataclass(frozen=True)
class ReportedClaim:
    """A number the filing states: a YoY percentage and/or a rounded dollar amount."""

    metric: str
    pct: float | None  # reported year-over-year change, e.g. 103.0
    amount: float | None  # rounded amount in USD, e.g. 115.8e9
    amount_precision: float | None  # half of the last printed digit, in USD
    source: str


def table_changes(text: str) -> list[ReportedClaim]:
    """Read `% change` columns from MD&A-style tables (first change column = current period)."""
    out: list[ReportedClaim] = []
    seen: set[str] = set()
    for table in find_tables(text):
        change_col = None
        for row in table.header_rows:
            for i, cell in enumerate(row):
                if "change" in cell.lower() and i > 0:
                    change_col = i
                    break
            if change_col:
                break
        if not change_col:
            continue
        for row in table.body_rows:
            key = _LABEL_TO_KEY.get(normalize_label(row[0]))
            if not key or key in seen or change_col >= len(row):
                continue
            pct = parse_number(row[change_col])
            if pct is None or "%" not in row[change_col]:
                continue
            seen.add(key)
            out.append(ReportedClaim(key, pct, None, None, f"table row '{row[0]}', change column"))
    return out


_AMOUNT = r"\$\s?(?P<amt>[\d,]+(?:\.\d+)?)\s*(?P<unit>billion|million)"
_CLAIM_A = re.compile(
    r"(?:^|\breported\s)(?P<metric>revenue|net sales|net income)\b[^$]{0,90}?" + _AMOUNT, re.IGNORECASE
)
_CLAIM_B = re.compile(
    r"^(?P<metric>revenue|net sales|net income)\s+(?:increased|decreased|grew|declined)\s+"
    r"(?P<pct>\d+(?:\.\d+)?)%\s+to\s+" + _AMOUNT,
    re.IGNORECASE,
)
_YOY = re.compile(r"(?P<dir>up|down)\s+(?P<pct>\d+(?:\.\d+)?)%\s+from\s+a\s+year\s+ago", re.IGNORECASE)
_KEY = {"revenue": "revenue", "net sales": "revenue", "net income": "net_income"}


def narrative_claims(text: str) -> list[ReportedClaim]:
    """Headline revenue / net income statements in prose (earnings-release style)."""
    out: list[ReportedClaim] = []
    seen: set[str] = set()
    for sentence in split_sentences(text):
        s = sentence.strip().lstrip("\u2022 ").strip()
        m = _CLAIM_B.search(s)
        pct: float | None = None
        if m:
            pct = float(m.group("pct")) * (1 if "increas" in s.lower() or "grew" in s.lower() else -1)
        else:
            m = _CLAIM_A.search(s)
            if not m:
                continue
            y = _YOY.search(s)
            if y:
                pct = float(y.group("pct")) * (1 if y.group("dir").lower() == "up" else -1)
        key = _KEY[m.group("metric").lower()]
        if key in seen:
            continue
        seen.add(key)
        raw = m.group("amt")
        mult = 1e9 if m.group("unit").lower() == "billion" else 1e6
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        out.append(
            ReportedClaim(
                metric=key,
                pct=pct,
                amount=float(raw.replace(",", "")) * mult,
                amount_precision=0.5 * 10 ** (-decimals) * mult,
                source="narrative: " + (s[:110] + "..." if len(s) > 110 else s),
            )
        )
    return out
