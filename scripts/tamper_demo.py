"""Demonstration of the mismatch flag. NOT real output.

Takes the committed Apple 10-Q sample, deliberately changes one revenue figure in memory
(109,417 -> 119,417 in the income statement) and runs the normal agent on it, so you can see
what the cross-check and the brief do when text and XBRL disagree. The output is written to
reports/demo_tampered/ with a banner that says the input was altered.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from filings_agent.agent import Agent
from filings_agent.models import Bundle
from filings_agent.sources.samples import SampleSource

OUT = Path(__file__).resolve().parents[1] / "reports" / "demo_tampered"
BANNER = (
    "> **DEMO ONLY: the input was deliberately altered.** In this run the income statement's "
    "'Total net sales' was changed from 109,417 to 119,417 before the agent saw it. "
    "Nothing below describes Apple's real results.\n\n"
)


class TamperedSource:
    def __init__(self) -> None:
        self.inner = SampleSource()

    def load(self, ticker: str) -> Bundle:
        bundle = self.inner.load(ticker)
        docs = []
        for d in bundle.documents:
            if d.role == "primary":
                altered = d.text.replace("| Total net sales | 109,417 |", "| Total net sales | 119,417 |", 1)
                assert altered != d.text, "sample text changed; update the demo"
                d = replace(d, text=altered)
            docs.append(d)
        bundle.documents = docs
        bundle.notes.append("DEMO: revenue figure deliberately altered")
        return bundle


def main() -> None:
    result = Agent(TamperedSource(), out_dir=OUT, charts=False).run("AAPL")
    path = OUT / "AAPL_brief.md"
    path.write_text(BANNER + path.read_text())
    flags = [c for c in result.state.checks if c.status == "mismatch"]
    print(f"{len(flags)} mismatch(es) flagged; brief written to {path}")
    for c in flags:
        print(" -", c.metric, "::", c.note)


if __name__ == "__main__":
    main()
