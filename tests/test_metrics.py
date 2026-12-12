from __future__ import annotations

import pytest

from conftest import MINI_FILING, primary_text
from filings_agent.metrics import derived_ratios, extract_metrics
from filings_agent.models import Bundle


def by_key(text: str) -> dict:
    return {m.key: m for m in extract_metrics(text, "10-Q")}


def test_apple_quarter_values_are_exact(bundles: dict[str, Bundle]) -> None:
    m = by_key(primary_text(bundles["AAPL"]))
    assert m["revenue"].current == 109_417e6 and m["revenue"].prior == 94_036e6
    assert m["net_income"].current == 29_789e6
    assert m["eps_diluted"].current == 2.02
    assert m["revenue"].period.months == 3 and m["revenue"].period.end.isoformat() == "2026-06-27"
    assert m["revenue"].prior_period.end.isoformat() == "2025-06-28"


def test_year_split_across_header_cells_microsoft(bundles: dict[str, Bundle]) -> None:
    m = by_key(primary_text(bundles["MSFT"]))
    assert m["revenue"].current == 92_279e6
    assert m["revenue"].period.end.isoformat() == "2026-09-30"
    assert m["gross_profit"].label == "Gross margin"  # Microsoft's name for gross profit


def test_balance_sheet_inherits_units_when_caption_is_missing(bundles: dict[str, Bundle]) -> None:
    m = by_key(primary_text(bundles["NVDA"]))
    assert m["cash"].current == 29_089e6
    assert m["total_debt"].current == 32_371e6 and m["long_term_debt"].current == 32_371e6


def test_apple_total_debt_sums_commercial_paper_current_and_noncurrent(bundles: dict[str, Bundle]) -> None:
    m = by_key(primary_text(bundles["AAPL"]))
    assert m["total_debt"].current == (1_997 + 11_007 + 71_340) * 1e6
    assert m["long_term_debt"].current == 71_340e6


def test_picks_the_quarter_not_the_year_to_date_column() -> None:
    m = by_key(MINI_FILING)
    assert m["revenue"].current == 1_000e6 and m["revenue"].prior == 800e6
    assert m["revenue"].yoy_pct == pytest.approx(25.0)
    assert m["long_term_debt"].current == 700e6


def test_derived_ratios() -> None:
    ratios = derived_ratios(extract_metrics(MINI_FILING, "10-Q"))
    assert ratios["gross_margin"] == (pytest.approx(40.0), pytest.approx(37.5))
    assert ratios["operating_margin"][0] == pytest.approx(20.0)


def test_text_without_statements_yields_no_metrics() -> None:
    assert extract_metrics("Just prose. | a | b |\n| c | d |", "10-Q") == []
