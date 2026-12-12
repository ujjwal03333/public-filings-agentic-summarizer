"""The agent: an explicit plan of typed steps, executed one tool at a time, with a trace.

    plan  ->  tools (load, locate, extract, ...)  ->  checks (cross-check, quality gate)  ->  report

There is no hidden loop and no framework. `Agent.plan()` returns a list of `Step`
objects; `Agent.run()` executes them in order, records one `TraceEvent` per step, skips
steps whose dependencies failed, and always returns the trace, even on failure.
Each tool reads from and writes to a single `RunState`, so the data flow is easy to follow.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from filings_agent import __version__
from filings_agent.brief import render_brief, write_narrative
from filings_agent.charts import render_dashboard
from filings_agent.claims import ReportedClaim, narrative_claims, table_changes
from filings_agent.crosscheck import check_claims, check_metrics
from filings_agent.factsheet import build_fact_sheet
from filings_agent.guidance import extract_guidance
from filings_agent.llm import LLMClient
from filings_agent.metrics import derived_ratios, extract_metrics
from filings_agent.models import (
    Bundle,
    Check,
    Document,
    FactSheet,
    GuidanceItem,
    MetricValue,
    Risk,
    Section,
)
from filings_agent.movers import Mover, find_movers, narrative_movers
from filings_agent.risks import parse_risks, rank_risks
from filings_agent.sections import locate_sections
from filings_agent.xbrl import XbrlIndex

StepStatus = Literal["ok", "warn", "failed", "skipped"]


class Source(Protocol):
    def load(self, ticker: str) -> Bundle: ...


@dataclass(frozen=True)
class Step:
    """One planned unit of work: which tool, why, and what it depends on."""

    id: str
    tool: str
    goal: str
    needs: tuple[str, ...] = ()


@dataclass
class TraceEvent:
    step_id: str
    tool: str
    status: StepStatus
    started_at: str
    duration_ms: int
    summary: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResult:
    status: StepStatus
    summary: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class QualityGate:
    grade: Literal["high", "medium", "low"]
    issues: list[str]


@dataclass
class RunState:
    """Mutable scratchpad shared by the tools. Each tool fills in its own fields."""

    ticker: str
    bundle: Bundle | None = None
    sections: list[Section] = field(default_factory=list)
    metrics: list[MetricValue] = field(default_factory=list)
    xbrl: XbrlIndex | None = None
    claims: list[ReportedClaim] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    risks: list[Risk] = field(default_factory=list)
    guidance: list[GuidanceItem] = field(default_factory=list)
    movers: list[Mover] = field(default_factory=list)
    gate: QualityGate | None = None
    fact_sheet: FactSheet | None = None
    brief: str | None = None
    writer: str = ""
    files: list[Path] = field(default_factory=list)

    # convenience accessors -------------------------------------------------
    def doc(self, role: str) -> Document | None:
        assert self.bundle
        return next((d for d in self.bundle.documents if d.role == role), None)

    def section(self, name: str, role: str | None = None) -> Section | None:
        for s in self.sections:
            if s.name == name and (role is None or s.role == role):
                return s
        return None


@dataclass
class RunResult:
    ticker: str
    state: RunState
    plan: list[Step]
    trace: list[TraceEvent]
    started_at: str
    finished_at: str

    @property
    def ok(self) -> bool:
        return self.state.brief is not None and all(e.status != "failed" for e in self.trace)


PLAN: tuple[Step, ...] = (
    Step("load", "load_documents", "Fetch the filings and XBRL facts for the ticker"),
    Step("sections", "locate_sections", "Find Risk Factors, MD&A and Outlook text", ("load",)),
    Step(
        "metrics",
        "extract_metrics",
        "Read revenue, margins, net income, EPS, cash and debt from the statements",
        ("load",),
    ),
    Step("xbrl", "index_xbrl", "Index the XBRL companyfacts for verified numbers", ("load",)),
    Step("claims", "extract_claims", "Collect percentages and amounts the filing states in words", ("sections",)),
    Step(
        "crosscheck", "cross_check", "Compare text numbers with XBRL and flag mismatches", ("metrics", "xbrl", "claims")
    ),
    Step("risks", "rank_risks", "Split Risk Factors into items and rank them", ("sections",)),
    Step("guidance", "extract_guidance", "Pull guidance and outlook statements", ("sections",)),
    Step("movers", "find_movers", "Find the revenue lines that moved most year over year", ("sections",)),
    Step("gate", "quality_gate", "Decide how far the output can be trusted", ("crosscheck", "risks", "guidance")),
    Step("write", "write_brief", "Write the one-page brief from verified facts only", ("gate", "movers")),
    Step("charts", "make_charts", "Render the dashboard chart", ("write",)),
    Step("save", "save_outputs", "Save brief, fact sheet and trace", ("write",)),
)


class Agent:
    """Runs the plan for one ticker."""

    def __init__(
        self,
        source: Source,
        llm: LLMClient | None = None,
        out_dir: Path | None = None,
        charts: bool = True,
    ) -> None:
        self.source, self.llm, self.out_dir, self.charts = source, llm, out_dir, charts
        self._tools: dict[str, Callable[[RunState], ToolResult]] = {
            "load_documents": self._load_documents,
            "locate_sections": self._locate_sections,
            "extract_metrics": self._extract_metrics,
            "index_xbrl": self._index_xbrl,
            "extract_claims": self._extract_claims,
            "cross_check": self._cross_check,
            "rank_risks": self._rank_risks,
            "extract_guidance": self._extract_guidance,
            "find_movers": self._find_movers,
            "quality_gate": self._quality_gate,
            "write_brief": self._write_brief,
            "make_charts": self._make_charts,
            "save_outputs": self._save_outputs,
        }

    def plan(self) -> list[Step]:
        steps = list(PLAN)
        if not self.charts:
            steps = [s for s in steps if s.id != "charts"]
        if self.out_dir is None:
            steps = [s for s in steps if s.id not in {"charts", "save"}]
        return steps

    # ------------------------------------------------------------------ run
    def run(self, ticker: str) -> RunResult:
        state = RunState(ticker=ticker.upper())
        plan = self.plan()
        trace: list[TraceEvent] = []
        status_by_id: dict[str, StepStatus] = {}
        started = datetime.now(UTC).isoformat(timespec="seconds")
        for step in plan:
            blocked = [n for n in step.needs if status_by_id.get(n) in {"failed", "skipped"}]
            t0 = time.perf_counter()
            stamp = datetime.now(UTC).isoformat(timespec="seconds")
            if blocked:
                result = ToolResult("skipped", f"skipped because {', '.join(blocked)} did not complete")
            else:
                try:
                    result = self._tools[step.tool](state)
                except Exception as exc:
                    result = ToolResult("failed", f"{type(exc).__name__}: {exc}")
            status_by_id[step.id] = result.status
            trace.append(
                TraceEvent(
                    step.id,
                    step.tool,
                    result.status,
                    stamp,
                    int((time.perf_counter() - t0) * 1000),
                    result.summary,
                    result.detail,
                )
            )
        finished = datetime.now(UTC).isoformat(timespec="seconds")
        result_obj = RunResult(state.ticker, state, plan, trace, started, finished)
        if self.out_dir is not None and state.fact_sheet is not None:
            self._write_trace(result_obj)  # written last so it contains every step, including 'save'
        return result_obj

    # ---------------------------------------------------------------- tools
    def _load_documents(self, s: RunState) -> ToolResult:
        s.bundle = self.source.load(s.ticker)
        b = s.bundle
        docs = ", ".join(f"{d.form}({d.role}{', excerpt' if d.is_excerpt else ''})" for d in b.documents)
        return ToolResult(
            "ok", f"{b.company}: {docs}; origin={b.origin}", {"documents": len(b.documents), "origin": b.origin}
        )

    def _locate_sections(self, s: RunState) -> ToolResult:
        assert s.bundle
        for d in s.bundle.documents:
            s.sections.extend(locate_sections(d))
        found = {f"{x.form} {x.name}": x.chars for x in s.sections}
        need = [n for n in ("Risk Factors", "MD&A") if not any(x.name == n for x in s.sections)]
        status: StepStatus = "warn" if need else "ok"
        msg = f"found {len(s.sections)} sections" + (f"; missing: {', '.join(need)}" if need else "")
        return ToolResult(status, msg, {"sections": found})

    def _extract_metrics(self, s: RunState) -> ToolResult:
        primary = s.doc("primary")
        assert primary
        s.metrics = extract_metrics(primary.text, primary.form)
        if not any(m.key == "revenue" for m in s.metrics):
            return ToolResult("failed", "no income statement with a revenue row found in the primary document")
        keys = [m.key for m in s.metrics]
        return ToolResult(
            "ok", f"{len(keys)} metrics: {', '.join(keys)}", {"period_end": s.metrics[0].period.end.isoformat()}
        )

    def _index_xbrl(self, s: RunState) -> ToolResult:
        assert s.bundle
        if not s.bundle.companyfacts:
            return ToolResult("warn", "no XBRL facts available; every check will be 'unverified'")
        s.xbrl = XbrlIndex(s.bundle.companyfacts)
        return ToolResult("ok", f"XBRL index for {s.xbrl.entity} (CIK {s.xbrl.cik})")

    def _extract_claims(self, s: RunState) -> ToolResult:
        primary, earnings = s.doc("primary"), s.doc("earnings")
        assert primary
        mdna = s.section("MD&A", "primary")
        s.claims = table_changes(mdna.text if mdna else primary.text)
        s.claims += narrative_claims(mdna.text if mdna else "")
        if earnings:
            s.claims += narrative_claims(earnings.text)
        return ToolResult(
            "ok", f"{len(s.claims)} stated figures to verify", {"metrics": sorted({c.metric for c in s.claims})}
        )

    def _cross_check(self, s: RunState) -> ToolResult:
        if s.xbrl is None:
            return ToolResult("warn", "skipped comparison: no XBRL index", {})
        table_checks, _ = check_metrics(s.metrics, s.xbrl)
        s.checks = table_checks + check_claims(s.claims, s.metrics, s.xbrl)
        counts = {k: sum(c.status == k for c in s.checks) for k in ("match", "mismatch", "unverified")}
        status: StepStatus = "warn" if counts["mismatch"] or counts["unverified"] else "ok"
        return ToolResult(
            status, f"{counts['match']} match, {counts['mismatch']} mismatch, {counts['unverified']} unverified", counts
        )

    def _rank_risks(self, s: RunState) -> ToolResult:
        # Prefer the annual report's Risk Factors; fall back to whichever document has them.
        section = s.section("Risk Factors", "risk") or s.section("Risk Factors", "primary")
        if section is None:
            return ToolResult("warn", "no Risk Factors section found in any document")
        mdna = s.section("MD&A", "primary")
        items = parse_risks(section)
        s.risks = rank_risks(items, mdna.text if mdna else "", section.form)
        return ToolResult(
            "ok" if s.risks else "warn",
            f"{len(items)} risks parsed from the {section.form}, top {len(s.risks)} ranked",
            {"parsed": len(items), "top_score": s.risks[0].score if s.risks else None},
        )

    def _extract_guidance(self, s: RunState) -> ToolResult:
        assert s.bundle
        s.guidance, notes = extract_guidance(s.bundle.documents, s.sections)
        quant = sum(g.kind == "quantitative" for g in s.guidance)
        status: StepStatus = "warn" if notes or not s.guidance else "ok"
        return ToolResult(
            status, f"{len(s.guidance)} statements ({quant} quantitative)" + (f"; {'; '.join(notes)}" if notes else "")
        )

    def _find_movers(self, s: RunState) -> ToolResult:
        mdna = s.section("MD&A", "primary")
        s.movers = find_movers(mdna.text, limit=20) if mdna else []
        earnings = s.doc("earnings")
        if earnings:  # earnings releases state segment growth in prose
            seen = {m.label for m in s.movers}
            s.movers += [m for m in narrative_movers(earnings.text) if m.label not in seen]
        return ToolResult("ok" if s.movers else "warn", f"{len(s.movers)} revenue lines with a stated YoY change")

    def _quality_gate(self, s: RunState) -> ToolResult:
        assert s.bundle
        issues: list[str] = []
        mismatches = sum(c.status == "mismatch" for c in s.checks)
        unverified = sum(c.status == "unverified" for c in s.checks)
        excerpts = [f"{d.form} (period {d.period_end})" for d in s.bundle.documents if d.is_excerpt]
        if excerpts:
            issues.append(
                f"Coverage: {' and '.join(excerpts)} {'is an excerpt' if len(excerpts) == 1 else 'are excerpts'} "
                "(about the first 100,000 characters), so later parts of the filing were not read."
            )
        if not s.risks:
            issues.append("Coverage: risk ranking unavailable (no Risk Factors text).")
        if not any(g.kind == "quantitative" for g in s.guidance):
            issues.append(
                "Coverage: no explicit numeric guidance in the retrieved documents; only qualitative outlook language."
            )
        grade: Literal["high", "medium", "low"] = "high"
        if unverified or not s.risks or not s.movers:
            grade = "medium"
        if mismatches or s.xbrl is None:
            grade = "low"
        s.gate = QualityGate(grade, issues)
        return ToolResult(
            "warn" if grade != "high" else "ok",
            f"grade={grade}; {len(issues)} coverage note(s)",
            {"mismatches": mismatches},
        )

    def _write_brief(self, s: RunState) -> ToolResult:
        assert s.bundle and s.gate
        primary = s.doc("primary")
        assert primary
        s.fact_sheet = build_fact_sheet(
            s.bundle, primary, s.doc("risk"), s.metrics, s.checks, s.risks, s.guidance, s.movers, s.gate.issues
        )
        s.fact_sheet.verification["gate"] = s.gate.grade
        narrative = write_narrative(s.fact_sheet, self.llm)
        s.brief = render_brief(s.fact_sheet, narrative)
        s.writer = narrative.writer
        status: StepStatus = "warn" if narrative.fallback_reason else "ok"
        return ToolResult(
            status, narrative.fallback_reason or f"brief written by {narrative.writer}", {"words": len(s.brief.split())}
        )

    def _make_charts(self, s: RunState) -> ToolResult:
        assert self.out_dir and s.fact_sheet
        path = self.out_dir / f"{s.ticker}_dashboard.png"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        render_dashboard(s.fact_sheet, s.metrics, derived_ratios(s.metrics), s.risks, path)
        s.files.append(path)
        return ToolResult("ok", f"wrote {path.name}")

    def _save_outputs(self, s: RunState) -> ToolResult:
        assert self.out_dir and s.brief and s.fact_sheet
        self.out_dir.mkdir(parents=True, exist_ok=True)
        brief_path = self.out_dir / f"{s.ticker}_brief.md"
        brief_path.write_text(s.brief)
        facts_path = self.out_dir / f"{s.ticker}_factsheet.json"
        payload = asdict(s.fact_sheet)
        payload["checks"] = [asdict(c) for c in s.checks]
        facts_path.write_text(json.dumps(payload, indent=2, default=str) + "\n")
        s.files += [brief_path, facts_path]
        return ToolResult("ok", f"wrote {brief_path.name} and {facts_path.name}")

    # ---------------------------------------------------------------- trace
    def _write_trace(self, result: RunResult) -> None:
        assert self.out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)
        s = result.state
        doc = {
            "ticker": result.ticker,
            "tool_version": __version__,
            "origin": s.bundle.origin if s.bundle else None,
            "writer": s.writer,
            "started_at_utc": result.started_at,
            "finished_at_utc": result.finished_at,
            "plan": [asdict(p) for p in result.plan],
            "events": [asdict(e) for e in result.trace],
        }
        (self.out_dir / f"{result.ticker}_trace.json").write_text(json.dumps(doc, indent=2, default=str) + "\n")
