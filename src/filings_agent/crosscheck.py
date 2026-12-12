"""Step: compare numbers read from the filing text with XBRL facts and flag mismatches.

Three kinds of check:
1. table_vs_xbrl         every extracted statement figure (current and prior-year) vs the XBRL fact
2. reported_yoy_vs_xbrl  a % change printed in the filing vs the % change computed from XBRL
3. narrative_vs_xbrl     a rounded amount stated in prose vs the XBRL fact (rounding-aware)

A check ends as `match`, `mismatch` (needs a human) or `unverified` (no XBRL fact to
compare against). The agent never silently "fixes" a number.
"""

from __future__ import annotations

from filings_agent.claims import ReportedClaim
from filings_agent.metrics import DISPLAY
from filings_agent.models import Check, MetricValue
from filings_agent.xbrl import XbrlIndex


def _fmt(value: float, key: str) -> str:
    return f"{value:,.2f}" if key == "eps_diluted" else f"{value / 1e6:,.0f}M"


def _compare(key: str, text_value: float, xbrl_value: float, scale: float) -> tuple[bool, float]:
    tolerance = 0.005 if key == "eps_diluted" else scale * 0.5 + 1e-6
    delta_pct = (text_value - xbrl_value) / abs(xbrl_value) * 100 if xbrl_value else float("inf")
    return abs(text_value - xbrl_value) <= tolerance, delta_pct


def check_metrics(metrics: list[MetricValue], xbrl: XbrlIndex) -> tuple[list[Check], dict[str, dict[str, float]]]:
    """Check each extracted metric against XBRL. Also returns the XBRL values used, per metric."""
    checks: list[Check] = []
    verified: dict[str, dict[str, float]] = {}
    for m in metrics:
        name = DISPLAY.get(m.key, m.key)
        for which, value, period in (("current", m.current, m.period), ("prior-year", m.prior, m.prior_period)):
            if value is None or period is None:
                continue
            label = f"{name} ({which})"
            if m.key == "total_debt":
                total = xbrl.total_debt(period.end)
                if total is None:
                    checks.append(
                        Check(
                            label,
                            "table_vs_xbrl",
                            value,
                            None,
                            None,
                            "unverified",
                            "no non-current debt fact in XBRL for this date",
                        )
                    )
                    continue
                xval, tags = total
                tag = "+".join(tags)
                note_tags = f"sum of {', '.join(tags)}"
            else:
                fact, tried = xbrl.find_metric(m.key, period.end, period.months)
                if fact is None:
                    checks.append(
                        Check(
                            label,
                            "table_vs_xbrl",
                            value,
                            None,
                            None,
                            "unverified",
                            f"no XBRL fact for {period.end} (tried {', '.join(tried)})",
                        )
                    )
                    continue
                xval, tag = fact.value, fact.tag
                note_tags = f"{fact.tag}, {fact.form} filed {fact.filed}"
            ok, delta = _compare(m.key, value, xval, m.scale)
            if ok:
                verified.setdefault(m.key, {})[which] = xval
                checks.append(
                    Check(
                        label,
                        "table_vs_xbrl",
                        value,
                        xval,
                        tag,
                        "match",
                        f"{_fmt(value, m.key)} in text = {_fmt(xval, m.key)} in XBRL ({note_tags})",
                    )
                )
            else:
                checks.append(
                    Check(
                        label,
                        "table_vs_xbrl",
                        value,
                        xval,
                        tag,
                        "mismatch",
                        f"text says {_fmt(value, m.key)} but XBRL says {_fmt(xval, m.key)} "
                        f"({delta:+.2f}%); check units, period or a restatement ({note_tags})",
                    )
                )
    return checks, verified


def check_claims(
    claims: list[ReportedClaim],
    metrics: list[MetricValue],
    xbrl: XbrlIndex,
) -> list[Check]:
    """Verify stated YoY percentages and rounded dollar amounts against XBRL."""
    by_key = {m.key: m for m in metrics}
    checks: list[Check] = []
    for c in claims:
        m = by_key.get(c.metric)
        if m is None:
            continue
        name = DISPLAY.get(c.metric, c.metric)
        cur, _ = xbrl.find_metric(c.metric, m.period.end, m.period.months)
        prior = None
        if m.prior_period is not None:
            prior, _ = xbrl.find_metric(c.metric, m.prior_period.end, m.prior_period.months)
        if c.pct is not None:
            label = f"{name} YoY % as stated"
            if cur is None or prior is None or prior.value == 0:
                checks.append(
                    Check(
                        label,
                        "reported_yoy_vs_xbrl",
                        c.pct,
                        None,
                        None,
                        "unverified",
                        "XBRL lacks the current or prior-year fact",
                        unit="%",
                    )
                )
            else:
                computed = (cur.value - prior.value) / abs(prior.value) * 100
                ok = abs(computed - c.pct) <= 0.5 + 1e-9
                checks.append(
                    Check(
                        label,
                        "reported_yoy_vs_xbrl",
                        c.pct,
                        computed,
                        cur.tag,
                        "match" if ok else "mismatch",
                        f"stated {c.pct:+.0f}% vs {computed:+.1f}% computed from XBRL ({c.source})",
                        unit="%",
                    )
                )
        if c.amount is not None and c.amount_precision is not None:
            label = f"{name} amount as stated"
            if cur is None:
                checks.append(
                    Check(label, "narrative_vs_xbrl", c.amount, None, None, "unverified", "no XBRL fact for the period")
                )
            else:
                ok = abs(cur.value - c.amount) <= c.amount_precision + 1e-6
                checks.append(
                    Check(
                        label,
                        "narrative_vs_xbrl",
                        c.amount,
                        cur.value,
                        cur.tag,
                        "match" if ok else "mismatch",
                        f"stated ${c.amount / 1e9:,.2f}B vs XBRL ${cur.value / 1e9:,.3f}B "
                        f"(rounding tolerance ±${c.amount_precision / 1e9:,.3f}B)",
                    )
                )
    return checks
