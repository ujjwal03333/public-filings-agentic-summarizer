"""Shared fixtures. Every test runs offline against the committed samples."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from filings_agent.models import Bundle, Document
from filings_agent.sources.samples import SampleSource
from filings_agent.xbrl import XbrlIndex

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


@pytest.fixture(scope="session")
def source() -> SampleSource:
    return SampleSource(SAMPLES)


@pytest.fixture(scope="session")
def bundles(source: SampleSource) -> dict[str, Bundle]:
    return {t: source.load(t) for t in source.tickers()}


@pytest.fixture(scope="session")
def xbrl_by_ticker() -> dict[str, XbrlIndex]:
    out = {}
    for t in ("AAPL", "MSFT", "NVDA"):
        out[t] = XbrlIndex(json.loads((SAMPLES / t / "companyfacts_subset.json").read_text()))
    return out


def primary_text(bundle: Bundle) -> str:
    return next(d for d in bundle.documents if d.role == "primary").text


def make_doc(text: str, form: str = "10-Q", role: str = "primary", excerpt: bool = False) -> Document:
    return Document(
        "TEST", form, role, "2026-06-30", "2026-07-31", "0000000000-26-000001", "https://example.invalid", text, excerpt
    )  # type: ignore[arg-type]


# A tiny but realistic 10-Q: statements, MD&A with a change table and outlook language, risk factors.
MINI_FILING = """CONSOLIDATED STATEMENTS OF OPERATIONS

(In millions, except per-share amounts)

| | Three Months Ended | | Six Months Ended | |
| --- | --- | --- | --- | --- |
| | June 30, 2026 | June 30, 2025 | June 30, 2026 | June 30, 2025 |
| Net sales | $1,000 | $800 | $1,900 | $1,500 |
| Cost of sales | 600 | 500 | 1,150 | 950 |
| Gross profit | 400 | 300 | 750 | 550 |
| Operating income | 200 | 120 | 380 | 220 |
| Net income | $150 | $90 | $290 | $160 |
| Earnings per share: | | | | |
| Diluted | $1.50 | $0.90 | $2.90 | $1.60 |

CONSOLIDATED BALANCE SHEETS

(In millions)

| | June 30, 2026 | December 31, 2025 |
| --- | --- | --- |
| Cash and cash equivalents | $500 | $400 |
| Total current liabilities | 300 | 280 |
| Long-term debt | 700 | 650 |
| Total assets | $5,000 | $4,800 |
| Total liabilities | 2,000 | 1,900 |

Item 2. Management's Discussion and Analysis of Financial Condition and Results of Operations

Net sales increased during the quarter. The Company expects demand to remain strong in the second half of fiscal 2026.

| | Three Months Ended | Change |
| --- | --- | --- |
| Widgets | $700 | 25% |
| Gadgets | 300 | (10)% |
| Total net sales | $1,000 | 25% |

Item 3. Quantitative and Qualitative Disclosures About Market Risk

Not material.

Item 1A. Risk Factors

The Company faces risks.

Supply chain disruptions could materially adversely affect the Company's results.

The Company relies on a limited number of suppliers. Disruptions have occurred and are ongoing. A material adverse effect could reduce margins by 3% or $40 million.

Currency swings may harm the Company's reported results in several markets.

Exchange rate movements affect translated revenue and the cost of goods bought in other currencies, and hedging may not offset them fully.

Item 2. Unregistered Sales of Equity Securities and Use of Proceeds
"""
