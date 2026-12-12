"""Step: split the Risk Factors section into individual risks and rank them.

Ranking is a transparent weighted sum, not a black box, so every score can be
explained in an interview:

    score = severity + already-materialising + quantified + category prior
            + corroborated by MD&A + listed early

Each signal that fired is stored on the Risk so the brief can show *why* a risk
ranked where it did.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from filings_agent.models import Risk, Section
from filings_agent.text import split_sentences

CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Regulatory & legal",
        re.compile(
            r"antitrust|regulat|litigation|legal|lawsuit|investigation|export control|sanction|privacy|"
            r"compliance|\btax",
            re.I,
        ),
    ),
    (
        "Supply chain & operations",
        re.compile(r"suppl(?:y|ier)|manufactur|component|logistic|capacity|inventory|production|shortage", re.I),
    ),
    (
        "Cybersecurity & technology",
        re.compile(r"cyber|security|data protection|breach|\bAI\b|artificial intelligence|outage|vulnerab", re.I),
    ),
    ("Competition & demand", re.compile(r"compet|market share|pricing|demand|customers?\b|consumer", re.I)),
    (
        "Macro & geopolitical",
        re.compile(
            r"macroeconomic|inflation|currenc|tariff|geopolit|conflict|economic conditions|interest rates|recession",
            re.I,
        ),
    ),
    ("Concentration & dependence", re.compile(r"limited number|concentration|depend|reliance|single source", re.I)),
)
CATEGORY_PRIOR = {
    "Regulatory & legal": 1.2,
    "Supply chain & operations": 1.2,
    "Concentration & dependence": 1.2,
    "Cybersecurity & technology": 1.0,
    "Competition & demand": 1.0,
    "Macro & geopolitical": 0.8,
    "Other": 0.5,
}
_ADVERSE = re.compile(
    r"\b(may|could|can|might|would|adverse|adversely|harm|unable|fail|depend|subject to|risk|difficult)\b", re.I
)
_TRANSITION = re.compile(
    r"^(in addition|additionally|further|furthermore|for example|for instance|however|moreover|also|such|these|this|"
    r"those|"
    r"any of the foregoing|for all of these reasons)\b|described above|\bforegoing\b|"
    r"^[^,.]{0,40}\balso\b",
    re.I,
)
_MATERIAL = re.compile(r"material(?:ly)? adverse|materially (?:and )?adversely", re.I)
_REALIZED = re.compile(
    r"\b(?:has|have) (?:occurred|experienced|led|caused|resulted|impacted|been (?:subject|ordered|found))\b|"
    r"currently (?:subject|under|investigat)|\bongoing\b|were (?:found|ordered)|"
    r"\b(?:has|have) in the past\b|is experiencing|are experiencing",
    re.I,
)
_QUANT = re.compile(r"\$\s?\d|\d\s?%|\b\d[\d,.]*\s+(?:billion|million)\b", re.I)
_STOP = {
    "could",
    "would",
    "should",
    "company",
    "business",
    "financial",
    "results",
    "operations",
    "adversely",
    "affect",
    "which",
    "other",
    "their",
    "these",
    "those",
    "future",
    "significant",
    "materially",
    "impact",
    "condition",
    "conditions",
    "increase",
    "including",
    "reduce",
    "harm",
    "cause",
    "result",
    "products",
    "services",
    "customers",
    "markets",
    "market",
    "ability",
    "success",
    "important",
    "adverse",
    "factors",
    "actions",
    "increasing",
    "industry",
    "present",
    "ongoing",
    "available",
    "obtain",
    "content",
    "affected",
    "directly",
    "amount",
    "between",
    "availability",
    "expected",
    "expenses",
    "investors",
    "securities",
    "operating",
    "described",
    "decreased",
    "increased",
    "events",
    "claims",
    "against",
    "competitive",
    "performance",
    "reputation",
    "depend",
    "global",
    "economic",
    "commercial",
    "investment",
    "contract",
}


@dataclass
class RiskItem:
    """Intermediate form: one risk headline with its supporting paragraphs."""

    title: str
    body: str
    section_category: str
    order: int

    @property
    def has_body(self) -> bool:
        return bool(self.body.strip())


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def _is_category_line(p: str) -> bool:
    return (
        "\n" not in p
        and len(p) < 90
        and not p.endswith((".", ":", ";"))
        and not p.startswith(("\u2022", "|", "-"))
        and len(p.split()) <= 12
    )


def _sentence_count(p: str) -> int:
    return len(split_sentences(p))


def _is_headline(p: str, next_p: str | None, bullet: bool) -> bool:
    if not (50 <= len(p) <= 420) or not p.endswith(".") or _sentence_count(p) != 1:
        return False
    if not _ADVERSE.search(p):
        return False
    if _TRANSITION.match(p):
        return False  # "In addition, ..." continues the previous risk, it does not start one
    if bullet:
        return True  # single-sentence bullets in a summary list are headlines
    # A headline is followed by supporting text (a longer paragraph) or a short sub-heading.
    return next_p is not None and (len(next_p) > len(p) or _is_category_line(next_p))


def parse_risks(section: Section) -> list[RiskItem]:
    """Segment a Risk Factors section into headline + body items (document order)."""
    paras = _paragraphs(section.text)[1:]  # drop the "Item 1A" heading line
    items: list[RiskItem] = []
    category = ""
    for i, p in enumerate(paras):
        bullet = p.startswith("\u2022")
        text = p.lstrip("\u2022 ").strip()
        nxt = paras[i + 1] if i + 1 < len(paras) else None
        if not bullet and _is_category_line(p):
            category = p
            continue
        if _is_headline(text, nxt, bullet):
            items.append(RiskItem(text, "", category, len(items)))
        elif items:
            items[-1].body += ("\n" if items[-1].body else "") + text
    # Same headline can appear twice (summary list, then detailed section): keep the one with a body.
    best: dict[str, RiskItem] = {}
    for it in items:
        key = re.sub(r"\W+", " ", it.title.lower()).strip()[:45]
        if key not in best or (it.has_body and not best[key].has_body):
            best[key] = it
    return sorted(best.values(), key=lambda r: r.order)


def categorize(item: RiskItem) -> str:
    for name, pattern in CATEGORY_RULES:
        if pattern.search(item.title):
            return name
    for name, pattern in CATEGORY_RULES:
        if pattern.search(item.body[:600]) or pattern.search(item.section_category):
            return name
    return "Other"


def _tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{6,}", title.lower()) if w not in _STOP}


def rank_risks(items: list[RiskItem], mdna_text: str, form: str, top_n: int = 5) -> list[Risk]:
    """Score every risk and return the top `top_n`."""
    mdna = mdna_text.lower()
    total = max(len(items), 1)
    ranked: list[Risk] = []
    for idx, it in enumerate(items):
        blob = f"{it.title} {it.body}"
        signals: list[str] = []
        score = 0.0
        n_material = len(_MATERIAL.findall(blob))
        if n_material:
            score += min(3, n_material) * 1.0
            signals.append(f"'material adverse' x{n_material}")
        if re.search(r"significant|substantial|severe|critical", it.title, re.I):
            score += 0.5
            signals.append("severity wording in headline")
        if _REALIZED.search(it.title) or len(_REALIZED.findall(it.body)) >= 2:
            score += 2.0
            signals.append("already materialising")
        if len(_QUANT.findall(it.body)) >= 2:
            score += 1.0
            signals.append("quantified in the filing")
        category = categorize(it)
        score += CATEGORY_PRIOR[category]
        hits = [t for t in _tokens(it.title) if t in mdna]
        if len(hits) >= 2:  # at least two distinctive title words recur in the MD&A
            score += 1.5
            signals.append("echoed in MD&A (" + ", ".join(sorted(hits)[:3]) + ")")
        score += 0.5 * (1 - idx / total)
        if idx < 3:
            signals.append("listed early")
        if not it.has_body:
            signals.append("summary line only")
        ranked.append(Risk(it.title, category, round(score, 2), tuple(signals), form, it.has_body))
    ranked.sort(key=lambda r: (-r.score, r.title))
    return ranked[:top_n]
