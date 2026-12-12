"""Assemble the FactSheet: the only thing the brief writer is allowed to talk about."""

from __future__ import annotations

from filings_agent.brief import fmt_money, fmt_pct, fmt_pp
from filings_agent.metrics import DISPLAY, derived_ratios
from filings_agent.models import (
    Bundle,
    Check,
    Document,
    FactSheet,
    GuidanceItem,
    MetricValue,
    Risk,
)
from filings_agent.movers import Mover

_ROW_ORDER = ("revenue", "gross_profit", "operating_income", "net_income", "eps_diluted", "cash", "total_debt")
_BALANCE = {"cash", "total_debt", "long_term_debt"}
_MARGIN_NAMES = {
    "gross_margin": "Gross margin",
    "operating_margin": "Operating margin",
    "net_margin": "Net margin",
}


def shorten(text: str, limit: int = 150) -> str:
    """Cut at a word boundary and add an ellipsis if the text was longer than `limit`."""
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def _status_for(name: str, checks: list[Check]) -> str:
    related = [c for c in checks if c.kind == "table_vs_xbrl" and c.metric.startswith(name + " (")]
    if not related:
        return "n/a"
    if any(c.status == "mismatch" for c in related):
        return "MISMATCH"
    if any(c.status == "unverified" for c in related):
        return "unverified"
    return "verified"


def _value_text(key: str, v: float) -> str:
    return f"${v:,.2f}" if key == "eps_diluted" else fmt_money(v)


def build_fact_sheet(
    bundle: Bundle,
    primary: Document,
    risk_doc: Document | None,
    metrics: list[MetricValue],
    checks: list[Check],
    risks: list[Risk],
    guidance: list[GuidanceItem],
    movers: list[Mover],
    gate_issues: list[str],
) -> FactSheet:
    by = {m.key: m for m in metrics}
    rows: list[dict[str, str]] = []
    for key in _ROW_ORDER:
        m = by.get(key)
        if not m:
            continue
        name = DISPLAY[key]
        if key in _BALANCE and m.prior_period:
            name += f" (vs {m.prior_period.end.isoformat()})"
        yoy = m.yoy_pct
        rows.append(
            {
                "key": key,
                "name": name,
                "current": _value_text(key, m.current),
                "prior": _value_text(key, m.prior) if m.prior is not None else "n/a",
                "yoy": fmt_pct(yoy, signed=True) if yoy is not None else "n/a",
                "status": _status_for(DISPLAY[key], checks),
            }
        )
    for key, (cur, prior) in derived_ratios(metrics).items():
        rows.append(
            {
                "key": key,
                "name": _MARGIN_NAMES[key],
                "current": fmt_pct(cur),
                "prior": fmt_pct(prior) if prior is not None else "n/a",
                "yoy": "n/a",
                "change": fmt_pp(round(cur, 1) - round(prior, 1)) if prior is not None else "",
                "status": "derived",
            }
        )
        if prior is not None:
            rows[-1]["yoy"] = rows[-1]["change"]

    matched = sum(c.status == "match" for c in checks)
    mismatched = [c for c in checks if c.status == "mismatch"]
    unverified = [c for c in checks if c.status == "unverified"]
    verification: dict[str, object] = {
        "total": len(checks),
        "matched": matched,
        "mismatched": len(mismatched),
        "unverified": len(unverified),
        "flags": [f"{c.metric}: {c.note}" for c in mismatched]
        + [f"{c.metric}: {c.note} (unverified)" for c in unverified],
    }

    movers_txt: list[str] = []
    ups = [m for m in movers if m.pct > 0][:3]
    downs = [m for m in movers if m.pct < 0][:1]
    for m in ups + downs:
        movers_txt.append(f"{m.label}: {m.pct:+.0f}% year over year")

    risk_rows = [
        {"category": r.category, "title": shorten(r.title), "why": "; ".join(r.signals[:3]) or "base category weight"}
        for r in risks
    ]

    cur_rev = by.get("revenue")
    guid_rows: list[dict[str, str]] = []
    for g in guidance[:4]:
        row = {"text": shorten(g.text, 230), "source": g.source, "implied": ""}
        if (
            g.kind == "quantitative"
            and g.unit == "USD"
            and g.metric
            and g.metric.lower() == "revenue"
            and g.low is not None
            and g.high is not None
            and cur_rev
            and cur_rev.current
        ):
            mid = (g.low + g.high) / 2
            row["implied"] = (
                f"Implied midpoint {fmt_money(mid)} vs {fmt_money(cur_rev.current)} in the latest quarter "
                f"({fmt_pct((mid / cur_rev.current - 1) * 100, signed=True)})."
            )
        guid_rows.append(row)

    watch: list[str] = []
    opm = next((r for r in rows if r["key"] == "operating_margin"), None)
    if opm and opm.get("change"):
        watch.append(f"Operating margin {opm['current']} ({opm['change']} year over year).")
    ni, rv = by.get("net_income"), by.get("revenue")
    if ni and rv and ni.yoy_pct is not None and rv.yoy_pct is not None:
        watch.append(
            f"Net income {ni.yoy_pct:+.1f}% vs revenue {rv.yoy_pct:+.1f}% year over year: profit grew "
            f"{'faster' if ni.yoy_pct > rv.yoy_pct else 'slower'} than sales."
        )
    debt, cash = by.get("total_debt"), by.get("cash")
    if debt and cash:
        watch.append(
            f"Total debt {fmt_money(debt.current)} against cash and equivalents {fmt_money(cash.current)} "
            "(marketable securities are not counted here)."
        )
    watch.extend(gate_issues)

    label = {"10-K": "annual report", "10-Q": "quarterly report", "8-K": "earnings release"}
    sources = [
        f"{label.get(d.form, d.form)} ({d.form}, period {d.period_end}, accession {d.accession}"
        + (", excerpt" if d.is_excerpt else "")
        + ")"
        for d in bundle.documents
    ]
    sources.append(f"SEC XBRL companyfacts, CIK {bundle.cik}")
    return FactSheet(
        ticker=bundle.ticker,
        company=bundle.company,
        form=primary.form,
        period_end=primary.period_end,
        period_label=by["revenue"].period.label() if "revenue" in by else f"period ended {primary.period_end}",
        filed=primary.filed,
        sources=sources,
        metrics=rows,
        verification=verification,
        movers=movers_txt,
        risks=risk_rows,
        guidance=guid_rows,
        watch=watch,
        notes=list(bundle.notes),
    )
