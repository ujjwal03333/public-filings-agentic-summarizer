"""Step: extract key metrics from the financial-statement tables in the filing text.

Tables are identified by *content* (an income statement has revenue, operating
income and net income rows; a balance sheet has total assets and total
liabilities), not by their headings, because headings are the least stable part
of a filing's text.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from datetime import date, timedelta

from filings_agent.models import MetricValue, Period
from filings_agent.text import (
    Table,
    detect_scale,
    find_tables,
    month_day,
    normalize_label,
    parse_date,
    parse_number,
)

REVENUE_LABELS = (
    "total net sales",
    "total revenue",
    "total revenues",
    "revenue",
    "revenues",
    "net sales",
    "net revenue",
)
GROSS_LABELS = ("gross margin", "gross profit")
OPINC_LABELS = ("operating income", "income from operations")
NETINC_LABELS = ("net income", "net earnings")

INCOME_ROWS = {
    "revenue": REVENUE_LABELS,
    "gross_profit": GROSS_LABELS,
    "operating_income": OPINC_LABELS,
    "net_income": NETINC_LABELS,
}
CURRENT_DEBT_LABELS = ("commercial paper", "term debt", "current portion of long-term debt", "short-term debt")
NONCURRENT_DEBT_LABELS = ("term debt", "long-term debt")

DISPLAY = {
    "revenue": "Revenue",
    "gross_profit": "Gross profit",
    "operating_income": "Operating income",
    "net_income": "Net income",
    "eps_diluted": "Diluted EPS",
    "cash": "Cash & equivalents",
    "total_debt": "Total debt",
    "long_term_debt": "Long-term debt (non-current)",
}


@dataclass(frozen=True)
class ColumnPeriod:
    index: int  # cell index within the row (1 = first numeric column)
    period: Period | None


def _column_periods(table: Table) -> list[ColumnPeriod]:
    """Work out the period each numeric column covers from the header rows."""
    header = table.header_rows
    width = max((len(r) for r in table.rows), default=0)
    duration: list[int | None] = [None] * width
    dates: list[date | None] = [None] * width
    for row in header:
        last_duration: int | None = None
        label_md = month_day(row[0]) if row else None
        for i, cell in enumerate(row):
            low = cell.lower()
            months = None
            if "three months" in low or "quarter" in low:
                months = 3
            elif "six months" in low:
                months = 6
            elif "nine months" in low:
                months = 9
            elif "twelve months" in low or "year ended" in low or "years ended" in low:
                months = 12
            if months is not None and i > 0:
                last_duration = months
            if i > 0 and last_duration is not None and duration[i] is None:
                duration[i] = last_duration
            d = parse_date(cell)
            if d:
                dates[i] = d
            elif label_md and re.fullmatch(r"(19|20)\d\d", cell.strip()):
                with contextlib.suppress(ValueError):  # e.g. a header like "Feb 30"
                    dates[i] = date(int(cell), label_md[0], label_md[1])
        if row and (m0 := _row_label_duration(row[0])) is not None:
            for i in range(1, width):
                duration[i] = duration[i] or m0
    out = []
    for i in range(1, width):
        d = dates[i]
        out.append(ColumnPeriod(i, Period(d, duration[i]) if d else None))
    return out


def _row_label_duration(label: str) -> int | None:
    low = label.lower()
    for words, months in (
        (("three months",), 3),
        (("six months",), 6),
        (("nine months",), 9),
        (("year ended", "years ended"), 12),
    ):
        if any(w in low for w in words):
            return months
    return None


def _pick_columns(cols: list[ColumnPeriod]) -> tuple[ColumnPeriod, ColumnPeriod | None] | None:
    """Current = shortest duration, latest end. Prior = same duration, about a year earlier."""
    dated = [c for c in cols if c.period is not None]
    if not dated:
        return None
    assert all(c.period for c in dated)
    shortest = min((c.period.months or 99) for c in dated if c.period)
    pool = [c for c in dated if c.period and (c.period.months or 99) == shortest]
    current = max(pool, key=lambda c: c.period.end if c.period else date.min)
    assert current.period
    prior = None
    for c in pool:
        if c.period and abs((current.period.end - c.period.end).days - 365) <= 10:
            prior = c
    return current, prior


def _row_value(row: list[str], column: int) -> float | None:
    """Numeric cell at `column`; handles layouts where '$' sits in its own cell."""
    cells = row[1:]
    numeric_positions = [i + 1 for i, c in enumerate(cells) if parse_number(c) is not None]
    if column in numeric_positions:
        return parse_number(row[column])
    # Layout drift (empty spacer cells): fall back to the n-th numeric cell.
    n = column - 1
    return parse_number(row[numeric_positions[n]]) if n < len(numeric_positions) else None


def _find_row(table: Table, labels: tuple[str, ...], *, last: bool = False) -> list[str] | None:
    hits = [r for r in table.body_rows if normalize_label(r[0]) in labels]
    if not hits:
        return None
    return hits[-1] if last else hits[0]


def _is_income_statement(table: Table) -> bool:
    labels = {normalize_label(r[0]) for r in table.body_rows}
    return (
        any(label in labels for label in REVENUE_LABELS)
        and any(label in labels for label in OPINC_LABELS)
        and any(label in labels for label in NETINC_LABELS)
        and any("per share" in label or label in {"basic", "diluted"} for label in labels)
    )


def _is_balance_sheet(table: Table) -> bool:
    labels = {normalize_label(r[0]) for r in table.body_rows}
    return "total assets" in labels and "total liabilities" in labels


def _scale_for(table: Table) -> float | None:
    header_text = " ".join(" ".join(r) for r in table.header_rows)
    return detect_scale(header_text, table.context)


def extract_metrics(text: str, form: str) -> list[MetricValue]:
    """Return income-statement metrics, diluted EPS, cash and debt for the latest period."""
    tables = find_tables(text)
    income = next((t for t in tables if _is_income_statement(t)), None)
    balance = next((t for t in tables if _is_balance_sheet(t)), None)
    metrics: list[MetricValue] = []
    income_scale: float | None = None

    if income is not None:
        scale = income_scale = _scale_for(income)
        picked = _pick_columns(_column_periods(income))
        if scale and picked:
            cur_col, prior_col = picked
            assert cur_col.period
            for key, labels in INCOME_ROWS.items():
                row = _find_row(income, labels)
                if not row:
                    continue
                cur = _row_value(row, cur_col.index)
                if cur is None:
                    continue
                prior = _row_value(row, prior_col.index) if prior_col else None
                metrics.append(
                    MetricValue(
                        key=key,
                        label=row[0],
                        current=cur * scale,
                        prior=prior * scale if prior is not None else None,
                        period=cur_col.period,
                        prior_period=prior_col.period if prior_col else None,
                        scale=scale,
                        form=form,
                        source=f"income statement, row '{row[0]}'",
                    )
                )
            eps = _diluted_eps_row(income)
            if eps:
                cur = _row_value(eps, cur_col.index)
                prior = _row_value(eps, prior_col.index) if prior_col else None
                if cur is not None:
                    metrics.append(
                        MetricValue(
                            key="eps_diluted",
                            label="Diluted EPS",
                            current=cur,
                            prior=prior,
                            period=cur_col.period,
                            prior_period=prior_col.period if prior_col else None,
                            scale=1.0,
                            form=form,
                            source="income statement, diluted earnings per share",
                        )
                    )

    if balance is not None:
        metrics.extend(_balance_metrics(balance, form, income_scale))
    return metrics


def _diluted_eps_row(table: Table) -> list[str] | None:
    seen_per_share = False
    for row in table.body_rows:
        label = normalize_label(row[0])
        if "per share" in label:
            seen_per_share = True
            continue
        if seen_per_share and label.startswith("diluted"):
            return row
    return None


def _balance_metrics(table: Table, form: str, fallback_scale: float | None) -> list[MetricValue]:
    # Some filings drop the "(In millions)" caption above the balance sheet; the
    # income statement of the same filing uses the same units, so inherit them.
    scale = _scale_for(table) or fallback_scale
    cols = _column_periods(table)
    dated = [c for c in cols if c.period]
    if not scale or not dated:
        return []
    cur_col = max(dated, key=lambda c: c.period.end if c.period else date.min)
    assert cur_col.period
    prior_col = next((c for c in dated if c is not cur_col), None)
    out: list[MetricValue] = []

    def mk(key: str, label: str, cur: float, prior: float | None, source: str) -> MetricValue:
        return MetricValue(
            key=key,
            label=label,
            current=cur * scale,
            prior=prior * scale if prior is not None else None,
            period=cur_col.period,  # type: ignore[arg-type]
            prior_period=prior_col.period if prior_col else None,
            scale=scale,
            form=form,
            source=source,
        )

    cash = _find_row(table, ("cash and cash equivalents",))
    if cash and (v := _row_value(cash, cur_col.index)) is not None:
        pv = _row_value(cash, prior_col.index) if prior_col else None
        out.append(mk("cash", cash[0], v, pv, "balance sheet, row 'Cash and cash equivalents'"))

    # Debt sits in two blocks: current liabilities and non-current liabilities.
    split = next(
        (i for i, r in enumerate(table.body_rows) if normalize_label(r[0]) == "total current liabilities"), None
    )
    if split is not None:
        current_rows = [r for r in table.body_rows[:split] if normalize_label(r[0]) in CURRENT_DEBT_LABELS]
        later = [r for r in table.body_rows[split + 1 :] if normalize_label(r[0]) in NONCURRENT_DEBT_LABELS]
        parts = current_rows + later[:1]
        if later:
            lt = later[0]
            lv = _row_value(lt, cur_col.index)
            if lv is not None:
                out.append(
                    mk(
                        "long_term_debt",
                        lt[0],
                        lv,
                        _row_value(lt, prior_col.index) if prior_col else None,
                        "balance sheet, non-current debt row",
                    )
                )
        if parts:
            cur_total = sum(_row_value(r, cur_col.index) or 0.0 for r in parts)
            prior_total = sum(_row_value(r, prior_col.index) or 0.0 for r in parts) if prior_col else None
            out.append(
                mk(
                    "total_debt",
                    "Total debt",
                    cur_total,
                    prior_total,
                    "balance sheet, sum of commercial paper + current + non-current debt rows",
                )
            )
    return out


def derived_ratios(metrics: list[MetricValue]) -> dict[str, tuple[float, float | None]]:
    """Margins as (current %, prior-year %) computed from the extracted figures."""
    by = {m.key: m for m in metrics}
    rev = by.get("revenue")
    out: dict[str, tuple[float, float | None]] = {}
    if not rev or not rev.current:
        return out
    for key, name in (
        ("gross_profit", "gross_margin"),
        ("operating_income", "operating_margin"),
        ("net_income", "net_margin"),
    ):
        m = by.get(key)
        if not m:
            continue
        cur = m.current / rev.current * 100
        prior = (m.prior / rev.prior * 100) if (m.prior is not None and rev.prior) else None
        out[name] = (cur, prior)
    return out


def one_year_earlier(d: date) -> date:
    return d - timedelta(days=365)
