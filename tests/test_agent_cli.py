from __future__ import annotations

import json
from pathlib import Path

import pytest

from filings_agent.agent import PLAN, Agent
from filings_agent.cli import main
from filings_agent.sources.samples import SampleSource


def test_plan_is_ordered_and_every_dependency_comes_first() -> None:
    seen: set[str] = set()
    for step in PLAN:
        assert set(step.needs) <= seen, f"{step.id} depends on a later step"
        seen.add(step.id)
    assert PLAN[0].tool == "load_documents" and PLAN[-1].tool == "save_outputs"
    assert len({s.id for s in PLAN}) == len(PLAN)


@pytest.mark.parametrize("ticker", ["AAPL", "MSFT", "NVDA"])
def test_offline_run_completes_for_every_sample(source: SampleSource, ticker: str) -> None:
    result = Agent(source).run(ticker)
    assert result.ok, [e.summary for e in result.trace if e.status == "failed"]
    brief = result.state.brief or ""
    assert brief.startswith("# ") and "Not investment advice" in brief and "MOCK writer" in brief
    assert 250 < len(brief.split()) < 900  # one page, not a wall of text
    assert [e.step_id for e in result.trace] == [s.id for s in result.plan]


def test_failed_step_skips_dependents_but_keeps_the_trace(
    source: SampleSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = Agent(source)

    def boom(state):
        raise RuntimeError("parser exploded")

    agent._tools["extract_metrics"] = boom
    result = agent.run("AAPL")
    status = {e.step_id: e.status for e in result.trace}
    assert status["metrics"] == "failed" and "parser exploded" in next(
        e.summary for e in result.trace if e.step_id == "metrics"
    )
    assert status["crosscheck"] == "skipped" and status["write"] == "skipped"
    assert status["sections"] == "ok" and not result.ok and result.state.brief is None


def test_unknown_ticker_fails_at_load_and_everything_else_is_skipped(source: SampleSource) -> None:
    result = Agent(source).run("ZZZZ")
    assert result.trace[0].status == "failed" and "no sample for ZZZZ" in result.trace[0].summary
    assert all(e.status == "skipped" for e in result.trace[1:])


def test_outputs_and_trace_are_written(source: SampleSource, tmp_path: Path) -> None:
    result = Agent(source, out_dir=tmp_path).run("NVDA")
    assert result.ok
    names = {p.name for p in tmp_path.iterdir()}
    assert names == {"NVDA_brief.md", "NVDA_factsheet.json", "NVDA_trace.json", "NVDA_dashboard.png"}
    trace = json.loads((tmp_path / "NVDA_trace.json").read_text())
    assert [e["step_id"] for e in trace["events"]] == [s["id"] for s in trace["plan"]]
    assert trace["origin"] == "sample" and "MOCK" in trace["writer"]
    facts = json.loads((tmp_path / "NVDA_factsheet.json").read_text())
    assert facts["verification"]["mismatched"] == 0 and facts["checks"]
    assert (tmp_path / "NVDA_dashboard.png").stat().st_size > 10_000


def test_charts_can_be_disabled(source: SampleSource, tmp_path: Path) -> None:
    Agent(source, out_dir=tmp_path, charts=False).run("MSFT")
    assert not (tmp_path / "MSFT_dashboard.png").exists()
    assert (tmp_path / "MSFT_brief.md").exists()


def test_cli_list_and_brief(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["list"]) == 0
    assert capsys.readouterr().out.split() == ["AAPL", "MSFT", "NVDA"]
    assert main(["brief", "msft", "--out", str(tmp_path), "--no-charts"]) == 0
    out = capsys.readouterr()
    assert "# Microsoft Corporation (MSFT): Analyst Brief" in out.out
    assert (tmp_path / "MSFT_trace.json").exists()


def test_cli_errors_are_clean(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(["brief", "NOPE", "--out", str(tmp_path)]) == 1
    assert "could not produce a brief" in capsys.readouterr().err
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert main(["brief", "AAPL", "--source", "live", "--out", str(tmp_path)]) == 2
    assert "SEC_USER_AGENT" in capsys.readouterr().err
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert main(["brief", "AAPL", "--llm", "openai", "--out", str(tmp_path)]) == 2


def test_cli_compare_needs_prior_runs_then_draws_chart(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["compare", "AAPL", "--dir", str(tmp_path)]) == 1
    for t in ("AAPL", "NVDA"):
        main(["brief", t, "--out", str(tmp_path), "--no-charts", "--quiet"])
    assert main(["compare", "AAPL", "NVDA", "--dir", str(tmp_path)]) == 0
    assert (tmp_path / "comparison.png").stat().st_size > 5_000
