"""Command line interface.

python -m filings_agent list
python -m filings_agent brief AAPL                    # offline, committed samples
python -m filings_agent brief NVDA --llm openai       # optional real LLM
python -m filings_agent brief AAPL --source live      # needs SEC_USER_AGENT
python -m filings_agent compare AAPL MSFT NVDA        # cross-company chart
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from filings_agent import __version__
from filings_agent.agent import Agent, RunResult
from filings_agent.charts import render_comparison
from filings_agent.llm import LLMError, make_client
from filings_agent.sources.edgar import ConfigError, EdgarClient, LiveSource
from filings_agent.sources.samples import SampleSource


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="filings_agent", description="Agentic SEC filing summarizer (not investment advice)."
    )
    p.add_argument("--version", action="version", version=f"filings_agent {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list tickers available as offline samples")

    b = sub.add_parser("brief", help="run the agent and write a one-page brief")
    b.add_argument("ticker")
    b.add_argument(
        "--source", choices=("sample", "live"), default="sample", help="offline samples (default) or SEC EDGAR"
    )
    b.add_argument("--llm", choices=("mock", "openai", "ollama"), default=None, help="default: LLM_PROVIDER or mock")
    b.add_argument("--out", type=Path, default=Path("outputs"), help="output directory (default: outputs)")
    b.add_argument("--no-charts", action="store_true")
    b.add_argument("--print-trace", action="store_true", help="print the step trace to stderr")
    b.add_argument("--quiet", action="store_true", help="do not print the brief to stdout")

    c = sub.add_parser("compare", help="cross-company chart from previous runs' fact sheets")
    c.add_argument("tickers", nargs="+")
    c.add_argument("--dir", type=Path, default=Path("outputs"), help="directory holding TICKER_factsheet.json files")
    return p


def _source(kind: str):
    if kind == "sample":
        return SampleSource()
    return LiveSource(EdgarClient(os.environ.get("SEC_USER_AGENT")))


def _print_trace(result: RunResult) -> None:
    for e in result.trace:
        print(f"[{e.status:7}] {e.step_id:10} {e.duration_ms:5d} ms  {e.summary}", file=sys.stderr)


def cmd_brief(args: argparse.Namespace) -> int:
    try:
        client = make_client(args.llm)
        source = _source(args.source)
    except (LLMError, ConfigError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    agent = Agent(source, client, out_dir=args.out, charts=not args.no_charts)
    result = agent.run(args.ticker)
    if args.print_trace or not result.ok:
        _print_trace(result)
    if not result.ok or result.state.brief is None:
        print(f"error: could not produce a brief for {args.ticker}", file=sys.stderr)
        return 1
    if not args.quiet:
        print(result.state.brief)
    print(
        f"wrote {', '.join(p.name for p in result.state.files)} and {result.ticker}_trace.json to {args.out}/",
        file=sys.stderr,
    )
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    rows = []
    for t in args.tickers:
        path = args.dir / f"{t.upper()}_factsheet.json"
        if not path.exists():
            print(f"error: {path} not found; run 'brief {t}' first", file=sys.stderr)
            return 1
        fs = json.loads(path.read_text())
        by = {m["key"]: m for m in fs["metrics"]}
        rev_b = _money_to_billions(by["revenue"]["current"])
        rows.append(
            {
                "ticker": fs["ticker"],
                "revenue_b": rev_b,
                "revenue_yoy": float(by["revenue"]["yoy"].rstrip("%")),
                "operating_margin": float(by["operating_margin"]["current"].rstrip("%")),
            }
        )
    out = args.dir / "comparison.png"
    render_comparison(rows, out)
    print(f"wrote {out}", file=sys.stderr)
    return 0


def _money_to_billions(text: str) -> float:
    t = text.replace("$", "").replace(",", "")
    return float(t[:-1]) if t.endswith("B") else float(t[:-1]) / 1000.0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list":
        for t in SampleSource().tickers():
            print(t)
        return 0
    if args.command == "brief":
        return cmd_brief(args)
    return cmd_compare(args)
