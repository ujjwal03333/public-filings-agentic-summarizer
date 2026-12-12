"""Charts: one dashboard per company and one cross-company comparison."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless: no display needed, works in CI
import matplotlib.pyplot as plt

from filings_agent.models import FactSheet, MetricValue, Risk

_CATEGORY_COLOURS = {
    "Regulatory & legal": "#8e44ad",
    "Supply chain & operations": "#d35400",
    "Cybersecurity & technology": "#16a085",
    "Competition & demand": "#2980b9",
    "Macro & geopolitical": "#7f8c8d",
    "Concentration & dependence": "#c0392b",
    "Other": "#95a5a6",
}
_LATEST, _PRIOR = "#1f4e79", "#a9b9cc"


def render_dashboard(
    fs: FactSheet,
    metrics: list[MetricValue],
    ratios: dict[str, tuple[float, float | None]],
    risks: list[Risk],
    path: Path,
) -> None:
    """Three panels: income-statement lines, margins, and the ranked risks."""
    by = {m.key: m for m in metrics}
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.6), gridspec_kw={"width_ratios": [1.15, 0.85, 1.4]})
    fig.suptitle(f"{fs.company} ({fs.ticker}): {fs.form} for the {fs.period_label}", fontsize=13, fontweight="bold")

    # 1) income-statement lines, latest vs year-ago, in $ billions
    ax = axes[0]
    keys = [k for k in ("revenue", "gross_profit", "operating_income", "net_income") if k in by]
    labels = ["Revenue", "Gross profit", "Operating\nincome", "Net income"]
    labels = [labels[["revenue", "gross_profit", "operating_income", "net_income"].index(k)] for k in keys]
    x = range(len(keys))
    cur = [by[k].current / 1e9 for k in keys]
    pri = [(by[k].prior or 0) / 1e9 for k in keys]
    ax.bar([i - 0.2 for i in x], pri, 0.4, label="Year earlier", color=_PRIOR)
    ax.bar([i + 0.2 for i in x], cur, 0.4, label="Latest", color=_LATEST)
    for i, k in enumerate(keys):
        yoy = by[k].yoy_pct
        if yoy is not None:
            ax.text(i + 0.2, cur[i], f"{yoy:+.0f}%", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(list(x), labels, fontsize=8)
    ax.set_ylabel("USD billions")
    ax.set_title("Income statement (quarter)", fontsize=10)
    ax.margins(y=0.12)
    ax.legend(fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2)

    # 2) margins
    ax = axes[1]
    names = [("gross_margin", "Gross"), ("operating_margin", "Operating"), ("net_margin", "Net")]
    names = [(k, n) for k, n in names if k in ratios]
    for i, (k, _) in enumerate(names):
        c, p = ratios[k]
        if p is not None:
            ax.bar(i - 0.2, p, 0.4, color=_PRIOR, label="Year earlier" if i == 0 else None)
        ax.bar(i + 0.2, c, 0.4, color=_LATEST, label="Latest" if i == 0 else None)
        ax.text(i + 0.2, c, f"{c:.1f}%", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(range(len(names)), [n for _, n in names], fontsize=8)
    ax.set_ylabel("% of revenue")
    ax.set_title("Margins", fontsize=10)
    ax.margins(y=0.15)
    ax.legend(fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2)

    # 3) ranked risks
    ax = axes[2]
    top = list(reversed(risks))
    ax.barh(
        range(len(top)),
        [r.score for r in top],
        color=[_CATEGORY_COLOURS.get(r.category, "#95a5a6") for r in top],
    )
    ax.set_yticks(range(len(top)), [_wrap(r.title, 44) for r in top], fontsize=7)
    ax.set_xlabel("Risk score (sum of signals)")
    ax.set_title("Top-ranked risk factors", fontsize=10)
    ax.set_xlim(0, max((r.score for r in risks), default=1) * 1.55)
    seen = {r.category for r in risks}
    handles = [plt.Rectangle((0, 0), 1, 1, color=_CATEGORY_COLOURS.get(c, "#95a5a6")) for c in sorted(seen)]
    if handles:
        ax.legend(handles, sorted(seen), fontsize=7, frameon=False, loc="lower right", handlelength=1)

    ver = fs.verification
    fig.text(
        0.01,
        0.005,
        f"XBRL cross-check: {ver['matched']}/{ver['total']} match, {ver['mismatched']} mismatch. "
        "Source: SEC filings. Not investment advice.",
        fontsize=7,
        color="#555",
    )
    fig.tight_layout(rect=(0, 0.03, 1, 0.94))
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _wrap(text: str, width: int) -> str:
    words, lines, line = text.split(), [], ""
    for w in words:
        if len(line) + len(w) + 1 > width:
            lines.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    lines.append(line)
    if len(lines) > 3:
        lines = [*lines[:2], lines[2].rstrip(".,") + "..."]
    return "\n".join(lines)


def render_comparison(rows: list[dict[str, float | str]], path: Path) -> None:
    """Revenue growth vs operating margin; bubble area proportional to latest revenue."""
    fig, ax = plt.subplots(figsize=(7.5, 5))
    for r in rows:
        ax.scatter(
            r["revenue_yoy"],
            r["operating_margin"],
            s=float(r["revenue_b"]) * 12,
            color=_LATEST,
            alpha=0.65,
            edgecolor="white",
            linewidth=1.5,
        )
        ax.annotate(
            f"{r['ticker']}\n${float(r['revenue_b']):.1f}B",
            (r["revenue_yoy"], r["operating_margin"]),  # type: ignore[arg-type]
            textcoords="offset points",
            xytext=(0, 18),
            ha="center",
            fontsize=9,
        )
    ax.set_xlabel("Revenue growth, year over year (%)")
    ax.set_ylabel("Operating margin (%)")
    ax.set_title("Latest quarter: growth vs profitability (bubble area = revenue)", fontsize=11)
    ax.margins(0.25)
    ax.grid(alpha=0.25)
    fig.text(
        0.01,
        0.005,
        "Figures extracted from SEC filings and cross-checked with XBRL. Not investment advice.",
        fontsize=7,
        color="#555",
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=130)
    plt.close(fig)
