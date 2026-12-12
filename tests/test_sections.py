from __future__ import annotations

from conftest import make_doc
from filings_agent.models import Bundle
from filings_agent.sections import locate_sections


def names(doc) -> dict[str, tuple[str, bool]]:
    return {s.name: (s.method, s.truncated) for s in locate_sections(doc)}


def test_finds_risk_factors_and_mdna_in_a_full_10q(bundles: dict[str, Bundle]) -> None:
    doc = next(d for d in bundles["AAPL"].documents if d.role == "primary")
    found = {s.name: s for s in locate_sections(doc)}
    assert found["MD&A"].method == "heading" and found["MD&A"].chars > 10_000
    assert "Risk Factors" in found and not found["Risk Factors"].truncated


def test_mdna_falls_back_to_intro_sentence_when_heading_is_missing(bundles: dict[str, Bundle]) -> None:
    doc = next(d for d in bundles["MSFT"].documents if d.role == "primary")
    found = {s.name: s for s in locate_sections(doc)}
    assert found["MD&A"].method == "intro-sentence"
    assert found["MD&A"].truncated  # the sample is an excerpt that ends inside MD&A


def test_broken_heading_spacing_is_tolerated(bundles: dict[str, Bundle]) -> None:
    doc = next(d for d in bundles["MSFT"].documents if d.role == "risk")
    assert "Risk Factors" in names(doc)  # source heading reads "ITEM 1A. RIS K FACTORS"


def test_outlook_section_in_earnings_release(bundles: dict[str, Bundle]) -> None:
    doc = next(d for d in bundles["NVDA"].documents if d.role == "earnings")
    outlook = [s for s in locate_sections(doc) if s.name == "Outlook"]
    assert outlook and "expected to be" in outlook[0].text


def test_table_of_contents_rows_are_not_mistaken_for_headings() -> None:
    text = "| Item 1A. | Risk Factors | 5 |\n| Item 7. | Management's Discussion | 20 |\n\nBody text only."
    assert locate_sections(make_doc(text)) == []


def test_section_ends_at_next_item() -> None:
    text = "Item 1A. Risk Factors\n\nRisk one.\n\nItem 1B. Unresolved Staff Comments\n\nNone."
    (section,) = locate_sections(make_doc(text, form="10-K"))
    assert "Risk one." in section.text and "Unresolved" not in section.text
