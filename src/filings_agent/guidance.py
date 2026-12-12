"""Step: pull guidance and forward-looking statements.

Two layers:
* a structured parser for explicit guidance such as
  "Revenue is expected to be $130.0 billion, plus or minus 3%" -> low / high
* a scored sentence filter for qualitative outlook language in MD&A,
  Outlook sections and earnings releases (boilerplate safe-harbor text is dropped)
"""

from __future__ import annotations

import re

from filings_agent.models import Document, GuidanceItem, Section
from filings_agent.text import split_sentences

_CUE = re.compile(
    r"\b(expects?|expected|expecting|anticipates?|anticipated|outlook|guidance|forecast|projects?|projected|"
    r"plans? to|intends? to|will continue|continue to (?:increase|intensify|invest|grow)|"
    r"going forward|next (?:quarter|year|fiscal))\b",
    re.IGNORECASE,
)
_BOILERPLATE = re.compile(
    r"forward-looking|safe harbor|private securities litigation|words such as|actual results|"
    r"undue reliance|should be read in conjunction|except as required by law",
    re.IGNORECASE,
)
# A forward-looking sentence needs a company subject ("we expect") or a passive guidance form ("is expected to be").
_STRONG = re.compile(
    r"\b(we|the company|nvidia|microsoft|apple)\b[^.;]{0,70}\b(expects?|anticipates?|intends?|plans? to|will continue|"
    r"continue to (?:increase|intensify|invest|grow))\b"
    r"|\b(?:is|are)\s+expected\s+to\b|\boutlook\b|\bguidance\b",
    re.IGNORECASE,
)
# Accounting-standard notes and "not material" statements match the cues but are not guidance.
_NOISE = re.compile(
    r"\bASU\b|accounting standards?|not expected to be material|expected to be recognized over|"
    r"financial accounting standards board|adoption of",
    re.IGNORECASE,
)
_TIME = re.compile(r"\b(quarter|fiscal|20\d\d|full year|next|coming|fourth|first|second|third)\b", re.IGNORECASE)
_NUMBER = re.compile(r"[$%]|\b\d[\d,.]*\s*(billion|million|percent)\b|\d%")

_POINT = re.compile(
    r"(?P<metric>[A-Z][A-Za-z\- ,&/]{2,70}?)\s+(?:is|are)\s+expected\s+to\s+be\s+(?:approximately\s+)?"
    r"\$?(?P<val>[\d,.]+)\s*(?P<unit>billion|million|%)?"
    r"(?:,?\s+plus\s+or\s+minus\s+(?P<pm>[\d.]+)%)?",
)
_RANGE = re.compile(
    r"(?P<metric>[A-Z][A-Za-z\- ,&/]{2,70}?)\s+(?:is|are)\s+expected\s+to\s+be\s+between\s+"
    r"(?P<lo>[\d.,]+)%\s+and\s+(?P<hi>[\d.,]+)%"
)
_MULT = {"billion": 1e9, "million": 1e6}


def parse_structured(sentence: str) -> tuple[str, float, float, str] | None:
    """Return (metric, low, high, unit) for explicit numeric guidance, else None."""
    if re.search(r"\brespectively\b", sentence, re.IGNORECASE):
        return None  # two figures in one sentence; keep it as text rather than guess
    r = _RANGE.search(sentence)
    if r:
        return r.group("metric").strip(), float(r.group("lo")), float(r.group("hi")), "%"
    p = _POINT.search(sentence)
    if not p:
        return None
    val = float(p.group("val").replace(",", ""))
    unit = (p.group("unit") or "").lower()
    if unit in _MULT:
        val *= _MULT[unit]
        unit_out = "USD"
    elif unit == "%":
        unit_out = "%"
    else:
        return None
    pm = float(p.group("pm")) if p.group("pm") else 0.0
    return p.group("metric").strip(), val * (1 - pm / 100), val * (1 + pm / 100), unit_out


def extract_guidance(
    documents: list[Document], sections: list[Section], limit: int = 6
) -> tuple[list[GuidanceItem], list[str]]:
    """Return the top guidance items plus notes about where the text came from."""
    notes: list[str] = []
    pools: list[tuple[str, str, bool]] = []  # (label, text, in_outlook)
    for s in sections:
        if s.name == "Outlook":
            pools.append((f"{s.form} Outlook", s.text, True))
        elif s.name == "MD&A":
            pools.append((f"{s.form} MD&A", s.text, False))
    covered = {label.split()[0] for label, _, _ in pools}
    for d in documents:
        # Earnings releases are short and entirely forward/backward commentary: scan them whole.
        if d.form == "8-K" and "8-K" not in covered:
            pools.append((f"{d.form} earnings release", d.text, False))
    if not pools:
        for d in documents:
            pools.append((f"{d.form} (whole document)", d.text, False))
        notes.append("no MD&A or Outlook section found; scanned whole documents instead")

    items: dict[str, GuidanceItem] = {}
    order = 0
    for label, text, in_outlook in pools:
        # split paragraph by paragraph so a heading line never fuses with the next sentence
        sentences = [s for line in text.split("\n") if not line.lstrip().startswith("|") for s in split_sentences(line)]
        for sentence in sentences:
            if len(sentence) < 40 or len(sentence) > 420 or sentence.rstrip().endswith(":"):
                continue
            if _BOILERPLATE.search(sentence) or _NOISE.search(sentence):
                continue
            if not (_CUE.search(sentence) and _STRONG.search(sentence)):
                continue
            structured = parse_structured(sentence)
            score = 1.0
            score += 2.0 if _NUMBER.search(sentence) else 0.0
            score += 2.0 if in_outlook else 0.0
            score += 1.0 if _TIME.search(sentence) else 0.0
            score += 1.5 if structured else 0.0
            score += 0.5 if re.search(r"\b(we|the company|nvidia|apple|microsoft)\b", sentence, re.I) else 0.0
            key = re.sub(r"\W+", " ", sentence.lower())[:90]
            clean = re.sub(r"\.\.+$", ".", re.sub(r"\s+([.,;])", r"\1", sentence.strip()))
            order += 1
            item = GuidanceItem(
                text=clean,
                kind="quantitative" if structured else "qualitative",
                score=round(score, 2),
                source=label,
                metric=structured[0] if structured else None,
                low=structured[1] if structured else None,
                high=structured[2] if structured else None,
                unit=structured[3] if structured else None,
            )
            if key not in items or items[key].score < item.score:
                items[key] = item
    ranked = sorted(items.values(), key=lambda g: (-g.score, g.kind != "quantitative", g.text))
    return ranked[:limit], notes
