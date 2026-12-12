# public-filings-agentic-summarizer

[![CI](https://github.com/ujjwal03333/public-filings-agentic-summarizer/actions/workflows/ci.yml/badge.svg)](https://github.com/ujjwal03333/public-filings-agentic-summarizer/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A small, explicit **multi-step agent** that reads public SEC filings (10-K, 10-Q and 8-K earnings releases), finds the sections that matter, extracts the key numbers, **cross-checks every number against the SEC's XBRL data and flags mismatches**, ranks the risk factors, pulls guidance, and writes a one-page analyst brief.

> **Not investment advice.** This is a portfolio and learning project. Verify every figure against the original filing before relying on it.

## The problem

Filings are long and written for lawyers. An analyst who wants "revenue, margins, the top risks and what management is guiding to" ends up reading 100+ pages, and a script that scrapes numbers from the text can quietly pick the wrong column or the wrong period. This project does two things about that:

1. It splits the work into small, named steps that can each be tested and traced.
2. It never trusts a number read from the text until it has been compared with the **XBRL** facts the company itself filed with the SEC. Anything that disagrees is flagged in the brief instead of being "fixed".

## Quick start (no keys, no network)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e . --no-deps

python -m filings_agent list               # AAPL, MSFT, NVDA
python -m filings_agent brief NVDA         # prints the brief, writes outputs/
python -m filings_agent brief AAPL --print-trace --quiet
pytest                                     # 79 tests, about 1.5 s
```

Everything above runs on the filings committed in `samples/`. The default writer is a deterministic template, so the output is identical on every run.

## What it produces

For each company: `outputs/TICKER_brief.md` (the brief), `TICKER_factsheet.json` (every number the writer was allowed to use, plus all cross-checks), `TICKER_trace.json` (one record per agent step) and `TICKER_dashboard.png`. Real outputs from this repository's own run are committed in [`reports/`](reports/).

Excerpt of [`reports/AAPL_brief.md`](reports/AAPL_brief.md) (written by the **mock** template writer; no LLM was involved):

```text
## Bottom line
Apple Inc. reported revenue of $109.4B (+16.4% y/y) and net income of $29.8B (+27.1% y/y) for the
quarter ended 2026-06-27. Operating margin was 32.6%, +2.6 pp versus a year earlier. All 17 figures
that could be checked reconcile with XBRL.

| Metric           | Latest  | Prior   | Change | XBRL check |
| Revenue          | $109.4B | $94.0B  | +16.4% | verified   |
| Gross profit     | $54.8B  | $43.7B  | +25.3% | verified   |
| Operating income | $35.7B  | $28.2B  | +26.6% | verified   |
| Net income       | $29.8B  | $23.4B  | +27.1% | verified   |
| Diluted EPS      | $2.02   | $1.57   | +28.7% | verified   |
```

![Apple dashboard](reports/AAPL_dashboard.png)

## Architecture

```mermaid
flowchart LR
    S1[("samples/ (offline)")] --> L["load_documents"]
    S2[("SEC EDGAR (live)")] --> L
    L --> SEC["locate_sections"]
    L --> MET["extract_metrics"]
    L --> XB["index_xbrl"]
    SEC --> CL["extract_claims"]
    MET --> CC["cross_check"]
    XB --> CC
    CL --> CC
    SEC --> RK["rank_risks"]
    SEC --> GD["extract_guidance"]
    SEC --> MV["find_movers"]
    CC --> QG["quality_gate"]
    RK --> QG
    GD --> QG
    QG --> W["write_brief"]
    MV --> W
    W --> OUT["brief.md, factsheet.json, trace.json, dashboard.png"]
    subgraph writer ["write_brief"]
        FS["FactSheet (verified facts only)"] --> WR["mock writer OR optional LLM"] --> GC["grounding check"]
    end
```

The agent is **plan, then tools, then checks, then report**. `Agent.plan()` returns 13 typed `Step` objects (id, tool, goal, dependencies). `Agent.run()` executes them in order, records a `TraceEvent` for each (status, duration, one-line summary), and skips any step whose dependency failed. There is no framework and no hidden loop; a new engineer can read `src/filings_agent/agent.py` top to bottom in ten minutes.

## How it works, step by step

| # | Step (tool) | What it does | Module |
| --- | --- | --- | --- |
| 1 | `load_documents` | Loads the primary filing (latest 10-Q/10-K), the annual report for risk factors, an earnings release if there is one, and XBRL `companyfacts`. | `sources/samples.py`, `sources/edgar.py` |
| 2 | `locate_sections` | Finds Risk Factors, MD&A and Outlook. Tries the heading first, then a distinctive intro sentence. Records which method worked. | `sections.py` |
| 3 | `extract_metrics` | Identifies the income statement and balance sheet **by their content** (rows such as "Total assets"), then reads revenue, gross profit, operating income, net income, diluted EPS, cash and debt for the latest quarter and the year-earlier quarter. | `metrics.py` |
| 4 | `index_xbrl` | Indexes SEC XBRL facts, so a number can be looked up by tag, period end and duration. | `xbrl.py` |
| 5 | `extract_claims` | Collects numbers the filing *states in words*: "% change" columns in MD&A tables and headline sentences like "Revenue of $115.8 billion, up 103% from a year ago". | `claims.py` |
| 6 | `cross_check` | Compares text with XBRL: statement figures (current and prior year), stated YoY percentages (rounding-aware) and stated dollar amounts. Result per check: `match`, `mismatch` or `unverified`. | `crosscheck.py` |
| 7 | `rank_risks` | Splits Risk Factors into individual risks and ranks them with a transparent weighted score. Every signal that fired is shown in the brief. | `risks.py` |
| 8 | `extract_guidance` | Parses explicit guidance ("Revenue is expected to be $130.0 billion, plus or minus 3%" becomes a low/high range) and scores qualitative outlook sentences. Safe-harbor boilerplate is dropped. | `guidance.py` |
| 9 | `find_movers` | Finds which revenue lines moved most year over year (MD&A tables, release prose). | `movers.py` |
| 10 | `quality_gate` | Grades the run `high`/`medium`/`low` (any mismatch means low) and lists coverage caveats such as "this document is an excerpt". | `agent.py` |
| 11 | `write_brief` | Builds a `FactSheet` and hands only that to the writer. | `factsheet.py`, `brief.py` |
| 12-13 | `make_charts`, `save_outputs` | Dashboard PNG, brief, fact sheet, trace. | `charts.py`, `agent.py` |

### The risk score, in one line

`score = 'material adverse' mentions (max 3) + severity wording + already materialising (2) + quantified in the filing (1) + category prior (0.5 to 1.2) + echoed in MD&A (1.5) + listed early (up to 0.5)`

It is a heuristic, not a model. Its value is that it is explainable and deterministic.

## Results from actual runs

Three real companies, offline samples, default (mock) writer. All numbers below are copied from `reports/`.

| | Apple (AAPL) | Microsoft (MSFT) | NVIDIA (NVDA) |
| --- | --- | --- | --- |
| Filing used for numbers | 10-Q, quarter ended 2026-06-27 | 10-Q, quarter ended 2026-09-30 | 10-Q, quarter ended 2026-10-25, plus 8-K earnings release |
| Revenue (YoY) | $109.4B (+16.4%) | $92.3B (+18.8%) | $115.8B (+103.2%) |
| Net income (YoY) | $29.8B (+27.1%) | $36.6B (+32.0%) | $65.3B (+104.6%) |
| Operating margin (vs year earlier) | 32.6% (+2.6 pp) | 49.8% (+0.9 pp) | 66.9% (+3.7 pp) |
| XBRL cross-checks matched | 17 of 17 | 20 of 20 | 18 of 18 |
| Top-ranked risk | Regulatory scrutiny of the technology industry | Cyberattacks and security vulnerabilities | Security incidents and cyber-attacks |
| Guidance found | Qualitative (component supply constraints expected to intensify) | Qualitative (liquidity sufficiency; datacenter investment will raise operating costs) | Quantitative: next-quarter revenue $130.0B plus or minus 3%, implying +12.2% vs the latest quarter |
| Run time (all 13 steps, incl. chart) | about 0.4 s | about 0.4 s | about 0.4 s |

**55 of 55 checks matched** on these filings, so the committed briefs show no real mismatch. To show that the check does fire, `make demo-tamper` alters one revenue figure in memory (109,417 to 119,417) and re-runs the agent. The output is committed in [`reports/demo_tampered/`](reports/demo_tampered/AAPL_brief.md) with a banner saying the input was altered:

```text
1 mismatch(es) flagged
 - Revenue (current) :: text says 119,417M but XBRL says 109,417M (+9.14%); check units, period or a restatement
Quality gate: low
```

![Growth vs profitability across the three companies](reports/comparison.png)

| NVIDIA dashboard | Microsoft dashboard |
| --- | --- |
| ![NVDA](reports/NVDA_dashboard.png) | ![MSFT](reports/MSFT_dashboard.png) |

## Data sources and provenance

| Source | Used for |
| --- | --- |
| SEC EDGAR filings (10-K, 10-Q, 8-K Exhibit 99.1) | Text: statements, MD&A, risk factors, outlook |
| SEC XBRL `companyfacts` / `companyconcept` JSON (`data.sec.gov`) | The verified numbers used by the cross-check |

Committed samples (all public; details and hashes in [`samples/manifest.json`](samples/manifest.json)):

| Company | Documents |
| --- | --- |
| Apple | 10-Q for the quarter ended 2026-06-27 (complete); 10-K for fiscal 2026, Risk Factors (excerpt) |
| Microsoft | 10-Q for the quarter ended 2026-09-30 (excerpt, ends inside MD&A); 10-K for fiscal 2026 (excerpt) |
| NVIDIA | 10-Q for the quarter ended 2026-10-25 (excerpt); 10-K for fiscal 2026 (excerpt); 8-K earnings release of 2026-11-17 (complete) |

How the samples were obtained, honestly: direct requests from the build machine to `sec.gov` were rejected by the SEC's automated-traffic filter (HTTP 403), so the filing text and the per-tag XBRL facts were retrieved on 2026-12-12 through a third-party page-fetch tool that converts HTML to Markdown, and that tool returns only the first ~100,000 characters of a page. That is why most files are labelled *excerpt*. The XBRL file per company is a **trimmed subset** of `companyfacts` (only the tags this project uses, only facts ending on or after 2024-06-01) re-assembled from `companyconcept` responses. See [`samples/README.md`](samples/README.md).

The **live** path (`--source live`) is implemented against EDGAR's documented endpoints with a mandatory descriptive User-Agent, a request spacer (default 5 requests per second, under SEC's 10) and back-off on 429/503. It is covered by unit tests with a mocked HTTP session, but **the author has not run it end to end against the real EDGAR service**.

## The GenAI layer

`write_brief` never sees raw filings. It receives a `FactSheet`: every number already formatted and already cross-checked.

* **Default: mock writer.** A deterministic template over the fact sheet. Briefs say so in their header (*"MOCK writer (deterministic extractive template; no LLM was called)"*). This is what produced every brief in this repository.
* **Optional: real LLM.** `--llm openai` (any OpenAI-compatible `/chat/completions` endpoint, needs `OPENAI_API_KEY`) or `--llm ollama` (local server). Off unless configured; a typo or missing key is an error, never a silent fallback.
* **Grounding check.** Every number in an LLM draft must appear in the fact sheet. If not, or if sections are missing, or the API call fails, the agent falls back to the mock writer and says why in the brief and the trace.

No LLM-written text appears in this README or in `reports/`. The LLM adapters are tested with fake clients and a mocked HTTP function only; they have not been run against a live model.

```bash
export OPENAI_API_KEY=...            # or: ollama serve && export OLLAMA_MODEL=llama3.1
python -m filings_agent brief NVDA --llm openai
export SEC_USER_AGENT="Your Name you@your-domain.tld"
python -m filings_agent brief MSFT --source live
```

## Testing and CI

* 79 pytest tests, all offline, run against the committed samples (about 1.5 s).
* They include: real-filing reconciliation for all three companies, a tampered-number test, tag fallback, rounding tolerance, section fallbacks, risk and guidance parsing, the grounding check, the EDGAR client (rate limiter, retries, UA validation) and the CLI.
* `test_committed_sample_reports_match_a_fresh_run` fails if `reports/` is stale, so the documented results cannot drift from the code.
* GitHub Actions runs ruff (lint and format check), pytest, an offline smoke run for all three companies, and the tamper demo on Python 3.12 and 3.13.

```bash
make install lint test smoke   # also: make samples, make demo-tamper
```

## Interview talking points

* **Why an explicit plan instead of an agent framework?** The control flow is fixed and small. Typed steps with declared dependencies, one trace event per step and "skip if a dependency failed" give observability and testability that a framework would hide. I would reach for a framework if the plan had to change at runtime.
* **Why XBRL for the cross-check?** It is the company's own tagged data, structured and free. It turns extraction from "hope the regex is right" into "the regex is right or the brief says it is not". The tamper test proves the failure path.
* **Rounding-aware comparison.** Statement values must equal XBRL to within half the printed unit; a narrative "$115.8 billion" matches XBRL's 115,844,000,000 because the tolerance is half of the last printed digit; stated percentages match if they round to the computed value.
* **Table detection by content, not heading.** Headings in the text were the least stable thing: Microsoft's reads "INCOME STA TEMENTS", NVIDIA's balance sheet had no units caption. The detector looks for rows ("Total assets") and inherits units from the income statement when a caption is missing.
* **Tag fallback.** Apple's `Revenues` tag has no fact for the period; it reports under `RevenueFromContractWithCustomerExcludingAssessedTax`; the lookup walks candidate tags and logs which one hit.
* **Where the LLM sits.** At the end, constrained to verified facts, behind a grounding check with a deterministic fallback. The pipeline's correctness does not depend on a model.
* **What I would add next:** a small labelled set of risk headlines to measure the ranker, an inline-XBRL parser to take statements from tagged facts directly, and a live EDGAR run with response caching.

## Limitations

* Five of the seven sample documents are **excerpts** (about the first 100,000 characters). Microsoft's and NVIDIA's MD&A are therefore partial, and Microsoft's Risk Factors excerpt yielded only four rankable risks. The brief states this in its watch-list.
* Extraction is heuristic and was developed against exactly these three companies' formats. A different layout may need new patterns; unknown layouts end as `unverified` or a failed step, not a guess.
* The risk ranking is a hand-weighted heuristic with no ground truth behind it.
* Only seven metrics are cross-checked. "Total debt" is commercial paper plus term debt and excludes leases; "cash" excludes marketable securities.
* 10-Q and 10-K filings rarely contain numeric guidance. The only quantitative guidance in the samples comes from NVIDIA's earnings release; Apple and Microsoft show qualitative language only.
* Quarterly view only: the latest quarter against the same quarter a year earlier.
* All 55 checks matched on real data, so the repository does not contain a real-world mismatch, only the labelled tamper demo.
* The mock writer is a template, not generative AI. The LLM path has not been exercised against a real model, and the live EDGAR path has not been run end to end.

## Repository layout

```text
src/filings_agent/   agent.py (plan, steps, trace) · sections.py · metrics.py · xbrl.py · claims.py
                     crosscheck.py · risks.py · guidance.py · movers.py · factsheet.py · brief.py
                     llm.py · charts.py · cli.py · text.py · models.py · sources/{samples,edgar}.py
samples/             committed filings, trimmed XBRL facts, manifest.json (+ README)
reports/             real outputs: briefs, fact sheets, traces, dashboards, comparison.png, demo_tampered/
tests/               79 offline tests
scripts/             tamper_demo.py
STUDY_GUIDE.md       plain-words walkthrough and interview Q&A
```

## AI-assistance note

This repository was built with help from an AI coding assistant, which drafted much of the code, tests and documentation. The sample outputs and every number in this README come from running the code in this repository. Read the code before relying on it or presenting it as your own understanding.

## License

MIT, see [LICENSE](LICENSE). SEC filings are public documents; this project is not affiliated with or endorsed by the SEC or any company named here.
