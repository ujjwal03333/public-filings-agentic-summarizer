from __future__ import annotations

from pathlib import Path

from filings_agent.agent import Agent
from filings_agent.sources.samples import SampleSource

REPORTS = Path(__file__).resolve().parents[1] / "reports"


def test_committed_sample_reports_match_a_fresh_run(source: SampleSource, tmp_path: Path) -> None:
    """The briefs and fact sheets in reports/ must be exactly what the code produces today."""
    for ticker in source.tickers():
        Agent(source, out_dir=tmp_path, charts=False).run(ticker)
        for suffix in ("brief.md", "factsheet.json"):
            fresh = (tmp_path / f"{ticker}_{suffix}").read_text()
            assert fresh == (REPORTS / f"{ticker}_{suffix}").read_text(), (
                f"{ticker}_{suffix} is stale; run 'make samples'"
            )


def test_every_committed_chart_exists_and_is_not_empty() -> None:
    charts = sorted(p.name for p in REPORTS.glob("*.png"))
    assert charts == ["AAPL_dashboard.png", "MSFT_dashboard.png", "NVDA_dashboard.png", "comparison.png"]
    assert all((REPORTS / c).stat().st_size > 20_000 for c in charts)


def test_demo_tamper_report_is_clearly_labelled_and_flags_the_change() -> None:
    brief = (REPORTS / "demo_tampered" / "AAPL_brief.md").read_text()
    assert brief.startswith("> **DEMO ONLY")
    assert "MISMATCH" in brief and "Quality gate: **low**" in brief
