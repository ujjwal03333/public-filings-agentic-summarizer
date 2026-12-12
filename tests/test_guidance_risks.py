from __future__ import annotations

import pytest

from conftest import MINI_FILING, make_doc
from filings_agent.guidance import extract_guidance, parse_structured
from filings_agent.models import Bundle
from filings_agent.movers import find_movers, narrative_movers
from filings_agent.risks import categorize, parse_risks, rank_risks
from filings_agent.sections import locate_sections


def test_structured_guidance_plus_or_minus() -> None:
    metric, low, high, unit = parse_structured("Revenue is expected to be $130.0 billion, plus or minus 3%.")  # type: ignore[misc]
    assert metric == "Revenue" and unit == "USD"
    assert low == pytest.approx(126.1e9) and high == pytest.approx(133.9e9)


def test_structured_guidance_range_and_respectively_guard() -> None:
    assert parse_structured("Gross margins are expected to be between 71.0% and 72.0%.") == (
        "Gross margins",
        71.0,
        72.0,
        "%",
    )
    assert (
        parse_structured("Opex is expected to be approximately $11.0 billion and $10.7 billion, respectively.") is None
    )


def test_guidance_prefers_outlook_numbers_and_drops_boilerplate(bundles: dict[str, Bundle]) -> None:
    docs = bundles["NVDA"].documents
    sections = [s for d in docs for s in locate_sections(d)]
    items, _ = extract_guidance(docs, sections)
    assert items[0].source == "8-K Outlook" and items[0].kind == "quantitative"
    assert not any("forward-looking statements" in i.text.lower() for i in items)
    assert any(i.metric == "Revenue" and i.high == pytest.approx(133.9e9) for i in items)


def test_accounting_standard_notes_are_not_guidance() -> None:
    doc = make_doc(
        "Item 2. Management's Discussion and Analysis\n\nASU 2025-06 is expected to be adopted next year and we expect no impact.\n\nItem 3. Quantitative\n"
    )
    items, _ = extract_guidance([doc], locate_sections(doc))
    assert items == []


def test_guidance_scans_whole_document_when_sections_are_missing() -> None:
    doc = make_doc("We expect revenue to grow next quarter as demand improves in fiscal 2027.")
    items, notes = extract_guidance([doc], [])
    assert items and notes and "whole documents" in notes[0]


def test_risk_parsing_ranks_realised_and_material_risks_first() -> None:
    doc = make_doc(MINI_FILING, form="10-K")
    section = next(s for s in locate_sections(doc) if s.name == "Risk Factors")
    items = parse_risks(section)
    assert [i.title.split()[0] for i in items] == ["Supply", "Currency"]
    ranked = rank_risks(items, "supply chain disruptions and currency", "10-K")
    assert ranked[0].title.startswith("Supply chain")
    assert "already materialising" in ranked[0].signals and ranked[0].category == "Supply chain & operations"
    assert ranked[0].score > ranked[1].score


def test_risk_rank_is_deterministic(bundles: dict[str, Bundle]) -> None:
    section = next(
        s for d in bundles["NVDA"].documents if d.role == "risk" for s in locate_sections(d) if s.name == "Risk Factors"
    )
    a = rank_risks(parse_risks(section), "", "10-K")
    b = rank_risks(parse_risks(section), "", "10-K")
    assert a == b and len(a) == 5


def test_cross_references_inside_risks_are_not_risks(bundles: dict[str, Bundle]) -> None:
    section = next(
        s for d in bundles["MSFT"].documents if d.role == "risk" for s in locate_sections(d) if s.name == "Risk Factors"
    )
    titles = [i.title for i in parse_risks(section)]
    assert titles and not any(
        t.lower().startswith(("any of the foregoing", "for all of these reasons")) for t in titles
    )


def test_categorize_uses_title_keywords() -> None:
    from filings_agent.risks import RiskItem

    assert categorize(RiskItem("Export controls may restrict our sales.", "", "", 0)) == "Regulatory & legal"
    assert categorize(RiskItem("Our supplier concentration is high.", "", "", 0)) == "Supply chain & operations"


def test_movers_from_change_columns_and_prose() -> None:
    doc = make_doc(MINI_FILING)
    mdna = next(s for s in locate_sections(doc) if s.name == "MD&A")
    movers = {m.label: m.pct for m in find_movers(mdna.text)}
    assert movers == {"Widgets": 25.0, "Gadgets": -10.0}
    prose = narrative_movers("\u2022 Data Center revenue of $107.6 billion, up 110% from a year ago")
    assert [(m.label, m.pct) for m in prose] == [("Data Center revenue", 110.0)]
