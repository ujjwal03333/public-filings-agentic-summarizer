from __future__ import annotations

import pytest

from conftest import primary_text
from filings_agent.claims import ReportedClaim, narrative_claims, table_changes
from filings_agent.crosscheck import check_claims, check_metrics
from filings_agent.metrics import extract_metrics
from filings_agent.models import Bundle
from filings_agent.xbrl import XbrlIndex


@pytest.mark.parametrize("ticker", ["AAPL", "MSFT", "NVDA"])
def test_real_filings_reconcile_with_xbrl(
    ticker: str, bundles: dict[str, Bundle], xbrl_by_ticker: dict[str, XbrlIndex]
) -> None:
    metrics = extract_metrics(primary_text(bundles[ticker]), "10-Q")
    checks, verified = check_metrics(metrics, xbrl_by_ticker[ticker])
    assert len(checks) >= 14
    assert {c.status for c in checks} == {"match"}
    assert "revenue" in verified


def test_a_tampered_revenue_figure_is_flagged_not_hidden(
    bundles: dict[str, Bundle], xbrl_by_ticker: dict[str, XbrlIndex]
) -> None:
    tampered = primary_text(bundles["AAPL"]).replace(
        "| Total net sales | 109,417 |", "| Total net sales | 119,417 |", 1
    )
    assert tampered != primary_text(bundles["AAPL"])
    checks, _ = check_metrics(extract_metrics(tampered, "10-Q"), xbrl_by_ticker["AAPL"])
    bad = [c for c in checks if c.status == "mismatch"]
    assert [c.metric for c in bad] == ["Revenue (current)"]
    assert "119,417" in bad[0].note or "119417" in bad[0].note.replace(",", "") or "+9" in bad[0].note


def test_missing_xbrl_fact_is_unverified_not_a_match(bundles: dict[str, Bundle]) -> None:
    empty = XbrlIndex({"entityName": "X", "cik": 1, "facts": {"us-gaap": {}}})
    checks, _ = check_metrics(extract_metrics(primary_text(bundles["MSFT"]), "10-Q"), empty)
    assert checks and {c.status for c in checks} == {"unverified"}


def test_revenue_tag_fallback_walks_candidate_tags(xbrl_by_ticker: dict[str, XbrlIndex]) -> None:
    from datetime import date

    # Apple has an empty 'Revenues' tag for this period; the agent must fall through to the next tag.
    fact, tried = xbrl_by_ticker["AAPL"].find_metric("revenue", date(2026, 6, 27), 3)
    assert fact is not None and fact.tag == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert tried[0] == "Revenues" and len(tried) >= 2


def test_flow_facts_require_matching_duration(xbrl_by_ticker: dict[str, XbrlIndex]) -> None:
    from datetime import date

    quarter = xbrl_by_ticker["AAPL"].find("NetIncomeLoss", date(2026, 6, 27), 3)
    nine_months = xbrl_by_ticker["AAPL"].find("NetIncomeLoss", date(2026, 6, 27), 9)
    assert quarter and nine_months and quarter.value != nine_months.value


def test_stated_yoy_percent_is_verified_with_rounding(
    bundles: dict[str, Bundle], xbrl_by_ticker: dict[str, XbrlIndex]
) -> None:
    text = primary_text(bundles["MSFT"])
    metrics = extract_metrics(text, "10-Q")
    checks = check_claims(table_changes(text), metrics, xbrl_by_ticker["MSFT"])
    assert checks and all(c.status == "match" for c in checks)


def test_wrong_stated_yoy_is_a_mismatch(bundles: dict[str, Bundle], xbrl_by_ticker: dict[str, XbrlIndex]) -> None:
    metrics = extract_metrics(primary_text(bundles["MSFT"]), "10-Q")
    claim = ReportedClaim("revenue", 25.0, None, None, "test")
    (check,) = check_claims([claim], metrics, xbrl_by_ticker["MSFT"])
    assert check.status == "mismatch" and "+18.8%" in check.note


def test_narrative_amount_uses_rounding_tolerance(
    bundles: dict[str, Bundle], xbrl_by_ticker: dict[str, XbrlIndex]
) -> None:
    release = next(d for d in bundles["NVDA"].documents if d.role == "earnings").text
    claims = narrative_claims(release)
    assert any(c.metric == "revenue" and c.pct == 103.0 and c.amount == pytest.approx(115.8e9) for c in claims)
    metrics = extract_metrics(primary_text(bundles["NVDA"]), "10-Q")
    checks = check_claims(claims, metrics, xbrl_by_ticker["NVDA"])
    assert {c.status for c in checks} == {"match"}
    off = ReportedClaim("revenue", None, 116.9e9, 0.05e9, "test")
    assert check_claims([off], metrics, xbrl_by_ticker["NVDA"])[0].status == "mismatch"


def test_segment_revenue_is_not_mistaken_for_total_revenue() -> None:
    claims = narrative_claims("Data Center revenue of $107.6 billion, up 110% from a year ago")
    assert claims == []
