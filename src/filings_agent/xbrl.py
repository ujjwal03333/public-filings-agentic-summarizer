"""XBRL `companyfacts` lookups: the "verified numbers" side of the cross-check.

The SEC publishes every tagged number a company has filed at
`https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`. This module
indexes that JSON and finds the fact that matches a period (end date, plus
duration for flow items such as revenue).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from filings_agent.models import XbrlFact

# Candidate us-gaap tags per metric, tried in order. Companies differ in which
# revenue tag they use, so the agent walks the list and logs which one hit.
METRIC_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",
    ),
    "gross_profit": ("GrossProfit",),
    "operating_income": ("OperatingIncomeLoss",),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "eps_diluted": ("EarningsPerShareDiluted",),
    "cash": ("CashAndCashEquivalentsAtCarryingValue",),
    "long_term_debt": ("LongTermDebtNoncurrent",),
}
# Total debt = commercial paper + current portion + non-current portion.
DEBT_COMPONENTS: tuple[tuple[str, ...], ...] = (
    ("CommercialPaper",),
    ("LongTermDebtCurrent", "DebtCurrent"),
    ("LongTermDebtNoncurrent",),
)


class XbrlIndex:
    """Lookup helper over a companyfacts JSON document."""

    def __init__(self, companyfacts: dict[str, Any]) -> None:
        self.entity: str = str(companyfacts.get("entityName", ""))
        self.cik: int | None = companyfacts.get("cik")
        self._gaap: dict[str, Any] = companyfacts.get("facts", {}).get("us-gaap", {})

    def has_tag(self, tag: str) -> bool:
        return tag in self._gaap

    def find(self, tag: str, end: date, months: int | None) -> XbrlFact | None:
        """Fact for `tag` ending on `end`; for flow items the duration must be ~`months`."""
        node = self._gaap.get(tag)
        if not node:
            return None
        best: XbrlFact | None = None
        for unit, entries in node.get("units", {}).items():
            for e in entries:
                if e.get("end") != end.isoformat():
                    continue
                start = e.get("start")
                if months is None:
                    if start is not None:
                        continue
                else:
                    if start is None:
                        continue
                    days = (end - date.fromisoformat(start)).days
                    if abs(days - months * 30.4375) > 15:
                        continue
                fact = XbrlFact(
                    tag=tag,
                    value=float(e["val"]),
                    start=start,
                    end=e["end"],
                    form=e.get("form", ""),
                    accession=e.get("accn", ""),
                    filed=e.get("filed", ""),
                    unit=unit,
                )
                if best is None or fact.filed > best.filed:
                    best = fact
        return best

    def find_metric(self, metric: str, end: date, months: int | None) -> tuple[XbrlFact | None, list[str]]:
        """Try each candidate tag; returns the first fact and the tags that were tried."""
        tried: list[str] = []
        for tag in METRIC_TAGS.get(metric, ()):
            tried.append(tag)
            fact = self.find(tag, end, months)
            if fact:
                return fact, tried
        return None, tried

    def total_debt(self, end: date) -> tuple[float, list[str]] | None:
        """Sum of the debt components that are tagged; None if non-current debt is missing."""
        total, used = 0.0, []
        for options in DEBT_COMPONENTS:
            for tag in options:
                fact = self.find(tag, end, None)
                if fact:
                    total += fact.value
                    used.append(tag)
                    break
        if "LongTermDebtNoncurrent" not in used:
            return None
        return total, used
