"""Step: turn verified facts into a one-page analyst brief.

Design rule: the writer never sees raw filings. It sees a `FactSheet` in which every
number is already formatted and has passed the cross-check. A mock writer (a
deterministic template) is the default; an optional LLM writer restates the same
facts in prose. A *grounding check* then verifies that every number in the LLM's text
appears in the fact sheet and rejects the draft otherwise.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from filings_agent.llm import LLMClient, LLMError
from filings_agent.models import FactSheet

DISCLAIMER = (
    "Not investment advice. Generated from public SEC filings for educational and portfolio "
    "purposes; verify against the original filings before relying on any figure."
)
MOCK_LABEL = "MOCK writer (deterministic extractive template; no LLM was called)"

SECTION_ORDER = ("Bottom line", "What moved", "Top risks", "Guidance and outlook", "Watch-list")


@dataclass
class Narrative:
    """The prose parts of the brief, keyed by section title."""

    sections: dict[str, str]
    writer: str
    grounding_ok: bool = True
    ungrounded: list[str] = field(default_factory=list)
    fallback_reason: str | None = None


# --------------------------------------------------------------------------- #
# formatting helpers (shared by the fact sheet builder and tests)
# --------------------------------------------------------------------------- #
def fmt_money(v: float) -> str:
    sign = "-" if v < 0 else ""
    a = abs(v)
    if a >= 1e9:
        return f"{sign}${a / 1e9:,.1f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:,.0f}M"
    return f"{sign}${a:,.0f}"


def fmt_pct(v: float, signed: bool = False) -> str:
    return f"{v:+.1f}%" if signed else f"{v:.1f}%"


def fmt_pp(v: float) -> str:
    return f"{v:+.1f} pp"


# --------------------------------------------------------------------------- #
# mock writer
# --------------------------------------------------------------------------- #
class ExtractiveBriefWriter:
    """Default writer. Pure string templating over the fact sheet; fully deterministic."""

    name = MOCK_LABEL

    def write(self, fs: FactSheet) -> Narrative:
        by = {m["key"]: m for m in fs.metrics}
        rev, ni, opm = by.get("revenue"), by.get("net_income"), by.get("operating_margin")
        parts: list[str] = []
        if rev and ni:
            parts.append(
                f"{fs.company} reported revenue of {rev['current']} ({rev['yoy']} y/y) and net income of "
                f"{ni['current']} ({ni['yoy']} y/y) for the {fs.period_label}."
            )
        if opm and opm.get("change"):
            parts.append(f"Operating margin was {opm['current']}, {opm['change']} versus a year earlier.")
        ver = fs.verification
        if ver["mismatched"]:
            parts.append(
                f"{ver['mismatched']} extracted figure(s) disagree with XBRL and are flagged below; "
                "treat them as unverified."
            )
        else:
            parts.append(f"All {ver['matched']} figures that could be checked reconcile with XBRL.")
        sections = {
            "Bottom line": " ".join(parts),
            "What moved": "\n".join(f"- {m}" for m in fs.movers)
            if fs.movers
            else "- No MD&A table with a year-over-year change column was available in the retrieved text.",
            "Top risks": "\n".join(
                f"{i}. **{r['category']}:** {r['title']} *(signals: {r['why']})*" for i, r in enumerate(fs.risks, 1)
            )
            or "- Risk Factors section not found.",
            "Guidance and outlook": "\n".join(
                f"- {g['text']} *({g['source']})*" + (f" {g['implied']}" if g.get("implied") else "")
                for g in fs.guidance
            )
            or "- No guidance language found.",
            "Watch-list": "\n".join(f"- {w}" for w in fs.watch) or "- Nothing flagged.",
        }
        return Narrative(sections, self.name)


# --------------------------------------------------------------------------- #
# LLM writer + grounding check
# --------------------------------------------------------------------------- #
SYSTEM_PROMPT = (
    "You are a careful equity-research assistant. Write the narrative sections of a one-page "
    "analyst brief using ONLY the facts in the JSON the user provides. Rules: (1) quote numbers "
    "exactly as they appear in the JSON; never compute, round or invent a number; (2) do not "
    "mention any company fact that is not in the JSON; (3) use exactly these markdown headings, "
    "in this order: " + ", ".join(f"'## {s}'" for s in SECTION_ORDER) + "; (4) be concise, "
    "neutral, and give no investment advice or price targets."
)

_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[float]:
    out: set[float] = set()
    for tok in _NUM.findall(text):
        try:
            out.add(float(tok.replace(",", "")))
        except ValueError:
            continue
    return out


def ground_check(narrative_text: str, fs: FactSheet) -> list[str]:
    """Numbers in `narrative_text` that do not occur in the fact sheet (small integers allowed)."""
    allowed = numbers_in(json.dumps(fs.__dict__, default=str))
    bad = []
    for tok in _NUM.findall(narrative_text):
        value = float(tok.replace(",", ""))
        if value.is_integer() and value <= 10:  # list numbers, "three risks", ...
            continue
        if not any(abs(value - a) < 1e-9 for a in allowed):
            bad.append(tok)
    return sorted(set(bad))


def parse_sections(markdown: str) -> dict[str, str]:
    """Split LLM markdown on its '## Heading' lines."""
    found: dict[str, str] = {}
    current = None
    for line in markdown.splitlines():
        m = re.match(r"^#{2,3}\s+(.*?)\s*$", line)
        if m:
            title = next((s for s in SECTION_ORDER if s.lower() == m.group(1).lower()), None)
            current = title
            if title:
                found[title] = ""
            continue
        if current:
            found[current] += line + "\n"
    return {k: v.strip() for k, v in found.items()}


def write_narrative(fs: FactSheet, client: LLMClient | None) -> Narrative:
    """Run the chosen writer; fall back to the mock whenever the LLM output cannot be trusted."""
    mock = ExtractiveBriefWriter()
    if client is None:
        return mock.write(fs)
    payload = json.dumps(fs.__dict__, indent=1, default=str)
    try:
        raw = client.complete(SYSTEM_PROMPT, payload)
    except LLMError as exc:
        n = mock.write(fs)
        n.fallback_reason = f"LLM call failed ({exc}); used the mock writer"
        return n
    sections = parse_sections(raw)
    missing = [s for s in SECTION_ORDER if not sections.get(s)]
    if missing:
        n = mock.write(fs)
        n.fallback_reason = f"LLM output lacked sections {missing}; used the mock writer"
        return n
    bad = ground_check("\n".join(sections.values()), fs)
    if bad:
        n = mock.write(fs)
        n.grounding_ok = False
        n.ungrounded = bad
        n.fallback_reason = f"LLM output contained numbers not in the fact sheet {bad}; used the mock writer"
        return n
    return Narrative(sections, f"LLM writer: {client.name} (output passed the grounding check)")


# --------------------------------------------------------------------------- #
# final rendering (deterministic: header, snapshot table, verification, footer)
# --------------------------------------------------------------------------- #
def render_brief(fs: FactSheet, narrative: Narrative) -> str:
    lines = [
        f"# {fs.company} ({fs.ticker}): Analyst Brief",
        "",
        f"> **Basis:** {fs.form} for the {fs.period_label} (filed {fs.filed}). **Writer:** {narrative.writer}.",
        f"> **{DISCLAIMER}**",
        "",
        "## Bottom line",
        narrative.sections["Bottom line"],
        "",
        "## Snapshot",
        "",
        "| Metric | Latest | Prior | Change | XBRL check |",
        "| --- | ---: | ---: | ---: | :---: |",
    ]
    for m in fs.metrics:
        lines.append(f"| {m['name']} | {m['current']} | {m['prior']} | {m['yoy']} | {m['status']} |")
    ver = fs.verification
    lines += [
        "",
        "## Verification against XBRL",
        f"{ver['matched']} of {ver['total']} checks match, {ver['mismatched']} mismatch, "
        f"{ver['unverified']} unverified. "
        f"Quality gate: **{ver['gate']}**.",
    ]
    for flag in ver["flags"]:  # type: ignore[union-attr]
        lines.append(f"- FLAG: {flag}")
    for title in ("What moved", "Top risks", "Guidance and outlook", "Watch-list"):
        lines += ["", f"## {title}", narrative.sections[title]]
    if narrative.fallback_reason:
        lines += ["", f"*Writer note: {narrative.fallback_reason}.*"]
    lines += ["", "---", "**Sources:** " + "; ".join(fs.sources) + ".", "", f"*{DISCLAIMER}*", ""]
    return "\n".join(lines)
