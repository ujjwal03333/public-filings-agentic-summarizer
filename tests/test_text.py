from __future__ import annotations

from datetime import date

import pytest

from filings_agent.text import (
    detect_scale,
    find_tables,
    html_to_text,
    month_day,
    normalize_label,
    parse_date,
    parse_number,
    split_sentences,
    squash,
)


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("$78,678", 78678.0),
        ("(171)", -171.0),
        ("16%", 16.0),
        ("(6)%", -6.0),
        ("(3%)", -3.0),
        ("\u2014", 0.0),
        ("2.02", 2.02),
        ("Products", None),
        ("", None),
    ],
)
def test_parse_number(cell: str, expected: float | None) -> None:
    assert parse_number(cell) == expected


def test_parse_date_handles_full_and_abbreviated_months() -> None:
    assert parse_date("Three Months Ended June 27, 2026") == date(2026, 6, 27)
    assert parse_date("Oct 25, 2026") == date(2026, 10, 25)
    assert parse_date("no date here") is None


def test_month_day_for_split_headers() -> None:
    assert month_day("Three Months Ended September 30,") == (9, 30)
    assert month_day("Revenue") is None


def test_squash_repairs_broken_headings() -> None:
    assert squash("ITEM 1A. RIS K FACTORS") == "item1ariskfactors"
    assert normalize_label("Total net sales:") == "total net sales"
    assert normalize_label("Revenue (1)") == "revenue"


def test_find_tables_skips_separators_and_splits_header() -> None:
    text = "Intro line\n\n| | 2026 | 2025 |\n| --- | --- | --- |\n| Revenue | $10 | $8 |\n| Cost | 4 | 3 |\n\nafter"
    (table,) = find_tables(text)
    assert table.header_rows == [["", "2026", "2025"]]
    assert [r[0] for r in table.body_rows] == ["Revenue", "Cost"]
    assert "Intro line" in table.context


def test_detect_scale() -> None:
    assert detect_scale("(In millions, except per-share amounts)") == 1e6
    assert detect_scale("amounts in thousands") == 1e3
    assert detect_scale("no units here") is None


def test_html_to_text_keeps_tables_and_drops_hidden_xbrl_header() -> None:
    html = (
        "<html><body><ix:header>HIDDEN FACTS 999</ix:header><p>Statement of Operations</p>"
        "<table><tr><td>Item</td><td>2026</td></tr><tr><td>Revenue</td><td>$1,234</td></tr></table>"
        "<script>var x = 1;</script><p>Done.</p></body></html>"
    )
    text = html_to_text(html)
    assert "HIDDEN" not in text and "var x" not in text
    assert "| Revenue | $1,234 |" in text
    assert "Statement of Operations" in text and "Done." in text


def test_split_sentences_handles_bullets() -> None:
    parts = split_sentences("\u2022 Revenue is up. \u2022 Margins are flat. The end.")
    assert len(parts) == 3
