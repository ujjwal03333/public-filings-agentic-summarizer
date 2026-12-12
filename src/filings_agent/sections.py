"""Step: locate the sections the rest of the agent needs.

Filings are inconsistent: some keep `Item 1A. Risk Factors` as a clean heading,
others have broken spacing (`RIS K FACTORS`) or drop the MD&A heading entirely.
So each locator tries a heading first and falls back to a distinctive
introductory sentence. The method used is recorded on the Section.
"""

from __future__ import annotations

import re

from filings_agent.models import Document, Section
from filings_agent.text import squash

_ITEM_END = re.compile(r"^item(1b|1c|2|3|4|5|6|7a?|8|9[ab]?)(?![0-9a-z]*risk)")
_MDNA_END_MARKERS = (
    "quantitativeandqualitativedisclosures",
    "controlsandprocedures",
    "legalproceedings",
    "unregisteredsalesofequity",
)
_OUTLOOK_HEADINGS = {"outlook", "businessoutlook", "financialoutlook", "guidance", "outlookandguidance"}
_MDNA_INTRO = re.compile(
    r"^The following (?:discussion and analysis|Management.s Discussion and Analysis)", re.IGNORECASE
)


def _is_prose_line(line: str) -> bool:
    return bool(line.strip()) and not line.lstrip().startswith("|")


def _find_risk_factors(lines: list[str]) -> tuple[int, int, str] | None:
    start = None
    for i, line in enumerate(lines):
        if not _is_prose_line(line) or len(line) > 80:
            continue
        s = squash(line)
        if s.startswith("item1a") and "riskfactors" in s:
            start = i
            break
    if start is None:
        return None
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if _is_prose_line(line) and len(line) < 140:
            s = squash(line)
            if _ITEM_END.match(s) or s in {"unresolvedstaffcomments", "cybersecurity", "properties"}:
                return start, j, "heading"
    return start, len(lines), "heading"


def _find_mdna(lines: list[str]) -> tuple[int, int, str] | None:
    start, method = None, "heading"
    for i, line in enumerate(lines):
        if not _is_prose_line(line) or len(line) > 200:
            continue
        s = squash(line)
        if (s.startswith(("item2", "item7")) and "managementsdiscussion" in s[:40]) or s.startswith(
            "managementsdiscussionandanalysis"
        ):
            start = i
            break
    if start is None:
        for i, line in enumerate(lines):
            if _is_prose_line(line) and _MDNA_INTRO.match(line.strip()):
                start, method = i, "intro-sentence"
                break
    if start is None:
        return None
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if _is_prose_line(line) and len(line) < 160:
            s = squash(line)
            if s.startswith(("item3", "item4", "item7a", "item1a", "item8")) or any(
                s.startswith(m) or (s.startswith("item") and m in s[:40]) for m in _MDNA_END_MARKERS
            ):
                return start, j, method
            if s in {"partii", "partiiotherinformation"}:
                return start, j, method
    return start, len(lines), method


def _find_outlooks(lines: list[str]) -> list[tuple[int, int, str]]:
    """Short heading lines such as `Outlook`; the section runs to the next short title line."""
    found = []
    for i, line in enumerate(lines):
        if not _is_prose_line(line) or len(line) > 40:
            continue
        s = squash(line)
        if s in _OUTLOOK_HEADINGS or (s.endswith("outlook") and len(s) < 24):
            end, seen_content = len(lines), False
            for j in range(i + 1, len(lines)):
                nxt = lines[j].strip()
                if not nxt:
                    continue
                is_title = (
                    len(nxt) < 40
                    and not nxt.endswith((".", ":", ",", ";"))
                    and not nxt.startswith(("\u2022", "|", "-"))
                )
                if is_title and seen_content:
                    end = j
                    break
                seen_content = True
            found.append((i, end, "heading"))
    return found


def locate_sections(doc: Document) -> list[Section]:
    """Find Risk Factors, MD&A and Outlook sections in one document."""
    lines = doc.text.split("\n")
    out: list[Section] = []

    def add(name: str, span: tuple[int, int, str]) -> None:
        start, end, method = span
        out.append(
            Section(
                name=name,
                form=doc.form,
                role=doc.role,
                start_line=start,
                end_line=end,
                text="\n".join(lines[start:end]).strip(),
                method=method,
                truncated=doc.is_excerpt and end >= len(lines),
            )
        )

    if doc.form in {"10-K", "10-Q"}:
        for name, finder in (("Risk Factors", _find_risk_factors), ("MD&A", _find_mdna)):
            span = finder(lines)
            if span:
                add(name, span)
    for span in _find_outlooks(lines):
        add("Outlook", span)
    return out
