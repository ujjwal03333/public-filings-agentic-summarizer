"""Typed data containers passed between the agent's steps.

Everything is a frozen (or plain) dataclass so each step's input and output is
explicit, easy to log, and easy to serialise into the run trace.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

DocRole = Literal["primary", "risk", "earnings"]
CheckStatus = Literal["match", "mismatch", "unverified"]


@dataclass(frozen=True)
class Document:
    """One filing (or a retrievable part of it) as plain text."""

    ticker: str
    form: str  # "10-K", "10-Q", "8-K"
    role: DocRole  # what the agent uses this document for
    period_end: str  # ISO date of the reporting period
    filed: str  # ISO filing date
    accession: str
    url: str
    text: str
    is_excerpt: bool = False  # True if only the first part of the filing is available


@dataclass(frozen=True)
class Section:
    """A located slice of a document, e.g. Risk Factors or MD&A."""

    name: str  # "Risk Factors" | "MD&A" | "Outlook"
    form: str
    role: DocRole
    start_line: int
    end_line: int
    text: str
    method: str  # how it was found: "heading" | "intro-sentence" | ...
    truncated: bool = False  # section runs to the end of an excerpt

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass(frozen=True)
class Period:
    """A reporting period: end date plus length in months (None for balance-sheet dates)."""

    end: date
    months: int | None

    def label(self) -> str:
        kind = {3: "quarter", 6: "6 months", 9: "9 months", 12: "year"}.get(self.months or 0, "point in time")
        return f"{kind} ended {self.end.isoformat()}"


@dataclass(frozen=True)
class MetricValue:
    """A figure read from a financial-statement table in the filing text."""

    key: str  # "revenue", "net_income", ...
    label: str  # the row label as printed in the filing
    current: float  # in reporting currency units (already multiplied by the table scale)
    prior: float | None  # same period one year earlier, when the table has it
    period: Period
    prior_period: Period | None
    scale: float  # units per printed unit (1e6 for "in millions")
    form: str
    source: str  # human-readable pointer to where the number came from

    @property
    def yoy_pct(self) -> float | None:
        if self.prior in (None, 0):
            return None
        assert self.prior is not None
        return (self.current - self.prior) / abs(self.prior) * 100.0


@dataclass(frozen=True)
class XbrlFact:
    """One reported XBRL fact from the SEC companyfacts JSON."""

    tag: str
    value: float
    start: str | None
    end: str
    form: str
    accession: str
    filed: str
    unit: str


@dataclass(frozen=True)
class Check:
    """Result of comparing a number from the filing text with XBRL."""

    metric: str
    kind: str  # "table_vs_xbrl" | "reported_yoy_vs_xbrl" | "narrative_vs_xbrl"
    text_value: float | None
    xbrl_value: float | None
    tag: str | None
    status: CheckStatus
    note: str
    unit: str = "USD"


@dataclass(frozen=True)
class Risk:
    """A ranked risk factor with the signals that produced its score."""

    title: str
    category: str
    score: float
    signals: tuple[str, ...]
    source_form: str
    has_body: bool


@dataclass(frozen=True)
class GuidanceItem:
    """A forward-looking statement worth surfacing."""

    text: str
    kind: Literal["quantitative", "qualitative"]
    score: float
    source: str  # e.g. "8-K Outlook" or "10-Q MD&A"
    metric: str | None = None
    low: float | None = None
    high: float | None = None
    unit: str | None = None  # "USD", "%"


@dataclass
class FactSheet:
    """Everything the brief writer is allowed to say, already formatted as text.

    The writer (mock or LLM) only ever sees this object, and the grounding
    check later verifies that every number in the brief appears in it.
    """

    ticker: str
    company: str
    form: str
    period_end: str
    period_label: str  # e.g. "quarter ended 2026-06-27"
    filed: str
    sources: list[str]
    metrics: list[dict[str, str]]
    verification: dict[str, object]
    movers: list[str]
    risks: list[dict[str, str]]
    guidance: list[dict[str, str]]
    watch: list[str]
    notes: list[str] = field(default_factory=list)


@dataclass
class Bundle:
    """Everything fetched for one company before the agent starts reasoning."""

    ticker: str
    company: str
    cik: str
    documents: list[Document]
    companyfacts: dict | None  # SEC companyfacts JSON (or the trimmed sample subset)
    origin: Literal["sample", "live"]
    notes: list[str] = field(default_factory=list)
